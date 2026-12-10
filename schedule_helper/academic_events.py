"""Academic calendar events (학사 일정): school-set dates and periods that are not tasks.

Qt-free so the desktop, the MCP server and the tests share one rule set. The storage is the existing
``academic_events`` table (primary key ``(name, day)``; ``day`` is the first day) plus the stable number in
``academic_event_ids`` that repeat rules, task anchors and the change log refer to.  Design: docs/design/ACADEMIC-EVENTS.md.

Every write that is given an ``actor`` is recorded in the change log as entity kind ``academic_event`` (one transaction
per event), so an AI app's batch can be undone as a whole (``command_store`` calls :func:`snapshot` and :func:`restore`).
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

from .korean_holidays import KOREAN_HOLIDAYS
from .workspace_settings import settings_table, write_setting

KINDS = ("학기·방학", "공휴일·휴업", "수강·등록", "성적·시험", "행사", "기타")
DEFAULT_KIND = "기타"
HOLIDAY_KIND = "공휴일·휴업"
KIND_COLORS = {"학기·방학": "#6B7C8F", "공휴일·휴업": "#B4443C", "수강·등록": "#2F7F5F",
               "성적·시험": "#A9741A", "행사": "#2F7F8F", "기타": "#8092A6"}
KIND_SHORT = {"학기·방학": "학기", "공휴일·휴업": "휴업", "수강·등록": "수강", "성적·시험": "시험", "행사": "행사", "기타": ""}
ORIGINS = ("manual", "file", "agent", "task")
MAX_BATCH = 120
MAX_SPAN_DAYS = 366
TITLE_LIMIT = 300
URL_LIMIT = 500
MEMO_LIMIT = 2000
MOVED_PREFIX = "academic_moved:"
RECENT_LIMIT = 20
_FIELDS = ("name", "day", "end_day", "kind", "source_url", "memo", "origin", "edited", "created_utc")
# Checked in this order: "계절학기 수강신청" is 수강·등록, "성적 이의신청" is 성적·시험, a closure day is 공휴일·휴업.
_KEYWORDS = (
    (HOLIDAY_KIND, ("공휴일", "휴업", "개교기념", "대체공휴", "대체휴일", "신정", "설날", "추석", "탄신", "성탄", "현충",
                    "광복", "개천", "한글날", "어린이날", "부처", "삼일절")),
    ("성적·시험", ("시험", "고사", "성적", "이의")),
    ("수강·등록", ("수강", "정정", "등록", "휴학", "복학", "신청", "납부", "졸업신청")),
    ("행사", ("입학식", "졸업식", "오리엔테이션", "축제", "행사")),
    ("학기·방학", ("방학", "개강", "종강", "학기", "개시", "종료")),
)
_ALIASES = {"학기": "학기·방학", "방학": "학기·방학", "공휴일": "공휴일·휴업", "휴업": "공휴일·휴업", "수강": "수강·등록",
            "등록": "수강·등록", "시험": "성적·시험", "성적": "성적·시험"}


def classify(title: str) -> str:
    """The kind the title's words point to (the 4.5 dictionary of the design); 기타 when none matches."""
    text = "".join(str(title).split())
    for kind, words in _KEYWORDS:
        if any(word in text for word in words):
            return kind
    return DEFAULT_KIND


def display_kind(value) -> str:
    """A stored kind as shown: a value this version does not know reads as 기타 (never an error)."""
    return value if value in KINDS else DEFAULT_KIND


def parse_kind(value) -> str | None:
    """A kind the caller named (exact name or a short alias), None when it does not name one."""
    text = str(value or "").strip()
    return text if text in KINDS else _ALIASES.get(text)


def parse_day(value, label="날짜") -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError(f"{label}는 YYYY-MM-DD 형식이어야 합니다(예: 2026-12-21). 받은 값: {text!r}")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label}가 달력에 없는 날짜입니다: {text}") from None


def check_span(start: date, end: date | None, label="") -> date | None:
    """``end`` as stored: None for a one-day event, otherwise a day on or after ``start`` within 366 days."""
    prefix = f"{label}: " if label else ""
    if end is None or end == start:
        return None
    if end < start:
        raise ValueError(f"{prefix}종료일({end})이 시작일({start})보다 빠릅니다. 시작일과 종료일을 확인하세요.")
    if (end - start).days + 1 > MAX_SPAN_DAYS:
        raise ValueError(f"{prefix}기간은 최대 {MAX_SPAN_DAYS}일입니다({start} ~ {end}). 기간을 나누어 등록하세요.")
    return end


def clean_item(item: dict, *, label="", default_origin="manual", source_url=None) -> dict:
    """One event the way it is stored; ValueError (Korean, prefixed with ``label``) for anything that does not fit."""
    prefix = f"{label}: " if label else ""
    title = " ".join(str(item.get("title") or "").split())
    if not title:
        raise ValueError(f"{prefix}title이 비어 있습니다.")
    if len(title) > TITLE_LIMIT or any(ord(char) < 32 for char in title):
        raise ValueError(f"{prefix}title은 {TITLE_LIMIT}자까지입니다.")
    try:
        start = parse_day(item.get("start"), "start")
        end = check_span(start, parse_day(item["end"], "end") if item.get("end") else None)
    except ValueError as error:
        raise ValueError(f"{prefix}{error}") from None
    kind = parse_kind(item.get("kind")) if item.get("kind") else None
    if item.get("kind") and kind is None:
        raise ValueError(f"{prefix}kind '{item['kind']}'은(는) 알 수 없는 종류입니다. 사용할 수 있는 종류: {', '.join(KINDS)}")
    url = str(item.get("source_url") or source_url or "").strip()
    memo = str(item.get("memo") or "").strip()
    if len(url) > URL_LIMIT or len(memo) > MEMO_LIMIT:
        raise ValueError(f"{prefix}source_url은 {URL_LIMIT}자, memo는 {MEMO_LIMIT}자까지입니다.")
    origin = item.get("origin", default_origin)
    return {"title": title, "start": start, "end": end, "kind": kind, "source_url": url, "memo": memo,
            "origin": origin if origin in ORIGINS else default_origin}


