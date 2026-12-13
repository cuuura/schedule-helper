"""Planning and records on the shared native desktop SQLite schema."""

from __future__ import annotations

import calendar
import csv
import io
import json
import os
import re
import sqlite3
import tempfile
import unicodedata
import zipfile
from collections import Counter, defaultdict
from contextlib import closing, nullcontext
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET

from ._desktop_schema import HISTORY_IMPORT_FILES_SCHEMA
from . import attachments
from .annual_preparation import has_annual_preparations, save_annual_preparation
from .desktop_store import DesktopStore, _date, _documents, _title, _utc_now, next_task_id
from .desktop_timing import read_workday_calendar
from . import recurrence_schedule as repeats
from .workspace_settings import settings_table, write_setting
from .waiting import recheck_clock, recheck_moment, recheck_text, set_recheck_clock, sync_auto_return, waiting_join
from .working_database import validate_workspace_snapshot

KST = timezone(timedelta(hours=9))
_ACTIVE = "NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)"
_HEADERS = {True: ("일정명", "날짜"), False: ("업무명", "관측일", "구분", "기준 학사일정")}
_YEAR_MONTH_KEYS = {"academic": "학사_start_month", "fiscal": "회계_start_month"}


def today() -> date:
    return datetime.now(KST).date()


def _day(value: str) -> date:
    return date.fromisoformat(_date(value))


_MOVED_PREFIX = "academic_moved:"
_LATER_PREFIX = "annual_later:"
_LATER_LEAD = timedelta(days=14)


def _later_key(title: str, category: str, year: int) -> str:
    return f"{_LATER_PREFIX}{year}:{title}\x1f{category}"


def _resurface(decided: date, preparation: date) -> date:
    """A deferred forecast returns two weeks before its expected date, or in a week if that is already past."""
    early = preparation - _LATER_LEAD
    return early if early > decided else decided + timedelta(days=7)


def annual_open(item: dict, day: date) -> bool:
    """Whether a forecast should be asked about on `day`: waiting for an answer, or deferred until now."""
    if item["state"] == "확인 대기":
        return True
    return item["state"] == "아직 모름" and item.get("later_until") is not None and item["later_until"] <= day.isoformat()


def _anniversary(day: date, year: int) -> date:
    return date(year, day.month, min(day.day, calendar.monthrange(year, day.month)[1]))


def annual_start_choices(candidate: dict) -> list[tuple[str, date]]:
    """Quick start-day choices of a forecast: (label, day). The same month and day as last time, the nearest day with the
    same weekday, and (with a 학사 일정 anchor) the day that keeps the old distance to the schedule."""
    observed = date.fromisoformat(candidate["observed"])
    year = candidate["year"]
    same_date = _anniversary(observed, year)
    shift = (observed.weekday() - same_date.weekday() + 3) % 7 - 3  # -3..+3 days to the same weekday
    choices = [("작년 같은 날짜", same_date)]
    try:
        choices.append(("작년 같은 요일", same_date + timedelta(days=shift)))
    except OverflowError:
        pass
    if candidate.get("anchor") and candidate.get("anchor_offset") is not None and candidate.get("target_anchor"):
        try:
            choices.append((f"학사 기준 간격 ({candidate['anchor']} D{candidate['anchor_offset']:+d})",
                            date.fromisoformat(candidate["target_anchor"]) + timedelta(days=candidate["anchor_offset"])))
        except (ValueError, OverflowError):
            pass
    return choices


def _review_time(as_of: date | datetime | None) -> datetime:
    if isinstance(as_of, datetime):
        return as_of.astimezone(KST) if as_of.utcoffset() is not None else as_of.replace(tzinfo=KST)
    if as_of is not None:
        return datetime.combine(as_of, time.max, KST)
    return datetime.now(KST)


def _event(connection, task_id: int, event: str) -> None:
    connection.execute(
        "INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
        (event, _utc_now(), task_id),
    )


def _has_history_import_files(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_import_files'"
    ).fetchone() is not None


def check_annual_row(data) -> None:
    """The rule every standard-import row obeys (file import and the AI tool alike): a name, items up to 300 characters, a real date."""
    if not data[0] or any(len(item.encode("utf-16-le")) // 2 > 300 for item in data):
        raise ValueError("업무 또는 일정 이름과 항목 길이를 확인하세요.")
    _day(data[1])


def parse_annual_tsv(text: str, academic: bool = False, *, delimiter="\t") -> list[tuple[str, ...]]:
    if len(text.encode("utf-8")) > 4 * 1024 * 1024 or "\0" in text:
        raise ValueError("표준 CSV·TSV 파일은 최대 4MB입니다.")
    if delimiter not in ("\t", ","):
        raise ValueError("CSV 또는 TSV로 가져오세요.")
    header = _HEADERS[academic]
    rows = []
    with io.StringIO(text.removeprefix("\ufeff"), newline="") as source:
        try:
            for fields in csv.reader(source, delimiter=delimiter, strict=True):
                if not any(item.strip() for item in fields):
                    continue
                if not rows and tuple(fields) == header:
                    continue
                if len(fields) != len(header):
                    raise ValueError(f"표준 양식의 {len(header)}개 열을 확인하세요.")
                data = tuple(item.strip() for item in fields)
                check_annual_row(data)
                rows.append(data)
        except csv.Error as exc:
            raise ValueError("표준 파일의 구분 문자, 따옴표와 줄바꿈을 확인하세요.") from exc
    return rows


EXTRA_BACKUP_PREFIX = "추가 자동 백업 확인 필요"


class ExtraBackupError(OSError):
    """The local automatic backup succeeded but the additional folder could not be written."""


HISTORY_LIMIT = 600
SEARCH_LIMIT = 500


class LimitedRows(list):
    """Rows capped for display; ``total`` is how many matched before the cap."""

    total = 0


@lru_cache(maxsize=64)
def _tokens_from(blob: str):
    return tuple(tuple(pair) for pair in json.loads(blob))


def _kmatch(haystack, blob) -> int:
    from .search_filters import matches

    return 1 if matches(haystack, _tokens_from(blob)) else 0


class PlanningStore:
    def __init__(self, store: DesktopStore):
        self.store = store
        self.import_notes: list[str] = []
        self.last_export_count = 0
        store._connection.create_function("kmatch", 2, _kmatch, deterministic=True)

    def rows(self, sql, values=()):
        return [dict(row) for row in self.store._connection.execute(sql, values)]

    def import_annual(self, text: str, academic: bool = False, *, delimiter="\t") -> int:
        rows = parse_annual_tsv(text, academic, delimiter=delimiter)
        self.import_notes = []
        with self.store._write() as db:
            if academic:
                rows = self._academic_import_rows(db, rows)
            if academic:
                from .academic_events import _now, classify

                stamp = _now()
                rows = [(name, day, classify(name), "file", stamp) for name, day in rows]  # new rows only (OR IGNORE)
            statement = (
                "INSERT OR IGNORE INTO academic_events(name,day,kind,origin,created_utc) VALUES (?,?,?,?,?)" if academic
                else "INSERT OR REPLACE INTO annual_observations(title,observed,category,anchor) VALUES (?,?,?,?)"
            )
            db.executemany(statement, rows)
            if academic and repeats.has_schema(db):
                db.execute("INSERT OR IGNORE INTO academic_event_ids(name,day) SELECT name,day FROM academic_events")
        return len(rows)

    def add_observations(self, items, *, actor=None, dry_run=False) -> dict:
        """Add 업무일지 observations ({title, observed, category, anchor}) through the standard import's row rule.

        A row whose (title, category, observed) is already stored is left alone (same 기준 학사일정) or has its anchor
        updated; a row repeated inside one call is dropped.  With ``actor`` every change is logged so the batch can be
        undone; ``dry_run`` reports what would happen without writing.
        """
        from . import annual_changes

        prepared, errors = [], []
        for index, item in enumerate(items):
            data = (item["title"].strip(), item["observed"].strip(), item.get("category", "").strip(), item.get("anchor", "").strip())
            try:
                check_annual_row(data)
            except ValueError as error:
                errors.append(f"rows[{index}]: {error}")
                continue
            prepared.append((index, data))
        if errors:
            raise ValueError("; ".join(errors[:5]) + (f" 외 {len(errors) - 5}건" if len(errors) > 5 else "") + " 한 건도 저장하지 않았습니다.")
        report = {"dry_run": dry_run, "added": [], "updated": [], "unchanged": [], "duplicate": []}

        def run(db):
            seen = set()
            for index, (title, observed, category, anchor) in prepared:
                row = {"title": title, "observed": observed, "category": category, "anchor": anchor}
                key = (title, category, observed)
                if key in seen:
                    report["duplicate"].append(row)
                    continue
                seen.add(key)
                found = db.execute("SELECT rowid,anchor FROM annual_observations WHERE title=? AND category=? AND observed=?", key).fetchone()
                if found is None:
                    report["added"].append(row)
                    if not dry_run:
                        before = None
                        rowid = db.execute("INSERT INTO annual_observations(title,observed,category,anchor) VALUES (?,?,?,?)",
                                           (title, observed, category, anchor)).lastrowid
                        if actor:
                            annual_changes.record_change(db, rowid, before, actor)
                elif found["anchor"] == anchor:
                    report["unchanged"].append(row)
                else:
                    report["updated"].append({**row, "previous_anchor": found["anchor"]})
                    if not dry_run:
                        before = annual_changes.snapshot(db, found["rowid"])
                        db.execute("UPDATE annual_observations SET anchor=? WHERE rowid=?", (anchor, found["rowid"]))
                        if actor:
                            annual_changes.record_change(db, found["rowid"], before, actor)

        if dry_run:
            run(self.store._connection)
        else:
            with self.store._write() as db:
                run(db)
        return report

    def _academic_import_rows(self, db, rows):
        """Drop dates the user already moved away from; report a known name arriving with another date."""
        table = settings_table(db)
        moved = {key[len(_MOVED_PREFIX):]: value for key, value in db.execute(
            f"SELECT key,value FROM {table} WHERE key GLOB 'academic_moved:*'")}
        known = defaultdict(set)
        for name, day in db.execute("SELECT name,day FROM academic_events"):
            known[name, day[:4]].add(day)
        incoming = defaultdict(set)
        for name, day in rows:
            incoming[name, day[:4]].add(day)
        kept = []
        for name, day in rows:
            if (name, day) in {(n, d) for (n, y), days in known.items() for d in days}:
                kept.append((name, day))
                continue
            if f"{name}\x1f{day}" in moved:
                self.import_notes.append(f"{name} {day}은(는) {moved[f'{name}\x1f{day}']}로 이미 변경한 일정이라 건너뛰었습니다.")
                continue
            existing = known.get((name, day[:4]), set())
            if existing and not existing & incoming[name, day[:4]]:
                self.import_notes.append(
                    f"{name}: 기존 {', '.join(sorted(existing))} → 파일 {day}. 같은 이름의 일정이 이미 있어 변경인지 확인하세요."
                )
            kept.append((name, day))
        return kept

    def start_history_draft(self, original: str, *, document=None, origin_path=None) -> int:
        if not original.strip() or "\0" in original or len(original.encode("utf-16-le")) // 2 > 8_000:
            raise ValueError("읽을 수 있는 업무일지 본문을 8,000자 이내로 선택하세요.")
        if document is not None:
            document = _documents((document,))[0]
            if document["extracted_text"] != original:
                raise ValueError("업무일지 원본과 추출한 본문이 일치하지 않습니다.")
        with self.store._write() as db:
            ident = db.execute(
                "INSERT INTO history_import_drafts(original,state) VALUES (?,'pending')", (original,)
            ).lastrowid
            if document is not None:
                if attachments.history_enabled(db):
                    locator = origin_path if self.store.get_setting("source_retention") == "path" else None
                    attachments.add_history(db, self.store.path, ident, document["file_name"], document["detail"],
                                            document["data"], locator)
                else:
                    db.execute(HISTORY_IMPORT_FILES_SCHEMA)
                    db.execute("INSERT INTO history_import_files(draft_id,file_name,data,detail) VALUES (?,?,?,?)",
                               (ident, document["file_name"], document["data"], document["detail"]))
            return ident

    def history_drafts(self) -> list[dict]:
        if attachments.history_enabled(self.store._connection):
            return self.rows("""
                SELECT d.*,f.file_name,f.detail AS extraction_detail,f.external_locator IS NOT NULL AS linked_original
                FROM history_import_drafts d LEFT JOIN history_attachment_files f ON d.id=f.draft_id
                WHERE d.state<>'done' ORDER BY d.id DESC
            """)
        if not _has_history_import_files(self.store._connection):
            return self.rows("""
                SELECT *,NULL AS file_name,NULL AS extraction_detail
                FROM history_import_drafts WHERE state<>'done' ORDER BY id DESC
            """)
        return self.rows("""
            SELECT d.*,f.file_name,f.detail AS extraction_detail FROM history_import_drafts d
            LEFT JOIN history_import_files f ON d.id=f.draft_id
            WHERE d.state<>'done' ORDER BY d.id DESC
        """)

    def history_draft_file(self, draft_id: int) -> bytes | None:
        return attachments.history_data(self.store._connection, self.store.path, draft_id)

    def relink_history_file(self, draft_id, path):
        with self.store._write() as db:
            return attachments.relink_history(db, draft_id, path)

    def save_history_draft(self, draft_id: int, text: str) -> bool:
        if "\0" in text or len(text.encode("utf-8")) > 4 * 1024 * 1024:
            raise ValueError("검토할 표준 양식은 최대 4MB입니다.")
        with self.store._write() as db:
            return db.execute(
                "UPDATE history_import_drafts SET draft=?,state='ready' WHERE id=? AND state IN ('pending','ready')",
                (text, draft_id),
            ).rowcount == 1

    def apply_history_draft(self, draft_id: int, reviewed: str) -> int:
        records = parse_annual_tsv(reviewed)
        if not records:
            raise ValueError("가져올 업무일지 행을 입력하세요.")
        with self.store._write() as db:
            item = db.execute("SELECT draft FROM history_import_drafts WHERE id=? AND state='ready'", (draft_id,)).fetchone()
            if item is None or item["draft"] != reviewed:
                raise ValueError("초안이 바뀌었습니다. 검토된 내용을 다시 저장하세요.")
            db.executemany("INSERT OR REPLACE INTO annual_observations(title,observed,category,anchor) VALUES (?,?,?,?)",
                           records)
            db.execute("UPDATE history_import_drafts SET state='done' WHERE id=?", (draft_id,))
            if _has_history_import_files(db):
                db.execute("DELETE FROM history_import_files WHERE draft_id=?", (draft_id,))
            if attachments.history_enabled(db):
                db.execute("DELETE FROM history_attachment_files WHERE draft_id=?", (draft_id,))
        self.store.collect_attachment_objects()
        return len(records)

    def annual_candidates(self, year: int) -> list[dict]:
        if not 1 <= year <= 9999:
            raise ValueError("계획 연도를 확인하세요.")
        events = defaultdict(list)
        for row in self.rows("SELECT name,day FROM academic_events ORDER BY day"):
            events[row["name"]].append(_day(row["day"]))
        stored = has_annual_preparations(self.store._connection)
        accepted = "p.preparation_date" if stored else "NULL"
        preparation_join = "LEFT JOIN annual_preparations p ON p.task_id=d.task_id" if stored else ""
        decisions = {(r["title"], r["category"], r["year"]): r for r in self.rows(
            f"SELECT d.*,{accepted} AS accepted_preparation FROM annual_decisions d {preparation_join} "
            "WHERE d.year IN (?,?)", (year - 1, year)
        )}
        decided_later = {key[len(_LATER_PREFIX):]: value for key, value in self.store._connection.execute(
            f"SELECT key,value FROM {settings_table(self.store._connection)} WHERE key GLOB 'annual_later:*'")}
        grouped = defaultdict(list)
        for row in self.rows(
            "SELECT * FROM annual_observations WHERE observed<? ORDER BY observed DESC", (f"{year:04d}-01-01",)
        ):
            grouped[row["title"], row["category"]].append(row)
        result = []
        for key, observations in grouped.items():
            latest = observations[0]
            observed = _day(latest["observed"])
            preparation = _anniversary(observed, year)
            previous = [item for item in events[latest["anchor"]] if item.year == observed.year]
            next_events = [item for item in events[latest["anchor"]] if item.year == year]
            anchor = ""
            observed_anchor = target_anchor = anchor_offset = None
            if previous and next_events:
                old_event = min(previous, key=lambda item: abs(item - observed))
                anchor_anniversary = _anniversary(old_event, year)
                target = min(next_events, key=lambda item: abs(item - anchor_anniversary))
                offset = observed - old_event
                try:
                    preparation = target + offset
                except OverflowError:
                    pass
                else:
                    anchor = latest["anchor"]
                    observed_anchor, target_anchor, anchor_offset = old_event.isoformat(), target.isoformat(), offset.days
            decision = decisions.get((*key, year), {})
            prior_state = decisions.get((*key, year - 1), {}).get("state")
            prior_evidence = prior_state if prior_state in ("올해 해당 없음", "다시 올 수 있음") else None
            shown_preparation = decision.get("accepted_preparation") or preparation.isoformat()
            later_until = None
            if decision.get("state") == "아직 모름":
                recorded = decided_later.get(f"{year}:{key[0]}\x1f{key[1]}")
                try:
                    decided = date.fromisoformat(recorded) if recorded else date.min
                    later_until = _resurface(decided, date.fromisoformat(shown_preparation)).isoformat()
                except (ValueError, OverflowError):
                    later_until = None
            result.append({"title": key[0], "category": key[1], "year": year, "observed": observed.isoformat(),
                           "anchor": anchor, "observed_anchor": observed_anchor, "target_anchor": target_anchor,
                           "anchor_offset": anchor_offset, "preparation": shown_preparation, "later_until": later_until,
                           "prior_decision": prior_evidence,
                           "evidence_years": len({_day(item["observed"]).year for item in observations}),
                           "state": decision.get("state", "확인 대기"), "task_id": decision.get("task_id")})
        return sorted(result, key=lambda item: (item["preparation"], item["title"]))

    def annual_start_month(self, basis: str) -> int:
        if basis == "calendar":
            return 1
        if basis not in _YEAR_MONTH_KEYS:
            raise ValueError("연도 기준을 선택하세요.")
        try:
            value = int(self.store.get_setting(_YEAR_MONTH_KEYS[basis], "3"))
        except (ValueError, TypeError):
            value = 3
        return value if 1 <= value <= 12 else 3

    def set_annual_start_month(self, basis: str, month: int) -> None:
        if basis not in _YEAR_MONTH_KEYS or type(month) is not int or not 1 <= month <= 12:
            raise ValueError("학사 또는 회계 연도의 시작월을 선택하세요.")
        self.store.set_setting(_YEAR_MONTH_KEYS[basis], str(month))

    def annual_period(self, year: int, basis: str) -> tuple[date, date]:
        if not 1 <= year <= 9998:
            raise ValueError("계획 연도를 확인하세요.")
        start = self.annual_start_month(basis)
        return date(year, start, 1), date(year + 1, start, 1)

    def current_annual_selection(self, on: date | None = None) -> tuple[int, str]:
        current = on or today()
        basis = self.store.get_setting("annual_year_basis")
        if basis not in _YEAR_MONTH_KEYS:
            basis = "calendar"
        year = current.year - (current.month < self.annual_start_month(basis))
        return year, basis

    def annual_period_candidates(self, year: int, basis: str) -> list[dict]:
        start, end = self.annual_period(year, basis)
        results = self.annual_candidates(year)
        if start.month != 1:
            results.extend(self.annual_candidates(year + 1))
        return sorted(
            (item for item in results if start.isoformat() <= item["preparation"] < end.isoformat()),
            key=lambda item: (item["preparation"], item["title"]),
        )

    def decide_annual(self, candidate: dict, choice: str, start: date | None = None, due: date | None = None) -> int | None:
        """Record the answer to a yearly forecast. ``start`` / ``due`` (only for "올해도 진행") replace the forecast's
        start day and give the new task a deadline; the forecast itself (and so the evidence check) stays as it was."""
        if choice not in ("올해도 진행", "아직 모름", "올해 해당 없음", "다시 올 수 있음"):
            raise ValueError("연간 업무 결정을 선택하세요.")
        if (start is not None or due is not None) and choice != "올해도 진행":
            raise ValueError("착수일과 마감일은 업무로 전환할 때만 정할 수 있습니다.")
        for value in (start, due):
            if value is not None and (type(value) is not date or not 1 <= value.year <= 9998):
                raise ValueError("날짜를 확인하세요.")
        if start is not None and due is not None and due < start:
            raise ValueError("마감일은 착수일보다 빠를 수 없습니다.")
        key = candidate["title"], candidate["category"], candidate["year"]
        with self.store._write() as db:
            current = db.execute(
                "SELECT state,task_id FROM annual_decisions WHERE title=? AND category=? AND year=?", key
            ).fetchone()
            if current is not None and current["task_id"] is not None:
                raise ValueError("이미 업무로 전환했습니다.")
            actual = next((item for item in self.annual_candidates(key[2])
                           if (item["title"], item["category"]) == key[:2]), None)
            evidence_keys = ("observed", "evidence_years", "anchor", "observed_anchor", "target_anchor", "anchor_offset",
                             "prior_decision", "preparation", "state", "task_id")
            if actual is None or any(actual[field] != candidate.get(field) for field in evidence_keys):
                raise ValueError("연간 업무 상태가 변경되었습니다.")
            task_id = None
            if choice == "올해도 진행":
                task_id = self.store._insert_task(db, key[0], due.isoformat() if due is not None else None)
                db.execute("INSERT INTO task_board(task_id,state,category) VALUES (?,'할 일',?)", (task_id, key[1]))
                save_annual_preparation(db, task_id, start or _day(actual["preparation"]))
            db.execute(
                "INSERT OR REPLACE INTO annual_decisions(title,category,year,state,task_id) VALUES (?,?,?,?,?)",
                (*key, choice, task_id),
            )
            write_setting(db, _later_key(key[0], key[1], key[2]), today().isoformat() if choice == "아직 모름" else None)
            return task_id

    def archive_task(self, task_id: int, *, cancel: bool = False) -> bool:
        from .command_store import record_task_change, task_change_before

        with self.store._write() as db:
            before = task_change_before(db, task_id)
            if not self.archive_in_transaction(db, task_id, cancel=cancel):
                return False
            record_task_change(db, task_id, before, "cancel" if cancel else "archive")
            return True

    @staticmethod
    def archive_in_transaction(db, task_id: int, *, cancel: bool = False) -> bool:
        annual = cancel and db.execute(
            "SELECT 1 FROM annual_decisions WHERE task_id=? AND state='올해도 진행'", (task_id,)
        ).fetchone() is not None
        inserted = db.execute(
            "INSERT OR IGNORE INTO task_archive(task_id,archived_utc,annual_cancellation) "
            "SELECT id,?,? FROM tasks WHERE id=?",
            (_utc_now(), int(annual), task_id),
        ).rowcount == 1
        if not inserted:
            return False
        if annual:
            db.execute("INSERT INTO annual_cancellation_checks(task_id,requested_utc) VALUES (?,?)", (task_id, _utc_now()))
        elif cancel:
            db.execute("INSERT INTO workspace_cancelled(task_id,at_utc) VALUES (?,?)", (task_id, _utc_now()))
        db.execute("UPDATE missed_reminders SET acknowledged=1 WHERE task_id=? AND acknowledged=0", (task_id,))
        sync_auto_return(db, task_id)
        _event(db, task_id, "연간 전환 업무 취소" if annual else "업무 취소" if cancel else "보관")
        return True

    def archived(self) -> list[dict]:
        return self.rows("SELECT a.task_id AS id,t.title,a.archived_utc,a.annual_cancellation,"
                         "CASE WHEN a.annual_cancellation=1 THEN '연간 전환 취소' WHEN c.task_id IS NOT NULL "
                         "THEN '취소' ELSE '보관' END AS status FROM task_archive a JOIN tasks t ON t.id=a.task_id "
                         "LEFT JOIN workspace_cancelled c ON c.task_id=a.task_id ORDER BY a.archived_utc DESC")

    def restore_task(self, task_id: int) -> bool:
        from .command_store import record_task_change, task_change_before

        with self.store._write() as db:
            before = task_change_before(db, task_id)
            if not db.execute("DELETE FROM task_archive WHERE task_id=? AND annual_cancellation=0", (task_id,)).rowcount:
                return False
            db.execute("DELETE FROM workspace_cancelled WHERE task_id=?", (task_id,))
            sync_auto_return(db, task_id)
            _event(db, task_id, "보관 해제")
            record_task_change(db, task_id, before, "restore")
            return True

    def _archive_source_entries(self, task_id: int) -> list[dict]:
        return self.rows(
            """
            SELECT r.id, r.state IN ('pending','ready') OR EXISTS (
                SELECT 1 FROM ai_task_sources other WHERE other.request_id=r.id AND other.task_id<>a.task_id
            ) AS shared
            FROM task_archive a JOIN ai_task_sources s ON s.task_id=a.task_id
            JOIN ai_registration_requests r ON r.id=s.request_id WHERE a.task_id=? ORDER BY r.id
            """, (task_id,)
        )

    def archive_source_counts(self, task_id: int) -> tuple[int, int]:
        entries = self._archive_source_entries(task_id)
        shared = sum(row["shared"] for row in entries)
        return len(entries) - shared, shared

    def delete_archive_sources(self, task_id: int, expected: tuple[int, int]) -> tuple[int, int]:
        with self.store._write() as db:
            entries = self._archive_source_entries(task_id)
            shared = sum(row["shared"] for row in entries)
            counts = len(entries) - shared, shared
            if counts != expected or not db.execute(
                "SELECT 1 FROM task_archive WHERE task_id=?", (task_id,)
            ).fetchone():
                raise ValueError("원본 연결이 바뀌었습니다. 보관함에서 다시 확인하세요.")
            for item in entries:
                if item["shared"]:
                    continue
                source_id = item["id"]
                db.execute("DELETE FROM ai_registration_images WHERE request_id=?", (source_id,))
                db.execute("DELETE FROM ai_registration_documents WHERE request_id=?", (source_id,))
                db.execute("UPDATE ai_registration_requests SET input='',memo='' WHERE id=?", (source_id,))
                db.execute("INSERT INTO ai_deleted_sources(request_id,deleted_utc) VALUES (?,?)", (source_id, _utc_now()))
            if entries:
                db.execute("DELETE FROM ai_task_sources WHERE task_id=?", (task_id,))
                _event(db, task_id, "원본 삭제 또는 연결 해제")
        if counts[0]:
            self.store.collect_attachment_objects()
        return counts

    def annual_cancellations(self) -> list[dict]:
        return self.rows(
            "SELECT c.task_id AS id,t.title,d.year,c.requested_utc FROM annual_cancellation_checks c "
            "JOIN tasks t ON t.id=c.task_id JOIN annual_decisions d ON d.task_id=c.task_id "
            "WHERE c.answer IS NULL ORDER BY c.requested_utc"
        )

    def resolve_annual_cancellation(self, task_id: int, can_return: bool) -> bool:
        outcome = "다시 올 수 있음" if can_return else "올해 해당 없음"
        with self.store._write() as db:
            if not db.execute("UPDATE annual_cancellation_checks SET answer=?,answered_utc=? "
                              "WHERE task_id=? AND answer IS NULL", (outcome, _utc_now(), task_id)).rowcount:
                return False
            if db.execute("UPDATE annual_decisions SET state=?,task_id=NULL WHERE task_id=? AND state='올해도 진행'",
                          (outcome, task_id)).rowcount != 1:
                raise ValueError("연간 업무 연결이 변경되었습니다.")
            _event(db, task_id, outcome)
            return True

    def set_waiting(self, task_id: int, recheck: date, *, recheck_time: str | None = None, auto_return=False) -> bool:
        from .command_store import record_task_change, task_change_before

        if type(recheck) is not date:
            raise ValueError("재확인 날짜를 선택하세요.")
        day, clock = recheck.isoformat(), recheck_clock(recheck_time)
        with self.store._write() as db:
            row = db.execute(
                "SELECT b.state,b.waiting_prior_state FROM tasks t LEFT JOIN task_board b ON b.task_id=t.id "
                "WHERE t.id=? AND t.completed_at IS NULL AND " + _ACTIVE, (task_id,)
            ).fetchone()
            if row is None:
                return False
            before = task_change_before(db, task_id)
            prior = row["waiting_prior_state"] if row["state"] == "기다리는 중" else row["state"]
            db.execute(
                """
                INSERT INTO task_board(task_id,state,recheck_date,waiting_prior_state,waiting_revision)
                VALUES (?,'기다리는 중',?,?,hex(randomblob(16)))
                ON CONFLICT(task_id) DO UPDATE SET state=excluded.state,recheck_date=excluded.recheck_date,
                    waiting_prior_state=excluded.waiting_prior_state,waiting_revision=excluded.waiting_revision
                """, (task_id, day, prior or "할 일")
            )
            set_recheck_clock(db, task_id, clock)
            from .waiting import set_auto_return
            set_auto_return(db, task_id, auto_return)
            _event(db, task_id, "대기 재확인 설정 · " + recheck_text(day, clock))
            record_task_change(db, task_id, before, "waiting")
            return True

    def waiting_reviews(self, as_of: date | datetime | None = None) -> list[dict]:
        clock, extra_join = waiting_join(self.store._connection)
        instant = _review_time(as_of)
        through = f"{instant.date().isoformat()} {instant:%H:%M}"
        return self.rows(
            f"SELECT t.id,t.title,b.recheck_date,{clock} AS recheck_time,b.waiting_prior_state,b.waiting_revision,i.instance "
            "FROM tasks t JOIN task_board b ON b.task_id=t.id JOIN task_instances i ON i.task_id=t.id "
            f"{extra_join} WHERE t.completed_at IS NULL AND b.state='기다리는 중' "
            f"AND b.recheck_date || ' ' || COALESCE({clock},'00:00')<=? AND "
            + _ACTIVE + " ORDER BY b.recheck_date,recheck_time,t.id", (through,)
        )

    def resolve_waiting(self, expected: dict, action: str, next_day: date | None = None,
                        as_of: date | datetime | None = None, *, recheck_time: str | None = None) -> bool:
        from .command_store import record_task_change, task_change_before

        instant = _review_time(as_of)
        clock = recheck_clock(recheck_time) if action == "계속 대기" else None
        if action not in ("계속 대기", "이전 상태 복귀", "완료"):
            raise ValueError("대기 업무의 처리 방식을 확인하세요.")
        if action == "계속 대기" and (
            type(next_day) is not date or recheck_moment(next_day.isoformat(), clock, KST) <= instant
        ):
            raise ValueError("다음 재확인 날짜와 시각을 현재보다 뒤로 선택하세요.")
        with self.store._write() as db:
            if expected not in self.waiting_reviews(instant):
                return False
            task_id = expected["id"]
            before = task_change_before(db, task_id)
            if action == "계속 대기":
                db.execute("UPDATE task_board SET recheck_date=?,waiting_revision=hex(randomblob(16)) WHERE task_id=?",
                           (next_day.isoformat(), task_id))
                set_recheck_clock(db, task_id, clock)
            else:
                db.execute("UPDATE task_board SET state=?,recheck_date=NULL,waiting_prior_state=NULL,"
                           "waiting_revision=NULL WHERE task_id=?", (expected["waiting_prior_state"], task_id))
                if action == "완료":
                    db.execute("UPDATE tasks SET completed_at=? WHERE id=?", (_utc_now(), task_id))
            if action != "완료":
                _event(db, task_id, "대기 재확인 연기 · " + recheck_text(next_day.isoformat(), clock)
                       if next_day else "대기에서 복귀")
            record_task_change(db, task_id, before, "waiting")
            return True

    def recurrences(self) -> list[dict]:
        existing = self.rows("SELECT * FROM recurrence_rules ORDER BY is_active DESC,id DESC")
        schedules = {r["rule_id"]: r for r in self.rows("SELECT * FROM recurrence_schedules")} if repeats.has_schema(
            self.store._connection
        ) else {}
        for item in existing:
            detail = schedules.get(item["id"], {})
            encoded = detail.get("schedule")
            item["schedule"] = encoded
            item["revision"] = detail.get("revision", 0)
            if encoded:
                rule = repeats.RecurrenceRule.decode(encoded)
                item["frequency"] = rule.frequency
                if item["is_active"] and rule.frequency == "academic" and repeats._academic_day(
                    self.store._connection, rule
                ) is None:
                    item["pending"] = True
            else:
                item["frequency"] = "daily" if item["interval_days"] == 1 else "weekly"
        return existing

    def _prepare_repeat_schema(self, db) -> None:
        if not repeats.has_schema(db):
            self.store.migration_backup = self.store._snapshot_before_migration()
            repeats.prepare_schema(db)

    def repeat_academic_events(self) -> list[dict]:
        if not self.store._connection.execute("SELECT 1 FROM academic_events LIMIT 1").fetchone():
            return []
        with self.store._write() as db:
            self._prepare_repeat_schema(db)
            if any(column[1] == "end_day" for column in db.execute("PRAGMA table_info(academic_events)")):
                return [dict(row) for row in db.execute("""SELECT i.*,e.end_day,e.kind FROM academic_event_ids i
                    LEFT JOIN academic_events e ON e.name=i.name AND e.day=i.day ORDER BY i.day,i.name""")]
            return [dict(row) for row in db.execute("SELECT * FROM academic_event_ids ORDER BY day,name")]

    def move_academic_event(self, event_id: int, expected: date, scheduled: date) -> bool:
        with self.store._write() as db:
            self._prepare_repeat_schema(db)
            return self._move_academic_event(db, event_id, expected, scheduled)

    def _move_academic_event(self, db, event_id: int, expected: date, scheduled: date) -> bool:
        """The move itself, inside the caller's transaction (the app's change and the AI app's update share it)."""
        from .academic_events import HOLIDAY_KIND
        from .academic_impact import queue

        current = db.execute("SELECT name,day FROM academic_event_ids WHERE id=?", (event_id,)).fetchone()
        if current is None or current["day"] != expected.isoformat():
            return False
        if scheduled == expected:
            return True
        if db.execute("SELECT 1 FROM academic_events WHERE name=? AND day=?",
                      (current["name"], scheduled.isoformat())).fetchone():
            raise ValueError(f"‘{current['name']}’ 일정이 {scheduled.isoformat()}에 이미 있습니다. 다른 날짜를 고르세요.")
        repeats.freeze_academic_preparations(db, event_id, expected, read_workday_calendar(self.store))
        kind = db.execute("SELECT kind FROM academic_events WHERE name=? AND day=?",
                          (current["name"], expected.isoformat())).fetchone()[0]
        changed = db.execute("""
            UPDATE academic_events SET day=? WHERE day=? AND (name,day)=(
                SELECT name,day FROM academic_event_ids WHERE id=?
            )
            """, (scheduled.isoformat(), expected.isoformat(), event_id)).rowcount == 1
        if changed:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_reminders'").fetchone():
                db.execute("UPDATE OR REPLACE reference_reminders SET day=? WHERE kind='학사' AND title=? AND day=?",
                           (scheduled.isoformat(), current["name"], expected.isoformat()))
            write_setting(db, f"{_MOVED_PREFIX}{current['name']}\x1f{expected.isoformat()}", scheduled.isoformat())
            write_setting(db, f"{_MOVED_PREFIX}{current['name']}\x1f{scheduled.isoformat()}", None)
            if kind != HOLIDAY_KIND:  # a public-holiday style closure never "moves" a task's deadline
                queue(db, event_id, current["name"], expected, scheduled)
        return changed

    def add_repeat(self, title: str, rule: repeats.RecurrenceRule, *, through: date | None = None,
                   transaction=None) -> int:
        title = _title(title)
        with (self.store._write() if transaction is None else nullcontext(transaction)) as db:
            self._prepare_repeat_schema(db)
            rule_id = db.execute(
                "INSERT INTO recurrence_rules(title,first_date,interval_days) VALUES (?,?,?)",
                (title, rule.first.isoformat(), 1 if rule.frequency == "daily" else 7),
            ).lastrowid
            db.execute("INSERT INTO recurrence_schedules(rule_id,schedule) VALUES (?,?)", (rule_id, rule.encode()))
            self._materialize_recurrences(db, through or today(), rule_id)
            return rule_id

    def update_repeat(self, rule_id: int, revision: int, title: str, rule: repeats.RecurrenceRule, *,
                      through: date | None = None, scope: str = "future", transaction=None) -> bool:
        effective = through or today()
        if scope not in {"future", "whole"}:
            raise ValueError("반복 규칙의 적용 범위를 확인하세요.")
        with (self.store._write() if transaction is None else nullcontext(transaction)) as db:
            self._prepare_repeat_schema(db)
            current = db.execute("""
                SELECT COALESCE(s.revision,0),r.title,r.first_date,r.interval_days,s.schedule,s.effective_date
                FROM recurrence_rules r
                LEFT JOIN recurrence_schedules s ON s.rule_id=r.id WHERE r.id=? AND r.is_active=1
                """, (rule_id,)).fetchone()
            if current is None or current[0] != revision:
                return False
            self._materialize_recurrences(db, effective, rule_id)
            previous = current[4] or repeats.RecurrenceRule(_day(current[2]), "daily" if current[3] == 1 else "weekly").encode()
            db.execute("""INSERT INTO recurrence_schedule_history(rule_id,revision,title,schedule,effective_date)
                          VALUES(?,?,?,?,?)""",
                       (rule_id, revision, current[1], previous, current[5]))
            db.execute("UPDATE recurrence_rules SET title=?,first_date=? WHERE id=?",
                       (_title(title), rule.first.isoformat(), rule_id))
            # Either scope applies the pattern to every occurrence that has not been created yet. A past occurrence
            # under a changed pattern (e.g. last Monday after Mon→Tue) is never created retroactively.
            boundary = max(rule.first, effective + timedelta(days=1)) if effective < date.max else date.max
            db.execute("""
                INSERT INTO recurrence_schedules(rule_id,schedule,effective_date,revision) VALUES (?,?,?,?)
                ON CONFLICT(rule_id) DO UPDATE SET schedule=excluded.schedule,effective_date=excluded.effective_date,
                revision=excluded.revision
                """, (rule_id, rule.encode(), boundary.isoformat(), revision + 1))
            return True

    def preview_recurrences(self, start: date, end: date) -> list[repeats.Occurrence]:
        if not 0 <= (end - start).days <= 366:
            raise ValueError("반복 미리보기는 한 번에 1년 범위까지 볼 수 있습니다.")
        return repeats.preview(self.store._connection, read_workday_calendar(self.store), start, end)

    def skip_repeat_occurrence(self, occurrence: repeats.Occurrence, *, transaction=None) -> bool:
        return self._change_repeat_occurrence(occurrence, transaction=transaction)

    def update_repeat_occurrence(self, occurrence: repeats.Occurrence, title: str, due: date) -> bool:
        return self._change_repeat_occurrence(occurrence, title=_title(title), due=due)

    def _change_repeat_occurrence(self, occurrence: repeats.Occurrence, *,
                                  title: str | None = None, due: date | None = None, transaction=None) -> bool:
        with (self.store._write() if transaction is None else nullcontext(transaction)) as db:
            self._prepare_repeat_schema(db)
            if occurrence not in self.preview_recurrences(occurrence.due, occurrence.due):
                return False
            if not db.execute("SELECT 1 FROM recurrence_schedules WHERE rule_id=?", (occurrence.rule_id,)).fetchone():
                row = db.execute("SELECT first_date,interval_days FROM recurrence_rules WHERE id=?",
                                 (occurrence.rule_id,)).fetchone()
                rule = repeats.RecurrenceRule(_day(row[0]), "daily" if row[1] == 1 else "weekly")
                db.execute("INSERT INTO recurrence_schedules(rule_id,schedule) VALUES (?,?)",
                           (occurrence.rule_id, rule.encode()))
            if title is not None and due is not None:
                return db.execute("""
                    INSERT INTO recurrence_overrides(rule_id,slot,nominal_date,due_date,title) VALUES (?,?,?,?,?)
                    ON CONFLICT(rule_id,slot) DO UPDATE SET due_date=excluded.due_date,title=excluded.title
                    """, (occurrence.rule_id, occurrence.slot, occurrence.nominal.isoformat(), due.isoformat(), title),
                ).rowcount == 1
            return db.execute(
                "INSERT OR IGNORE INTO recurrence_slots(rule_id,slot,nominal_date) VALUES (?,?,?)",
                (occurrence.rule_id, occurrence.slot, occurrence.nominal.isoformat()),
            ).rowcount == 1

    def add_recurrence(self, title: str, first: date, interval_days: int) -> int:
        if interval_days not in (1, 7):
            raise ValueError("매일 또는 매주 반복을 선택하세요.")
        with self.store._write() as db:
            rule_id = db.execute("INSERT INTO recurrence_rules(title,first_date,interval_days,is_active) VALUES (?,?,?,1)",
                                 (_title(title), first.isoformat(), interval_days)).lastrowid
            self._materialize_recurrences(db, today())
            return rule_id

    def _materialize_recurrences(self, db, through: date, only_rule: int | None = None) -> int:
        added = 0
        advanced = {row[0] for row in repeats.schedules(db, only_rule)}
        rules = db.execute(
            "SELECT r.*,MAX(o.occurrence_date) AS last FROM recurrence_rules r "
            "LEFT JOIN recurrence_occurrences o ON o.rule_id=r.id WHERE r.is_active=1 AND (? IS NULL OR r.id=?) "
            "GROUP BY r.id", (only_rule, only_rule)
        ).fetchall()
        for rule in rules:
            if rule["id"] in advanced:
                continue
            offset = timedelta(days=rule["interval_days"])
            next_day = _day(rule["first_date"])
            if rule["last"]:
                last = _day(rule["last"])
                if (through - last).days < rule["interval_days"]:
                    continue
                next_day = last + offset
            while next_day <= through:
                stamp = next_day.isoformat()
                task = self.store._insert_task(db, rule["title"], stamp)
                db.execute("INSERT INTO recurrence_occurrences(rule_id,occurrence_date,task_id) VALUES (?,?,?)",
                           (rule["id"], stamp, task))
                added += 1
                if (through - next_day).days < rule["interval_days"]:
                    break
                next_day += offset
        return added + (repeats.materialize(db, self.store._insert_task, through, read_workday_calendar(self.store), only_rule)
                        if advanced else 0)

    def stop_recurrence(self, rule_id: int, through: date | None = None, *, transaction=None) -> bool:
        with (self.store._write() if transaction is None else nullcontext(transaction)) as db:
            self._materialize_recurrences(db, through or today(), rule_id)
            return db.execute("UPDATE recurrence_rules SET is_active=0 WHERE id=? AND is_active=1", (rule_id,)).rowcount == 1

    def list_habits(self) -> list[dict]:
        evidence = defaultdict(list)
        for row in self.rows("SELECT proposal_id,completed_utc FROM habit_evidence ORDER BY completed_utc DESC"):
            evidence[row["proposal_id"]].append(datetime.fromisoformat(row["completed_utc"]).astimezone(KST).date().isoformat())
        habits = self.rows("SELECT * FROM habit_proposals ORDER BY state<>'pending',id DESC")
        for item in habits:
            item["evidence"] = evidence[item["id"]]
        return habits

    def refresh_habits(self) -> int:
        with self.store._write() as db:
            return self._learn_habits(db)

    def completion_learning_enabled(self) -> bool:
        return self.store.get_setting("completion_learning", "0") == "1"

    def _learn_habits(self, db) -> int:
        if not self.completion_learning_enabled():
            return 0  # opt-in, off by default: existing suggestions stay, no new one is made
        grouped = defaultdict(dict)
        db.execute(
            "DELETE FROM habit_evidence WHERE proposal_id IN (SELECT h.id FROM habit_proposals h WHERE h.state='pending' "
            "AND EXISTS (SELECT 1 FROM habit_evidence e JOIN tasks t ON t.id=e.task_id "
            "WHERE e.proposal_id=h.id AND t.completed_at IS NOT e.completed_utc))"
        )
        db.execute("DELETE FROM habit_proposals WHERE state='pending' "
                   "AND NOT EXISTS (SELECT 1 FROM habit_evidence h WHERE h.proposal_id=habit_proposals.id)")
        for row in db.execute(
            """
            SELECT t.id,t.title,t.completed_at,COALESCE(b.category,'') AS category FROM tasks t
            LEFT JOIN task_board b ON b.task_id=t.id WHERE t.completed_at IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM recurrence_occurrences o WHERE o.task_id=t.id)
            AND NOT EXISTS (SELECT 1 FROM habit_reminder_occurrences o WHERE o.task_id=t.id)
            ORDER BY t.completed_at DESC
            """
        ):
            completed = datetime.fromisoformat(row["completed_at"]).astimezone(KST).date()
            grouped[row["title"], row["category"]].setdefault(completed, row)
        added = 0
        for key, completed in grouped.items():
            days = sorted(completed, reverse=True)[:3]
            if len(days) != 3:
                continue
            interval = (days[0] - days[1]).days
            if interval not in (1, 7) or (days[1] - days[2]).days != interval:
                continue
            cursor = db.execute(
                "INSERT OR IGNORE INTO habit_proposals(title,category,interval_days,state,proposed_utc) "
                "VALUES (?,?,?,'pending',?)", (*key, interval, _utc_now())
            )
            if cursor.rowcount != 1:
                continue
            db.executemany("INSERT INTO habit_evidence(proposal_id,task_id,completed_utc) VALUES (?,?,?)",
                           ((cursor.lastrowid, completed[day]["id"], completed[day]["completed_at"]) for day in days))
            added += 1
        return added

    def resolve_habit(self, habit_id: int, first_local: datetime | None) -> bool:
        now = datetime.now(KST).replace(tzinfo=None)
        first = first_local.replace(tzinfo=None, second=0, microsecond=0) if first_local else None
        if first is not None and first <= now:
            raise ValueError("앞으로의 첫 준비 알림 시각을 선택하세요.")
        with self.store._write() as db:
            if first and db.execute(
                "SELECT 1 FROM habit_evidence e JOIN tasks t ON t.id=e.task_id "
                "WHERE e.proposal_id=? AND t.completed_at IS NOT e.completed_utc", (habit_id,)
            ).fetchone():
                raise ValueError("완료 기록이 바뀌었습니다. 제안을 다시 갱신하세요.")
            changed = db.execute(
                "UPDATE habit_proposals SET state=?,first_local=? WHERE id=? AND state='pending'",
                ("active" if first else "dismissed", first.isoformat(timespec="minutes") if first else None, habit_id)
            ).rowcount == 1
            if changed and first:
                self._materialize_habits(db, now)
            return changed

    def _materialize_habits(self, db, now: datetime) -> int:
        added = 0
        for row in db.execute(
            "SELECT h.*,MAX(o.local_day) AS last FROM habit_proposals h LEFT JOIN habit_reminder_occurrences o "
            "ON o.proposal_id=h.id WHERE h.state='active' GROUP BY h.id"
        ).fetchall():
            first = datetime.fromisoformat(row["first_local"])
            interval = row["interval_days"]
            elapsed = max(0, (now.date() - first.date()).days)
            earliest = first + timedelta(days=(elapsed // interval) * interval)
            if earliest < now:
                if (date.max - earliest.date()).days < interval:
                    continue
                earliest += timedelta(days=interval)
            local_day = earliest.date().isoformat()
            if row["last"] and row["last"] >= local_day:
                continue
            utc = earliest.replace(tzinfo=KST).astimezone(timezone.utc).isoformat(timespec="microseconds")
            task = db.execute("INSERT INTO tasks(id,title,created_at,reminder_at,scheduled_utc) VALUES (?,?,?,?,?)",
                              (next_task_id(db), "준비 알림 · " + row["title"], _utc_now(), utc, _utc_now())).lastrowid
            db.execute("INSERT INTO habit_reminder_occurrences(proposal_id,local_day,task_id) VALUES (?,?,?)",
                       (row["id"], local_day, task))
            added += 1
        return added

    def stop_habit(self, habit_id: int) -> bool:
        with self.store._write() as db:
            if not db.execute("UPDATE habit_proposals SET state='stopped' WHERE id=? AND state='active'", (habit_id,)).rowcount:
                return False
            db.execute("UPDATE tasks SET reminder_at=NULL,scheduled_utc=NULL WHERE completed_at IS NULL "
                       "AND reminder_at>? AND id IN (SELECT task_id FROM habit_reminder_occurrences WHERE proposal_id=?)",
                       (_utc_now(), habit_id))
            return True

    def refresh_today(self, local_now: datetime | None = None) -> tuple[int, int]:
        now = local_now or datetime.now(KST)
        local = now.astimezone(KST).replace(tzinfo=None) if now.tzinfo is not None else now
        with self.store._write() as db:
            from .waiting import wake_timed_tasks
            wake_timed_tasks(db, local)
            self._fill_legacy_annual_preparations(db)
            return self._materialize_recurrences(db, local.date()), self._materialize_habits(db, local)

    def _fill_legacy_annual_preparations(self, db) -> None:
        from .annual_intake import enabled as has_annual_intake

        missing = ("AND NOT EXISTS (SELECT 1 FROM annual_preparations p WHERE p.task_id=d.task_id)"
                   if has_annual_preparations(db) else "")
        if has_annual_intake(db):
            missing += " AND NOT EXISTS (SELECT 1 FROM annual_source_conversions a WHERE a.task_id=d.task_id)"
        existing = defaultdict(set)
        for year, task_id in db.execute("SELECT d.year,d.task_id FROM annual_decisions d JOIN tasks t ON t.id=d.task_id "
                                        "WHERE d.state='올해도 진행' " + missing):
            existing[year].add(task_id)
        for year, tasks in existing.items():
            for candidate in self.annual_candidates(year):
                if candidate["task_id"] in tasks:
                    save_annual_preparation(db, candidate["task_id"], _day(candidate["preparation"]))

    def history(self, query: str = "") -> list[dict]:
        from .search_filters import query_tokens

        tokens = json.dumps(query_tokens(query.strip()), ensure_ascii=False)
        where = "kmatch(COALESCE(title,'')||' '||COALESCE(event,''),?)" if query.strip() else "1"
        values = (tokens,) if query.strip() else ()
        rows = LimitedRows(self.rows(
            f"SELECT at_utc,title,event,task_id FROM task_history WHERE {where} ORDER BY id DESC LIMIT {HISTORY_LIMIT}", values))
        rows.total = len(rows)
        if len(rows) >= HISTORY_LIMIT:
            rows.total = self.store._connection.execute(f"SELECT COUNT(*) FROM task_history WHERE {where}", values).fetchone()[0]
        return rows

    def search(self, query: str, *, category=None, status=None, priority=None, first=None, last=None,
               date_field="created") -> list[dict]:
        from .search_filters import query_tokens, validate_filters
        from .task_semantics import task_semantics_query

        validate_filters(query, category, status, priority, first, last, date_field)
        term = query.strip()
        tokens = json.dumps(query_tokens(term), ensure_ascii=False)
        filtered = any(value is not None for value in (category, status, priority, first, last))
        if not term and not filtered:
            return LimitedRows()
        _, extra_joins, importance = task_semantics_query(self.store._connection)
        memo = "tm.memo" if "task_memo tm" in extra_joins else "NULL"
        values = dict(term=term, tokens=tokens, category=category, status=status, priority=priority, first=first,
                      last=last, field=date_field, filtered=filtered)
        inner = f"""
            WITH task_rows AS (
                SELECT t.id,t.title,COALESCE(b.category,'') category,t.created_at,t.completed_at,
                    {importance} priority,d.due_date,{memo} memo,
                    CASE WHEN c.task_id IS NOT NULL OR a.annual_cancellation=1 THEN '취소'
                         WHEN a.task_id IS NOT NULL THEN '보관' WHEN t.completed_at IS NOT NULL THEN '끝남'
                         ELSE COALESCE(b.state,'할 일') END status
                FROM tasks t LEFT JOIN task_board b ON b.task_id=t.id
                LEFT JOIN task_archive a ON a.task_id=t.id LEFT JOIN workspace_cancelled c ON c.task_id=t.id
                LEFT JOIN task_plan p ON p.task_id=t.id LEFT JOIN task_deadlines d ON d.task_id=t.id
                {extra_joins}
            ), dated AS (
                SELECT *, CASE :field WHEN 'due' THEN due_date WHEN 'completed' THEN date(completed_at,'+9 hours')
                                    ELSE date(created_at,'+9 hours') END filter_day FROM task_rows
            ), scoped AS (
                SELECT * FROM dated WHERE (:category IS NULL OR category=:category)
                    AND (:status IS NULL OR status=:status) AND (:priority IS NULL OR priority=:priority)
                    AND (
                        (:field <> 'received' AND (:first IS NULL OR filter_day>=:first) AND (:last IS NULL OR filter_day<=:last))
                        OR (:field='received' AND (
                            (:first IS NULL AND :last IS NULL) OR EXISTS (
                                SELECT 1 FROM ai_task_sources l JOIN ai_registration_requests r ON r.id=l.request_id
                                WHERE l.task_id=dated.id AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id)
                                    AND (:first IS NULL OR date(r.created_utc,'+9 hours')>=:first)
                                    AND (:last IS NULL OR date(r.created_utc,'+9 hours')<=:last)
                            )
                        ))
                    )
            )
            SELECT * FROM (
                SELECT '업무' kind,id,title,category || ' · ' || status || CASE WHEN :term<>'' AND NOT kmatch(
                    COALESCE(title,'')||' '||COALESCE(category,''),:tokens) THEN ' · 메모에서 찾음' ELSE '' END detail,
                    created_at at FROM scoped
                WHERE :term='' OR kmatch(COALESCE(title,'')||' '||COALESCE(category,'')||' '||COALESCE(memo,''),:tokens)
                UNION ALL SELECT '기록',h.task_id,h.title,h.event,h.at_utc FROM task_history h
                    WHERE (NOT :filtered OR EXISTS (SELECT 1 FROM scoped s WHERE s.id=h.task_id))
                    AND (:term='' OR kmatch(COALESCE(h.title,'')||' '||COALESCE(h.event,''),:tokens))
                UNION ALL SELECT '원본',r.id,'자료 #'||r.id,substr(r.input,1,140),COALESCE(r.created_utc,'')
                FROM ai_registration_requests r WHERE NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id)
                    AND (:field <> 'received' OR ((:first IS NULL OR date(r.created_utc,'+9 hours')>=:first)
                                               AND (:last IS NULL OR date(r.created_utc,'+9 hours')<=:last)))
                    AND (:field='received' AND :category IS NULL AND :status IS NULL AND :priority IS NULL OR NOT :filtered
                         OR EXISTS (SELECT 1 FROM ai_task_sources l JOIN scoped s ON s.id=l.task_id WHERE l.request_id=r.id))
                    AND (:term='' OR kmatch(COALESCE(r.input,'')||' '||COALESCE(r.memo,''),:tokens) OR EXISTS (
                    SELECT 1 FROM ai_registration_documents d WHERE d.request_id=r.id AND
                    kmatch(COALESCE(d.file_name,'')||' '||COALESCE(d.extracted_text,''),:tokens)))
            )
            """
        rows = LimitedRows(self.rows(f"SELECT * FROM ({inner}) ORDER BY at DESC,id DESC LIMIT {SEARCH_LIMIT}", values))
        rows.total = len(rows)
        if len(rows) >= SEARCH_LIMIT:
            rows.total = self.store._connection.execute(f"SELECT COUNT(*) FROM ({inner})", values).fetchone()[0]
        return rows

    def report(self, first: date, last: date) -> list[dict]:
        groups = defaultdict(Counter)
        for task in self._report_tasks(first, last):
            category = task["category"] or "미분류"
            for name, key in (("등록", "created_at"), ("완료", "completed_at"), ("보관", "archived_utc")):
                if self._within(task[key], first, last):
                    groups[category][name] += 1
        return [{"분류": key, "등록": counts["등록"], "완료": counts["완료"], "보관": counts["보관"]}
                for key, counts in sorted(groups.items())]

    @staticmethod
    def _within(timestamp: str | None, first: date, last: date) -> bool:
        return bool(timestamp and first <= datetime.fromisoformat(timestamp).astimezone(KST).date() <= last)

    def _report_tasks(self, first: date | None = None, last: date | None = None) -> list[dict]:
        from .task_semantics import task_semantics_query

        if (first is None) != (last is None) or (first is not None and first > last):
            raise ValueError("기간의 시작일과 종료일을 확인하세요.")
        fields, joins, _ = task_semantics_query(self.store._connection)
        items = self.rows(
            f"""
            SELECT t.id,t.title,t.created_at,t.reminder_at,t.completed_at,b.category,d.due_date,p.due_time,p.internal_due,
                a.archived_utc,CASE WHEN c.task_id IS NOT NULL OR a.annual_cancellation=1 THEN '취소'
                    WHEN a.task_id IS NOT NULL THEN '보관' WHEN t.completed_at IS NOT NULL THEN '끝남'
                    ELSE COALESCE(b.state,'할 일') END AS status, {fields}
            FROM tasks t LEFT JOIN task_board b ON b.task_id=t.id LEFT JOIN task_deadlines d ON d.task_id=t.id
            LEFT JOIN task_plan p ON p.task_id=t.id LEFT JOIN task_archive a ON a.task_id=t.id
            LEFT JOIN workspace_cancelled c ON c.task_id=t.id {joins} ORDER BY t.id
            """
        )
        if first is None:
            return items
        return [item for item in items if any(self._within(item[key], first, last)
                                            for key in ("created_at", "completed_at", "archived_utc"))]

    @staticmethod
    def _display_timestamp(timestamp):
        return datetime.fromisoformat(timestamp).astimezone(KST).strftime("%Y-%m-%d %H:%M:%S") if timestamp else ""

    def export_tasks(self, destination: str | Path, first: date | None = None, last: date | None = None, *,
                     task_ids=None, replace: bool = False) -> Path:
        """Write the tasks (all, a report period, or only ``task_ids``) as CSV (UTF-8 with BOM) or XLSX.

        An existing file is replaced only with ``replace`` (after the caller asked the user); the file is written
        beside the target and swapped in, so a failure never leaves a half-written file.
        """
        from .task_semantics import DEADLINE_LABELS, IMPORTANCE_LABELS

        destination = Path(destination)
        if destination.suffix.lower() not in (".csv", ".xlsx"):
            raise ValueError("CSV 또는 XLSX 파일을 선택하세요.")
        if destination.exists() and not replace:
            raise FileExistsError("같은 이름의 파일이 이미 있습니다. 다른 이름을 선택하세요.")
        wanted = None if task_ids is None else set(task_ids)
        rows = [("번호", "업무명", "분류", "상태", "등록 시각 (KST)", "마감일", "마감 시각", "내부 마감",
                 "알림 (KST)", "완료 (KST)", "보관 (KST)", "중요도", "마감 출처", "마감 정확도", "추정 기한", "마감 원문 표현")]
        rows.extend((str(t["id"]), t["title"], t["category"] or "", t["status"],
                     self._display_timestamp(t["created_at"]), t["due_date"] or "", t["due_time"] or "",
                     t["internal_due"] or "", self._display_timestamp(t["reminder_at"]),
                     self._display_timestamp(t["completed_at"]), self._display_timestamp(t["archived_utc"]),
                     IMPORTANCE_LABELS[t["importance"]], DEADLINE_LABELS.get(t["deadline_source"], ""),
                     {"date": "날짜", "datetime": "날짜·시각", "period": "기간", "undetermined": "미정"}.get(t["deadline_precision"], ""),
                     t["estimated_due"] or "", t["deadline_raw"] or "")
                    for t in self._report_tasks(first, last) if wanted is None or t["id"] in wanted)
        staged = destination.with_name(f".{destination.stem}-{uuid4().hex[:8]}{destination.suffix}.tmp")
        try:
            if destination.suffix.lower() == ".csv":
                with staged.open("x", encoding="utf-8-sig", newline="") as stream:
                    csv.writer(stream).writerows(tuple(_spreadsheet_safe(cell) for cell in row) for row in rows)
            else:
                _write_xlsx(staged, rows)
            os.replace(staged, destination)
        finally:
            staged.unlink(missing_ok=True)
        self.last_export_count = len(rows) - 1
        return destination

    def backup(self, destination: str | Path, *, replace: bool = False) -> Path:
        with attachments.storage_lock(self.store.path):
            return (self.copy_database(self.store.path, destination, replace=True) if replace
                    else self.copy_database(self.store.path, destination))

    @property
    def backup_directory(self) -> Path:
        from . import app_paths

        return app_paths.backup_directory(self.store.path)

    def latest_backup_at(self) -> datetime | None:
        """Modification time (KST) of the newest automatic backup file in the backup directory; read-only."""
        newest = None
        try:
            for path in self.backup_directory.glob("automatic-*.sqlite3"):
                if path.is_file() and not path.is_symlink():
                    newest = max(newest or 0.0, path.stat().st_mtime)
        except OSError:
            return None
        return None if newest is None else datetime.fromtimestamp(newest, KST)

    @property
    def additional_backup_directory(self) -> Path | None:
        location = self.store.get_setting("additional_backup_root")
        if location is None:
            return None
        ident = self.store.get_setting("backup_workspace_id", "")
        if not Path(location).is_absolute() or not re.fullmatch(r"[0-9a-f]{32}", ident):
            raise ValueError("추가 자동 백업 위치 설정을 확인하세요.")
        return Path(location) / ("ScheduleHelper-" + ident)

    def set_additional_backup(self, directory):
        with self.store._write():
            if directory is None:
                self.store.set_setting("additional_backup_root", None)
                self.store.set_setting("additional_backup_device", None)
                return
            root = Path(directory).expanduser().resolve(strict=True)
            if not root.is_dir() or root.is_relative_to(self.backup_directory.resolve()):
                raise ValueError("로컬 자동 백업과 별개의 기존 폴더를 고르세요.")
            if root.parent == root:
                raise ValueError("드라이브 맨 위(루트)는 고를 수 없습니다. 그 안의 폴더를 고르세요.")
            database_folder = Path(self.store.path).resolve().parent
            if root == database_folder:
                raise ValueError("업무 파일이 있는 폴더와 같습니다. 원본과 같은 곳에는 백업이 의미가 없으니 다른 폴더나 다른 드라이브를 고르세요.")
            self.store.set_setting("backup_workspace_id", self.store.get_setting("backup_workspace_id") or uuid4().hex)
            self.store.set_setting("additional_backup_root", str(root))
            self.store.set_setting("additional_backup_device", str(root.stat().st_dev))
            try:
                same_disk = root.stat().st_dev == database_folder.stat().st_dev
            except OSError:
                same_disk = False
            return ("추가 백업 폴더가 업무 파일과 같은 디스크에 있습니다. 디스크가 고장 나면 둘 다 잃으니 가능하면 다른 드라이브나 USB를 고르세요."
                    if same_disk else None)

    def _extra_backup(self, current, source, *, refresh=True):
        directory = self.additional_backup_directory
        if directory is None:
            return
        try:
            root = directory.parent
            if (not root.is_dir() or root.resolve() != root
                    or str(root.stat().st_dev) != self.store.get_setting("additional_backup_device")):
                raise OSError("선택한 장치 또는 폴더가 연결되어 있지 않습니다.")
            directory.mkdir(exist_ok=True)
            self._publish_daily(current, directory, lambda path: self.copy_database(source, path), refresh=refresh)
            self._prune_backups(directory, current)
        except (OSError, ValueError, sqlite3.Error) as error:
            raise ExtraBackupError(f"{EXTRA_BACKUP_PREFIX} · {error}") from error

    def daily_backup(self, local_day: date | None = None, *, refresh: bool = True, extra_only: bool = False) -> Path | None:
        """Keep one automatic snapshot per day for at most 30 calendar days.

        A later call on the same day replaces that day's file with the current state (the old file stays until the
        new one is verified). ``extra_only`` only retries the additional folder from today's verified local file.
        """
        enabled = self.store.get_setting("automatic_backup", "on") != "off"
        if not enabled and not self.backup_directory.exists():
            return None
        current = local_day or today()
        directory = self.backup_directory
        directory.mkdir(exist_ok=True)
        if extra_only:
            destination = directory / f"automatic-{current.isoformat()}.sqlite3"
            if not enabled or not destination.is_file() or destination.is_symlink():
                return None
            self._extra_backup(current, destination)
            return destination
        destination = self._publish_daily(current, directory, self.backup, refresh=refresh) if enabled else None
        self._prune_backups(directory, current)
        if destination:
            self._extra_backup(current, destination)
        return destination

    def backup_files(self, limit: int = 8) -> list[dict]:
        """Newest automatic and reset-recovery snapshots with date, size and kind; read-only."""
        rows = []
        try:
            for path in self.backup_directory.glob("automatic-*.sqlite3"):
                if path.is_file() and not path.is_symlink():
                    stat = path.stat()
                    rows.append(dict(name=path.name, path=path, size=stat.st_size,
                                     moment=datetime.fromtimestamp(stat.st_mtime, KST), reset="-reset-" in path.name))
        except OSError:
            return []
        return sorted(rows, key=lambda row: row["moment"], reverse=True)[:limit]

    @staticmethod
    def _publish_daily(current, directory, copy, *, refresh=False):
        if directory.resolve() != directory:
            raise OSError("자동 백업 폴더에 링크나 재분석 경로가 있습니다.")
        destination = directory / f"automatic-{current.isoformat()}.sqlite3"
        if destination.is_symlink():
            raise OSError("자동 백업 대상은 실제 파일이어야 합니다.")
        if destination.exists() and refresh:
            staged = directory / f".refresh-{uuid4().hex}.sqlite3"
            try:
                copy(staged)
                with closing(sqlite3.connect(staged.as_uri() + "?mode=ro", uri=True)) as verified:
                    validate_workspace_snapshot(verified, full=True)
                os.replace(staged, destination)
            finally:
                staged.unlink(missing_ok=True)
            return destination
        if not destination.exists():
            try:
                copy(destination)
            except FileExistsError:
                if not destination.is_file() or destination.is_symlink():
                    raise
        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as verified:
            validate_workspace_snapshot(verified, full=True)
        return destination

    @staticmethod
    def _prune_backups(directory, current):
        if directory.resolve() != directory:
            raise OSError("자동 백업 폴더에 링크나 재분석 경로가 있습니다.")
        threshold = current - timedelta(days=min(29, (current - date.min).days))
        for path in directory.iterdir():
            match = re.fullmatch(r"automatic-(\d{4}-\d{2}-\d{2})(?:-reset-[0-9a-f]{32})?\.sqlite3", path.name)
            if match and path.is_file():
                try:
                    snapshot_date = _day(match[1])
                except ValueError:
                    continue
                if snapshot_date < threshold:
                    path.unlink()

    @staticmethod
    def copy_database(source: str | Path, destination: str | Path, *, replace: bool = False) -> Path:
        """Publish a verified, self-contained copy. ``replace`` (after the user confirmed) swaps an existing file at the end."""
        source, destination = Path(source).resolve(), Path(destination).resolve()
        if source == destination:
            raise FileExistsError("현재 사용 중인 파일과 다른 이름을 선택하세요.")
        if destination.exists() and (not replace or destination.is_dir()):
            raise FileExistsError("새 백업/복원 파일 이름을 선택하세요.")
        with tempfile.NamedTemporaryFile(prefix=".schedule-backup-", suffix=".sqlite3",
                                         dir=destination.parent, delete=False) as scratch:
            temporary = Path(scratch.name)
        try:
            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)) as original:
                with closing(sqlite3.connect(temporary, timeout=5)) as backup:
                    original.backup(backup)
                    backup.execute("PRAGMA journal_mode=DELETE")
                    attachments.snapshot_bytes(backup, source)
                    with backup:
                        # Retire the authorization for a destructive reset in each recovery copy.
                        if backup.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='command_batches'").fetchone():
                            backup.execute("""UPDATE command_batches SET state='dismissed',fingerprint=NULL
                                WHERE state IN ('pending','review') AND CASE WHEN json_valid(targets)
                                THEN json_type(targets,'$._reset') IS NOT NULL ELSE 0 END""")
                        validate_workspace_snapshot(backup, full=True)
            # SQLite has closed the fully checked snapshot. Publish it in one step.
            # On Windows rename rejects existing destinations; on POSIX use a hard link.
            if replace and destination.exists():
                os.replace(temporary, destination)
            elif os.name == "nt":
                temporary.rename(destination)
            else:
                os.link(temporary, destination)
            return destination
        finally:
            temporary.unlink(missing_ok=True)


def _spreadsheet_safe(value: str) -> str:
    index = 0
    while index < len(value) and (value[index].isspace() or unicodedata.category(value[index]) in ("Cc", "Cf")):
        index += 1
    tail = value[index:]
    return "'" + value if (value.startswith(("\t", "\r", "\n")) or tail.startswith(
        ("=", "+", "-", "@", "＝", "＋", "－", "＠")
    )) else value


def _write_xlsx(destination: Path, rows: list[tuple[str, ...]]) -> None:
    spreadsheet = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    docrels = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    rels = "http://schemas.openxmlformats.org/package/2006/relationships"
    types = "http://schemas.openxmlformats.org/package/2006/content-types"
    family = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    if len(rows) > 1_048_576 or any(len(cell) > 32_767 for row in rows for cell in row):
        raise ValueError("Excel 행 또는 셀의 크기 한도를 넘었습니다. CSV를 사용하세요.")

    ET.register_namespace("", spreadsheet)
    sheet = ET.Element(f"{{{spreadsheet}}}worksheet")
    sheet_data = ET.SubElement(sheet, f"{{{spreadsheet}}}sheetData")
    for index, row in enumerate(rows, 1):
        item = ET.SubElement(sheet_data, f"{{{spreadsheet}}}row", {"r": str(index)})
        for column, value in enumerate(row):
            cell = ET.SubElement(item, f"{{{spreadsheet}}}c", {"r": f"{chr(65 + column)}{index}", "t": "inlineStr"})
            inline = ET.SubElement(cell, f"{{{spreadsheet}}}is")
            text = ET.SubElement(inline, f"{{{spreadsheet}}}t", {"{http://www.w3.org/XML/1998/namespace}space": "preserve"})
            text.text = "".join(char if ord(char) >= 32 or char in "\t\r\n" else f"_x{ord(char):04X}_" for char in value)
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as book:
        book.writestr("[Content_Types].xml", f'<Types xmlns="{types}">'
                      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                      '<Default Extension="xml" ContentType="application/xml"/>'
                      f'<Override PartName="/xl/workbook.xml" ContentType="{family}sheet.main+xml"/>'
                      f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{family}worksheet+xml"/></Types>')
        book.writestr("_rels/.rels", f'<Relationships xmlns="{rels}"><Relationship Id="rId1" '
                      f'Type="{docrels}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr("xl/workbook.xml", f'<workbook xmlns="{spreadsheet}" xmlns:r="{docrels}"><sheets>'
                      '<sheet name="업무" sheetId="1" r:id="rId1"/></sheets></workbook>')
        book.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{rels}"><Relationship Id="rId1" '
                      f'Type="{docrels}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        book.writestr("xl/worksheets/sheet1.xml", ET.tostring(sheet, encoding="utf-8", xml_declaration=True))