def span_days(start: date, end: date | None) -> int:
    return 1 if end is None else (end - start).days + 1


def known_holiday_span(title: str, kind: str | None, start: date, end: date | None) -> str | None:
    """The public-holiday name when this closure is already on the app calendar (so it is not stored twice), else None."""
    if (kind or classify(title)) != HOLIDAY_KIND:
        return None
    names = []
    for offset in range(span_days(start, end)):
        day = start + timedelta(days=offset)
        name = KOREAN_HOLIDAYS.get(day.isoformat())
        if name:
            names.append(name)
        elif day.weekday() < 5:
            return None  # a school closure on an ordinary working day is the school's own and is kept
    return names[0] if names else None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _has_ids(db) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='academic_event_ids'").fetchone() is not None


def _columns(db) -> set:
    return {row[1] for row in db.execute("PRAGMA table_info(academic_events)")}


def sync_ids(db) -> None:
    """Every event row has its stable number (an older app that wrote only name and day leaves none)."""
    db.execute("INSERT OR IGNORE INTO academic_event_ids(name,day) SELECT name,day FROM academic_events")


def snapshot(db, event_id):
    """The whole stored state of one event (row and its reminder time), None when it does not exist."""
    if not _has_ids(db):
        return None
    row = db.execute("""SELECT e.* FROM academic_event_ids i JOIN academic_events e ON e.name=i.name AND e.day=i.day
        WHERE i.id=?""", (event_id,)).fetchone()
    if row is None:
        return None
    state = {field: row[field] for field in _FIELDS}
    state["reminder"] = _reminder(db, row["name"], row["day"])
    return state


def _reminder(db, name, day):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_reminders'").fetchone():
        return None
    row = db.execute("SELECT clock FROM reference_reminders WHERE kind='학사' AND title=? AND day=?", (name, day)).fetchone()
    return row[0] if row else None


def links(db, event_id) -> dict:
    """What depends on an event: {'tasks': [ids anchored to it], 'rules': [repeat rule ids based on it]}."""
    from .recurrence_schedule import RecurrenceRule, has_schema, schedules

    result = {"tasks": [], "rules": []}
    if not has_schema(db):
        return result
    result["tasks"] = [row[0] for row in db.execute(
        "SELECT task_id FROM task_academic_anchors WHERE event_id=? ORDER BY task_id", (event_id,))]
    for row in schedules(db):
        try:
            if RecurrenceRule.decode(row["schedule"]).academic_event == event_id:
                result["rules"].append(row["id"])
        except (ValueError, KeyError):
            continue
    return result


def _link_text(found: dict) -> str:
    parts = []
    if found["tasks"]:
        parts.append(f"기준으로 삼은 업무 {len(found['tasks'])}건")
    if found["rules"]:
        parts.append(f"학사 기준 반복 규칙 {len(found['rules'])}건")
    return " · ".join(parts)


def _drop(db, name, day) -> None:
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_reminders'").fetchone():
        db.execute("DELETE FROM reference_reminders WHERE kind='학사' AND title=? AND day=?", (name, day))
    db.execute("DELETE FROM academic_events WHERE name=? AND day=?", (name, day))


def _set_reminder(db, name, day, clock) -> None:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_reminders'").fetchone():
        return
    db.execute("DELETE FROM reference_reminders WHERE kind='학사' AND title=? AND day=?", (name, day))
    if clock:
        db.execute("INSERT INTO reference_reminders(kind,title,day,clock) VALUES('학사',?,?,?)", (name, day, clock))


def _insert(db, state, event_id=None) -> int:
    db.execute("""INSERT INTO academic_events(name,day,end_day,kind,source_url,memo,origin,edited,created_utc)
        VALUES (?,?,?,?,?,?,?,?,?)""", tuple(state[field] for field in _FIELDS))
    if event_id is None:
        db.execute("INSERT OR IGNORE INTO academic_event_ids(name,day) VALUES (?,?)", (state["name"], state["day"]))
        return db.execute("SELECT id FROM academic_event_ids WHERE name=? AND day=?", (state["name"], state["day"])).fetchone()[0]
    db.execute("INSERT OR IGNORE INTO academic_event_ids(id,name,day) VALUES (?,?,?)", (event_id, state["name"], state["day"]))
    return event_id


def restore(db, key, before, after) -> None:
    """Undo one logged change of event ``key`` (the caller checked that the event still is as ``after`` says)."""
    if before is None:
        if after is None:
            return
        found = links(db, key)
        if any(found.values()):
            raise ValueError(f"이 학사 일정에 {_link_text(found)}이 묶여 있어 등록을 되돌릴 수 없습니다. 묶음을 먼저 해제하세요.")
        _drop(db, after["name"], after["day"])
    elif after is None:
        occupied = db.execute("SELECT name,day FROM academic_event_ids WHERE id=?", (key,)).fetchone()
        if occupied is not None or db.execute("SELECT 1 FROM academic_events WHERE name=? AND day=?",
                                              (before["name"], before["day"])).fetchone():
            raise ValueError("이후 변경이 있어 되돌릴 수 없습니다. 더 최근 변경을 먼저 되돌리세요.")
        _insert(db, before, key)
        _set_reminder(db, before["name"], before["day"], before["reminder"])
    else:
        db.execute("""UPDATE academic_events SET name=?,day=?,end_day=?,kind=?,source_url=?,memo=?,origin=?,edited=?,created_utc=?
            WHERE name=? AND day=?""", (*(before[field] for field in _FIELDS), after["name"], after["day"]))
        _set_reminder(db, before["name"], before["day"], before["reminder"])
        if before["day"] != after["day"]:  # the move is undone: the old date is the real one again
            write_setting(db, f"{MOVED_PREFIX}{before['name']}{before['day']}", None)


class AcademicEvents:
    """Reads and writes of academic events on one open :class:`DesktopStore`."""

    def __init__(self, store):
        self.store = store

    # ---------------------------------------------------------------- reads
    def _prepare(self, db) -> None:
        """Columns, the number table and every row's number, in the caller's write transaction. The workspace opened as
        the product normally has them already; a file opened as it is (the C# sample's) gets them here, after a snapshot."""
        from ._desktop_schema import _ADDITIONS
        from . import recurrence_schedule as repeats

        missing = [column for column in _ADDITIONS["academic_events"] if column not in _columns(db)]
        if missing or not repeats.has_schema(db) or not _has_ids(db):
            self.store.migration_backup = self.store._snapshot_before_migration()
            for column in missing:
                db.execute(f'ALTER TABLE academic_events ADD COLUMN "{column}" {_ADDITIONS["academic_events"][column]}')
            repeats.prepare_schema(db)
        sync_ids(db)

    def _synced(self) -> bool:
        """Numbers for rows an older app wrote (a read finds them missing; one short write adds them).
        False when the file cannot be written (opened read-only): the caller reads the plain name and day then."""
        db = self.store._connection
        if not _has_ids(db) or "end_day" not in _columns(db) or db.execute("""SELECT 1 FROM academic_events e WHERE NOT EXISTS
                (SELECT 1 FROM academic_event_ids i WHERE i.name=e.name AND i.day=e.day) LIMIT 1""").fetchone():
            try:
                with self.store._write() as write:
                    self._prepare(write)
            except sqlite3.OperationalError:
                return False
        return True

    def _plain(self, first, last, kind, today) -> list[dict]:
        rows = [self._view({"id": None, "name": name, "day": day, "end_day": None, "kind": DEFAULT_KIND, "source_url": None,
                            "memo": "", "origin": "manual", "edited": 0}, today)
                for name, day in self.store._connection.execute("SELECT name,day FROM academic_events ORDER BY day,name")]
        return [row for row in rows if (not kind or row["kind"] == kind)
                and (last is None or row["start"] <= last.isoformat()) and (first is None or row["start"] >= first.isoformat())]

    @staticmethod
    def _view(row, today: date | None = None) -> dict:
        start = date.fromisoformat(row["day"])
        end = date.fromisoformat(row["end_day"]) if row["end_day"] else None
        if end is not None and not start <= end:  # a damaged end day: shown as a one-day event instead of failing
            end = None
        view = {"id": row["id"], "title": row["name"], "start": start.isoformat(), "end": end.isoformat() if end else None,
                "kind": display_kind(row["kind"]), "days": span_days(start, end), "source_url": row["source_url"] or "",
                "memo": row["memo"] or "", "origin": row["origin"], "edited": bool(row["edited"])}
        if today is not None:
            last = end or start
            view["ongoing"] = start <= today <= last
            view["days_left"] = (last - today).days if view["ongoing"] else None
            view["starts_in"] = (start - today).days if start > today else None
        return view

    def events(self, first: date | None = None, last: date | None = None, *, kind=None, query="", limit=None,
               today: date | None = None) -> list[dict]:
        """Events overlapping ``first``..``last`` (all when omitted) in date order, as dicts for views and tools."""
        if not self._synced():
            rows = self._plain(first, last, kind, today)
            return rows[:limit] if limit else rows
        sql = ["""SELECT i.id,e.* FROM academic_events e JOIN academic_event_ids i ON i.name=e.name AND i.day=e.day"""]
        where, values = [], []
        if last is not None:
            where.append("e.day<=?")
            values.append(last.isoformat())
        if first is not None:
            where.append("COALESCE(e.end_day,e.day)>=?")
            values.append(first.isoformat())
        if kind:
            where.append("e.kind=?")
            values.append(kind)
        if where:
            sql.append("WHERE " + " AND ".join(where))
        sql.append("ORDER BY e.day,COALESCE(e.end_day,e.day),e.name")
        rows = [self._view(row, today) for row in self.store._connection.execute(" ".join(sql), values)]
        needle = "".join(str(query).split()).casefold()
        if needle:
            rows = [row for row in rows if needle in "".join((row["title"] + row["memo"]).split()).casefold()]
        return rows[:limit] if limit else rows

    def get(self, event_id: int, today: date | None = None) -> dict | None:
        if not self._synced():
            return None
        row = self.store._connection.execute("""SELECT i.id,e.* FROM academic_events e
            JOIN academic_event_ids i ON i.name=e.name AND i.day=e.day WHERE i.id=?""", (event_id,)).fetchone()
        return self._view(row, today) if row else None

    def count(self) -> int:
        return self.store._connection.execute("SELECT COUNT(*) FROM academic_events").fetchone()[0]

    def links(self, event_id: int) -> dict:
        return links(self.store._connection, event_id)

    # ---------------------------------------------------------------- change log
    @staticmethod
    def _before(db, event_id):
        from .command_store import academic_change_before

        return academic_change_before(db, event_id)

    @staticmethod
    def _record(db, event_id, before, actor):
        from .command_store import record_academic_change

        return record_academic_change(db, event_id, before, actor) if actor else None

    # ---------------------------------------------------------------- add
    def plan(self, db, items: list[dict], *, skip_holidays=True, report_conflicts=True) -> list[dict]:
        """Decide what each cleaned item would do (no writes): the shared core of ``add_many`` and its dry run."""
        settings = settings_table(db)
        moved = {key[len(MOVED_PREFIX):] for (key,) in db.execute(f"SELECT key FROM {settings} WHERE key GLOB 'academic_moved:*'")}
        known: dict[tuple, dict] = {}
        for row in db.execute("SELECT * FROM academic_events"):
            known[row["name"], row["day"]] = dict(row)
        by_year: dict[tuple, set] = {}
        for name, day in known:
            by_year.setdefault((name, day[:4]), set()).add(day)
        incoming: dict[tuple, set] = {}
        for item in items:
            incoming.setdefault((item["title"], item["start"].isoformat()[:4]), set()).add(item["start"].isoformat())
        seen, decisions = set(), []
        for item in items:
            title, day = item["title"], item["start"].isoformat()
            end = item["end"].isoformat() if item["end"] else None
            decision = {"item": item, "title": title, "start": day, "end": end}
            kind = item["kind"] or classify(title)
            decision["kind"] = kind
            holiday = known_holiday_span(title, item["kind"], item["start"], item["end"]) if skip_holidays else None
            existing = known.get((title, day))
            if (title, day) in seen:
                decision.update(action="skip", code="duplicate_in_request", reason="같은 호출에 같은 제목·시작일이 이미 있습니다")
            elif holiday and existing is None:
                decision.update(action="skip", code="known_holiday", reason=f"달력의 법정 공휴일({holiday})에 이미 있습니다")
            elif f"{title}\x1f{day}" in moved and existing is None:
                decision.update(action="skip", code="user_moved", reason="사용자가 앱에서 다른 날짜로 옮긴 일정입니다")
            elif existing is not None:
                if existing["edited"]:
                    decision.update(action="kept_user_edit", id=None, reason="사용자가 고친 일정이라 덮어쓰지 않았습니다")
                else:
                    changes = {}
                    if end != existing["end_day"]:
                        changes["end_day"] = end
                    if item["kind"] and item["kind"] != display_kind(existing["kind"]):
                        changes["kind"] = item["kind"]
                    if item["source_url"] and item["source_url"] != (existing["source_url"] or ""):
                        changes["source_url"] = item["source_url"]
                    if item["memo"] and item["memo"] != existing["memo"]:
                        changes["memo"] = item["memo"]
                    decision.update(action="update" if changes else "unchanged", changes=changes)
            else:
                others = by_year.get((title, day[:4]), set())
                if report_conflicts and others and not others & incoming[title, day[:4]]:
                    decision.update(action="conflict", existing=sorted(others))
                else:
                    decision.update(action="add")
            if decision["action"] in ("add", "update", "unchanged", "kept_user_edit"):
                seen.add((title, day))
            decisions.append(decision)
        return decisions

    def add_many(self, items: list[dict], *, origin="agent", source_url=None, actor=None, dry_run=False,
                 skip_holidays=True, report_conflicts=True) -> dict:
        """Register events from cleaned-or-raw items. Returns the lists of what was added, updated, skipped, in conflict."""
        if not items:
            raise ValueError("등록할 학사 일정이 없습니다.")
        if len(items) > MAX_BATCH:
            raise ValueError(f"학사 일정은 한 번에 {MAX_BATCH}건까지 등록할 수 있습니다(지금 {len(items)}건). 나누어 호출하세요.")
        clean = [clean_item(item, label=f"events[{index}]" if len(items) > 1 else "", default_origin=origin,
                            source_url=source_url) for index, item in enumerate(items)]
        if dry_run:
            return self._report(self.plan(self.store._connection, clean, skip_holidays=skip_holidays,
                                          report_conflicts=report_conflicts), dry_run=True)
        with self.store._write() as db:
            self._prepare(db)
            decisions = self.plan(db, clean, skip_holidays=skip_holidays, report_conflicts=report_conflicts)
            for decision in decisions:
                item = decision["item"]
                if decision["action"] == "add":
                    state = {"name": decision["title"], "day": decision["start"], "end_day": decision["end"],
                             "kind": decision["kind"], "source_url": item["source_url"] or None, "memo": item["memo"],
                             "origin": item["origin"], "edited": 0, "created_utc": _now()}
                    decision["id"] = _insert(db, state)
                    self._record(db, decision["id"], None, actor)
                elif decision["action"] == "update":
                    event_id = db.execute("SELECT id FROM academic_event_ids WHERE name=? AND day=?",
                                          (decision["title"], decision["start"])).fetchone()[0]
                    before = self._before(db, event_id)
                    assignments = ",".join(f"{field}=?" for field in decision["changes"])
                    db.execute(f"UPDATE academic_events SET {assignments} WHERE name=? AND day=?",
                               (*decision["changes"].values(), decision["title"], decision["start"]))
                    decision["id"] = event_id
                    self._record(db, event_id, before, actor)
                elif decision["action"] in ("unchanged", "kept_user_edit"):
                    decision["id"] = db.execute("SELECT id FROM academic_event_ids WHERE name=? AND day=?",
                                                (decision["title"], decision["start"])).fetchone()[0]
        return self._report(decisions, dry_run=False)

    @staticmethod
    def _report(decisions, *, dry_run) -> dict:
        def row(decision):
            return {key: value for key, value in {"id": decision.get("id"), "title": decision["title"], "start": decision["start"],
                                                  "end": decision["end"], "kind": decision["kind"]}.items() if value is not None}

        report = {"dry_run": dry_run, "added": [], "updated": [], "unchanged": [], "kept_user_edit": [], "skipped": [], "conflicts": []}
        for decision in decisions:
            action = decision["action"]
            if action == "add":
                report["added"].append(row(decision))
            elif action == "update":
                report["updated"].append({**row(decision), "changed": sorted(decision["changes"])})
            elif action in ("unchanged", "kept_user_edit"):
                report[action].append(row(decision))
            elif action == "skip":
                report["skipped"].append({**row(decision), "code": decision["code"], "reason": decision["reason"]})
            else:
                report["conflicts"].append({"title": decision["title"], "start": decision["start"], "existing_starts": decision["existing"]})
        return report

    # ---------------------------------------------------------------- update
    def update(self, event_id: int, *, title=None, start=None, end=None, kind=None, source_url=None, memo=None,
               actor=None, mark_edited=True) -> dict:
        """Change one event. ``end=''`` removes the period; fields left as None stay. A new start day goes through the
        same move as the app's 학사 기준 일정 변경 (preparation days frozen, 영향 검토 queued). Returns the event and what moved."""
        from .planning import PlanningStore

        with self.store._write() as db:
            self._prepare(db)
            current = db.execute("""SELECT e.* FROM academic_event_ids i JOIN academic_events e ON e.name=i.name AND e.day=i.day
                WHERE i.id=?""", (event_id,)).fetchone()
            if current is None:
                raise ValueError(f"학사 일정 #{event_id}를 찾을 수 없습니다. list_academic_events로 번호를 확인하세요.")
            before = self._before(db, event_id)
            name = " ".join(str(title).split()) if title is not None else current["name"]
            if not name or len(name) > TITLE_LIMIT:
                raise ValueError(f"title은 1~{TITLE_LIMIT}자여야 합니다.")
            old_day = date.fromisoformat(current["day"])
            new_day = parse_day(start, "start") if start else old_day
            if end is None:
                new_end = date.fromisoformat(current["end_day"]) if current["end_day"] else None
            else:
                new_end = parse_day(end, "end") if end else None
            if new_end is not None and new_end < new_day and start and end is None:
                raise ValueError(f"새 시작일({new_day})이 기존 종료일({new_end})보다 늦습니다. end도 함께 넘기세요.")
            new_end = check_span(new_day, new_end)
            new_kind = parse_kind(kind) if kind else display_kind(current["kind"])
            if kind and new_kind is None:
                raise ValueError(f"kind '{kind}'은(는) 알 수 없는 종류입니다. 사용할 수 있는 종류: {', '.join(KINDS)}")
            url = current["source_url"] if source_url is None else str(source_url).strip()
            note = current["memo"] if memo is None else str(memo).strip()
            if len(url or "") > URL_LIMIT or len(note) > MEMO_LIMIT:
                raise ValueError(f"source_url은 {URL_LIMIT}자, memo는 {MEMO_LIMIT}자까지입니다.")
            if name != current["name"]:
                if db.execute("SELECT 1 FROM task_plan WHERE anchor_event=?", (current["name"],)).fetchone():
                    raise ValueError("업무가 이 일정의 이름으로 착수 기준을 잡고 있어 이름을 바꿀 수 없습니다. 날짜만 바꾸세요.")
                if db.execute("SELECT 1 FROM academic_events WHERE name=? AND day=?", (name, new_day.isoformat())).fetchone():
                    raise ValueError(f"‘{name}’ 일정이 {new_day}에 이미 있습니다.")
            moved = new_day != old_day
            if moved:
                PlanningStore(self.store)._move_academic_event(db, event_id, old_day, new_day)
            if name != current["name"]:
                _set_reminder_title = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_reminders'").fetchone()
                db.execute("UPDATE academic_events SET name=? WHERE name=? AND day=?", (name, current["name"], new_day.isoformat()))
                if _set_reminder_title:
                    db.execute("UPDATE OR REPLACE reference_reminders SET title=? WHERE kind='학사' AND title=? AND day=?",
                               (name, current["name"], new_day.isoformat()))
            db.execute("""UPDATE academic_events SET end_day=?,kind=?,source_url=?,memo=?,edited=MAX(edited,?)
                WHERE name=? AND day=?""", (new_end.isoformat() if new_end else None, new_kind, url or None, note,
                                           1 if mark_edited else 0, name, new_day.isoformat()))
            end_moved = bool(current["end_day"] and new_end and current["end_day"] != new_end.isoformat())
            if end_moved and new_kind != HOLIDAY_KIND:
                from .academic_impact import queue_end  # what follows the event's last day (착수 기준 '종료일', 반복 규칙) is reviewed

                queue_end(db, event_id, name, date.fromisoformat(current["end_day"]), new_end)
            after = self._before(db, event_id)
            changed = before != after
            if changed:
                self._record(db, event_id, before, actor)
            pending = db.execute("""SELECT COUNT(*) FROM academic_impact_reviews WHERE event_id=? AND state='pending'""",
                                 (event_id,)).fetchone()[0] if (moved or end_moved) and db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='academic_impact_reviews'").fetchone() else 0
        return {"changed": changed, "moved": moved, "event": self.get(event_id), "impact_reviews": pending}

    # ---------------------------------------------------------------- delete
    def delete(self, event_ids: list[int], *, actor=None) -> dict:
        """Delete events; one that tasks or repeat rules are tied to is kept and reported."""
        if len(event_ids) > MAX_BATCH:
            raise ValueError(f"한 번에 {MAX_BATCH}건까지 삭제할 수 있습니다.")
        report = {"deleted": [], "blocked": [], "missing": []}
        with self.store._write() as db:
            self._prepare(db)
            for event_id in dict.fromkeys(event_ids):
                before = self._before(db, event_id)
                if before is None:
                    report["missing"].append(event_id)
                    continue
                found = links(db, event_id)
                label = {"id": event_id, "title": before["name"], "start": before["day"]}
                if any(found.values()):
                    report["blocked"].append({**label, "reason": f"{_link_text(found)}이 묶여 있어 삭제하지 않았습니다"})
                    continue
                _drop(db, before["name"], before["day"])
                self._record(db, event_id, before, actor)
                report["deleted"].append(label)
        return report

    # ---------------------------------------------------------------- the screen's undo and kind helpers
    def mark(self) -> int:
        """The newest change-transaction number; ``changes_since`` / ``undo_since`` then mean 'everything done after this'."""
        db = self.store._connection
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='change_transactions'").fetchone():
            return 0
        return db.execute("SELECT COALESCE(MAX(id),0) FROM change_transactions").fetchone()[0]

    def changes_since(self, mark: int, actor: str | None = "app") -> int:
        """How many events the 학사 일정 changes after ``mark`` touched (what 되돌리기 would undo)."""
        return len({row["entity_id"] for row in _transactions_after(self.store._connection, mark, actor)})

    def undo_since(self, mark: int, actor: str | None = "app") -> int:
        """Undo every 학사 일정 change made after ``mark`` (one screen action may log several), newest first. Raises
        ValueError (and changes nothing) when something was changed again meanwhile. Returns the number of events restored."""
        from .command_store import _reverse_rows

        with self.store._write() as db:
            rows = _transactions_after(db, mark, actor)
            if not rows:
                return 0
            _reverse_rows(db, rows, None)
            return len({row["entity_id"] for row in rows})

    def undo_transaction(self, transaction: int) -> int:
        """Undo one logged change (from the 최근 변경 list)."""
        from .command_store import CommandService

        return CommandService(self.store).restore_transaction(transaction)

    def reclassify(self, event_ids, *, actor="app", only_other=False) -> dict:
        """Set each event's kind from the keyword dictionary. Events whose kind already matches (and, with ``only_other``,
        those that already have a kind other than 기타) are left alone. Returns ``{changed: [..], unchanged: n}``."""
        changed, same = [], 0
        for event_id in dict.fromkeys(event_ids):
            event = self.get(event_id)
            if event is None:
                continue
            wanted = classify(event["title"])
            if wanted == event["kind"] or (only_other and event["kind"] != DEFAULT_KIND):
                same += 1
                continue
            self.update(event_id, kind=wanted, actor=actor, mark_edited=False)
            changed.append({"id": event_id, "title": event["title"], "from": event["kind"], "to": wanted})
        return {"changed": changed, "unchanged": same}

    def recent_changes(self, limit=RECENT_LIMIT) -> list[dict]:
        """The latest logged changes of academic events (who, when, what), newest first, for the 학사 일정 screen."""
        db = self.store._connection
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='change_log'").fetchone():
            return []
        rows = db.execute("""SELECT t.id,t.actor,t.occurred_utc,l.entity_id,l.before_json,l.after_json,
                (t.undo_of IS NOT NULL OR EXISTS(SELECT 1 FROM change_transactions u WHERE u.undo_of=t.id)) AS closed
            FROM change_transactions t JOIN change_log l ON l.transaction_id=t.id WHERE l.entity_kind='academic_event'
            ORDER BY t.id DESC,l.ordinal LIMIT ?""", (limit,))
        result = []
        for row in rows:
            before, after = json.loads(row["before_json"]), json.loads(row["after_json"])
            state = after or before
            result.append({"transaction": row["id"], "actor": row["actor"], "at_utc": row["occurred_utc"],
                           "event_id": row["entity_id"], "title": state["name"], "closed": bool(row["closed"]),
                           "change": describe_change(before, after)})
        return result


def describe_change(before, after) -> str:
    """One Korean phrase for a logged change of an event."""
    if before is None:
        return "학사 일정 등록"
    if after is None:
        return "학사 일정 삭제"
    parts = []
    if (before["name"], before["day"]) != (after["name"], after["day"]):
        parts.append(f"{before['name']} {before['day']} → {after['name']} {after['day']}")
    if before["end_day"] != after["end_day"]:
        parts.append(f"종료일 {before['end_day'] or '없음'} → {after['end_day'] or '없음'}")
    if before["kind"] != after["kind"]:
        parts.append(f"종류 {before['kind']} → {after['kind']}")
    if before["memo"] != after["memo"] or before["source_url"] != after["source_url"]:
        parts.append("메모·출처 변경")
    return " · ".join(parts) or "학사 일정 변경"


def period_text(start: str, end: str | None) -> str:
    """'12/21~2/28' (or '12/21' for one day), the short form used in lines and tooltips."""
    first = date.fromisoformat(start)
    if not end or end == start:
        return f"{first.month}/{first.day}"
    last = date.fromisoformat(end)
    return f"{first.month}/{first.day}~{last.month}/{last.day}"


# What a school's calendar page is made of; the MCP server uses it to notice a bulk task registration of such a page.
GUARD_WORDS = ("방학", "개강", "종강", "수강신청", "수강정정", "휴업", "공휴일", "고사", "졸업식", "입학식", "개교기념", "계절학기",
               "성적입력", "성적공시", "성적이의", "휴학", "복학", "등록금", "신정", "설날", "추석", "탄신", "개천절", "한글날",
               "삼일절", "광복절", "현충일", "어린이날", "부처님오신날", "연휴")
DEFAULT_PREPARATION_OFFSET = -3  # the approved default: three calendar days before the start day


def looks_academic(title: str, known_names=()) -> bool:
    text = "".join(str(title).split())
    return any(word in text for word in GUARD_WORDS) or any(name and "".join(name.split()) in text for name in known_names)


def preparation_day(calendar, base: date, offset: int, units: str = "calendar") -> date:
    """The day ``offset`` days (negative: before) from ``base`` for preparation work. A day that is not a working day moves
    to the working day before it (after it when the offset is positive), like the app's other preparation days."""
    step = 1 if offset > 0 else -1
    if units == "workday":
        day = base
        for _ in range(abs(offset)):
            day += timedelta(days=step)
            while not calendar.working(day):
                day += timedelta(days=step)
        return day
    day = base + timedelta(days=offset)
    while not calendar.working(day):
        day += timedelta(days=step if offset else -1)
    return day


def lead_workdays(calendar, base: date, due: date) -> int:
    """How many working days before ``base`` the work starts when it is due on ``due`` (0 when due is not before base)."""
    lead = 0
    while lead < 366 and calendar.subtract_workdays(base, lead) > due:
        lead += 1
    return lead


# ---------------------------------------------------------------------------------------------------- P5: screen helpers
APP_ACTOR = "app"  # the change-log actor of an edit made in the 학사 일정 screen
IMPORT_HEADERS = {("일정명", "날짜"), ("일정명", "시작일", "종료일", "종류", "출처"), ("일정명", "시작일", "종료일", "종류", "출처", "메모")}
EXPORT_HEADER = ("일정명", "시작일", "종료일", "종류", "출처", "메모")
IMPORT_LIMIT = 500


def parse_import(text: str, delimiter: str = "\t") -> list[dict]:
    """Rows of a 2-column (일정명, 날짜) or 5/6-column (일정명, 시작일, 종료일, 종류, 출처[, 메모]) file as event items.

    A blank 종류 (or ``자동``) is left to the keyword dictionary. ValueError names the line of the first bad row."""
    import csv
    import io

    if len(text.encode("utf-8")) > 4 * 1024 * 1024 or "\0" in text:
        raise ValueError("표준 CSV·TSV 파일은 최대 4MB입니다.")
    if delimiter not in ("\t", ","):
        raise ValueError("CSV 또는 TSV로 가져오세요.")
    items = []
    with io.StringIO(text.removeprefix("﻿"), newline="") as source:
        try:
            for line, fields in enumerate(csv.reader(source, delimiter=delimiter, strict=True), 1):
                fields = [field.strip() for field in fields]
                if not any(fields):
                    continue
                if not items and tuple(fields) in IMPORT_HEADERS:
                    continue
                if len(fields) not in (2, 5, 6):
                    raise ValueError(f"{line}번째 줄: 열은 2개(일정명, 날짜) 또는 5개(일정명, 시작일, 종료일, 종류, 출처)여야 합니다. 지금 {len(fields)}개입니다.")
                item = {"title": fields[0], "start": fields[1], "origin": "file"}
                if len(fields) > 2:
                    item.update(end=fields[2] or None, kind=None if fields[3] in ("", "자동") else fields[3],
                                source_url=fields[4], memo=fields[5] if len(fields) == 6 else "")
                try:
                    clean_item(item, default_origin="file")
                except ValueError as error:
                    raise ValueError(f"{line}번째 줄: {error}") from None
                items.append(item)
        except csv.Error as exc:
            raise ValueError("표준 파일의 구분 문자, 따옴표와 줄바꿈을 확인하세요.") from exc
    if len(items) > IMPORT_LIMIT:
        raise ValueError(f"한 번에 {IMPORT_LIMIT}건까지 가져올 수 있습니다(지금 {len(items)}건). 파일을 나누세요.")
    return items


def export_text(events: list[dict], delimiter: str = "\t") -> str:
    """The 6-column file the screen's 내보내기 writes (the 5-column import format plus 메모), header first."""
    import csv
    import io

    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")
    writer.writerow(EXPORT_HEADER)
    for event in events:
        writer.writerow((event["title"], event["start"], event["end"] or "", event["kind"], event["source_url"], event["memo"]))
    return out.getvalue()


def _transactions_after(db, mark: int, actor: str | None):
    from .command_store import _exists

    if not _exists(db, "change_log"):
        return []
    return list(db.execute("""SELECT l.*,t.id AS txn FROM change_log l JOIN change_transactions t ON t.id=l.transaction_id
        WHERE t.id>? AND l.entity_kind='academic_event' AND t.undo_of IS NULL AND t.batch_id IS NULL AND (? IS NULL OR t.actor=?)
        AND NOT EXISTS(SELECT 1 FROM change_transactions u WHERE u.undo_of=t.id) ORDER BY t.id DESC,l.ordinal DESC""",
                          (mark, actor, actor)))


# ---------------------------------------------------------------------------------------------------- P6: tasks from events
EDGE_PREFIX = "academic_edge:"  # setting academic_edge:<task id> = "end": the task's date follows the event's last day
EXCEPTION_PREFIX = "academic_workday:"  # setting academic_workday:<event id> = JSON list of the days made 휴무 for that event
EXCEPTION_LIMIT = 31


def event_base(event: dict, edge: str) -> date:
    """The day a preparation offset counts from: the event's last day for ``edge='end'`` (its only day when it has none)."""
    return date.fromisoformat(event["end"] if edge == "end" and event.get("end") else event["start"])


def anchor_edge(db, task_id: int) -> str:
    """``start`` or ``end``: which day of the event a task tied to it follows."""
    row = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?", (f"{EDGE_PREFIX}{task_id}",)).fetchone()
    return "end" if row and row[0] == "end" else "start"


def preparation_plan(store, event: dict, *, days: int = 3, direction: str = "before", units: str = "calendar",
                     edge: str = "start") -> dict:
    """What the 업무 만들기 dialog previews: the base day, the plain date the offset gives and the working day it lands on.

    ``days`` is how many days (calendar or work days) from the base, ``direction`` is ``before`` or ``after``."""
    from .desktop_timing import read_workday_calendar

    if units not in ("calendar", "workday") or edge not in ("start", "end") or direction not in ("before", "after"):
        raise ValueError("기준과 단위를 확인하세요.")
    if type(days) is not int or not 0 <= days <= 366:
        raise ValueError("며칠 전·후는 0~366일 사이여야 합니다.")
    calendar = read_workday_calendar(store)
    base = event_base(event, edge)
    offset = -days if direction == "before" else days
    plain = base + timedelta(days=offset) if units == "calendar" else None
    day = preparation_day(calendar, base, offset, units)
    return {"base": base, "plain": plain, "due": day, "adjusted": plain is not None and plain != day, "offset": offset,
            "lead": lead_workdays(calendar, base, day) if day <= base else 0}


def create_preparation_task(store, event_id: int, *, title: str | None = None, days: int = 3, direction: str = "before",
                            units: str = "calendar", edge: str = "start", category: str | None = None, importance: int = 0,
                            memo: str | None = None, actor: str = "manual") -> int:
    """Register a task for an event the way the app's own form does and tie it to the event (착수 기준). Returns the task id."""
    service = AcademicEvents(store)
    event = service.get(event_id)
    if event is None:
        raise ValueError("학사 일정을 찾을 수 없습니다. 목록을 새로 고치세요.")
    plan = preparation_plan(store, event, days=days, direction=direction, units=units, edge=edge)
    name = " ".join(str(title if title is not None else f"{event['title']} 준비").split())
    if not name:
        raise ValueError("업무 이름을 입력하세요.")
    when = f"{event['title']}({period_text(event['start'], event['end'])})"
    notes = [f"학사 일정 {when} 준비"]
    if event.get("source_url"):
        notes.append(event["source_url"])
    if memo:
        notes.append(memo.strip())
    task_id = store.add_manual(name, plan["due"].isoformat(), category=category or None, importance=importance,
                               memo="\n".join(notes), actor=actor, academic=(event_id, plan["lead"], edge))
    return task_id


def exception_days(event: dict, calendar) -> list[date]:
    """The days an event would make 휴무: its ordinary working days (weekends and legal holidays are off already)."""
    start = date.fromisoformat(event["start"])
    return [start + timedelta(days=offset) for offset in range(event["days"]) if calendar.working(start + timedelta(days=offset))]


def exception_problem(event: dict) -> str:
    """Why this event cannot be made a 근무일 예외 (empty when it can)."""
    if event["kind"] != HOLIDAY_KIND:
        return "근무일 예외는 ‘공휴일·휴업’ 일정에만 적용할 수 있습니다. 방학과 학기는 근무일 계산에 영향을 주지 않습니다."
    if event["days"] > EXCEPTION_LIMIT:
        return f"근무일 예외는 최대 {EXCEPTION_LIMIT}일까지 적용할 수 있습니다(이 일정은 {event['days']}일)."
    return ""


def apply_workday_exception(store, event_id: int) -> dict:
    """User-triggered only: make the working days of a 공휴일·휴업 event 휴무 (``workday_override`` = holiday), at most 31 days.

    Remembers which days it set so :func:`clear_workday_exception` removes exactly those. Returns ``{days: [...]}``."""
    from .desktop_timing import read_workday_calendar

    event = AcademicEvents(store).get(event_id)
    if event is None:
        raise ValueError("학사 일정을 찾을 수 없습니다.")
    if problem := exception_problem(event):
        raise ValueError(problem)
    days = exception_days(event, read_workday_calendar(store))
    with store._write() as db:
        table = settings_table(db)
        done = []
        for day in days:
            key = f"workday_override:{day.isoformat()}"
            if db.execute(f"SELECT 1 FROM {table} WHERE key=?", (key,)).fetchone():
                continue  # the user already set this day by hand: not ours to change or remove
            write_setting(db, key, "holiday")
            done.append(day.isoformat())
        write_setting(db, f"{EXCEPTION_PREFIX}{event_id}", json.dumps(done) if done else None)
    return {"days": done, "skipped": len(days) - len(done)}


def workday_exception(store, event_id: int) -> list[str]:
    """The days a past 근무일 예외 적용 of this event still holds (empty when none)."""
    raw = store.get_setting(f"{EXCEPTION_PREFIX}{event_id}")
    try:
        days = json.loads(raw) if raw else []
    except ValueError:
        return []
    return [day for day in days if store.get_setting(f"workday_override:{day}") == "holiday"] if isinstance(days, list) else []


def clear_workday_exception(store, event_id: int) -> int:
    """Remove exactly the 휴무 days :func:`apply_workday_exception` set for this event. Returns how many were removed."""
    days = workday_exception(store, event_id)
    with store._write() as db:
        for day in days:
            write_setting(db, f"workday_override:{day}", None)
        write_setting(db, f"{EXCEPTION_PREFIX}{event_id}", None)
    return len(days)
