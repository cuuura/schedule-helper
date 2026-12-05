"""Connect approved official material to an existing annual forecast in one transaction."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
import re
import unicodedata


UNSPECIFIED = Ellipsis
_ELIGIBLE = {"확인 대기", "아직 모름", "다시 올 수 있음", "올해도 진행"}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS annual_source_conversions(
    task_id INTEGER PRIMARY KEY REFERENCES tasks(id),
    source_id INTEGER NOT NULL REFERENCES ai_registration_requests(id),
    forecast_title TEXT NOT NULL, forecast_category TEXT NOT NULL, forecast_year INTEGER NOT NULL,
    preparation_date TEXT NOT NULL
)
"""


def enabled(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='annual_source_conversions'").fetchone() is not None


def _plain(value):
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())


def _material(store, source, title):
    from .operations import (
        _DOCUMENT_FIELDS, _HEADER_FIELD, _HEADER_ROLES, _document_headers, _identity_value, _issued_heading,
    )

    db = store._connection
    confirmed = db.execute("SELECT issued FROM source_document_keys WHERE request_id=?", (source,)).fetchone()
    if confirmed:
        return confirmed[0], True
    suggestion = db.execute("SELECT issued FROM ai_document_suggestions WHERE request_id=?", (source,)).fetchone()
    materials = _document_headers(db, (source,))[source]
    identities = set()
    grounded = False
    for original in materials:
        heading = unicodedata.normalize("NFKC", original)
        fields = {role: set() for role in _DOCUMENT_FIELDS}
        for label, value in _HEADER_FIELD.findall(heading):
            role = _HEADER_ROLES[_identity_value(label)]
            normalized = _issued_heading(value) if role == "issued" else _identity_value(value)
            fields[role].add(normalized)
        if not all(len(entries) == 1 and None not in entries for entries in fields.values()):
            continue
        identities.add(tuple(next(iter(fields[role])) for role in _DOCUMENT_FIELDS))
        grounded |= _plain(title) in _plain(heading)
    if len(identities) == 1:
        return next(iter(identities))[-1], grounded
    return (suggestion[0] if suggestion else None), False


def _similar(left, right):
    a, b = _plain(left), _plain(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(min(a, b, key=len)) >= 5 and (a in b or b in a):
        return True
    words = lambda text: set(re.findall(r"[가-힣a-z0-9]{2,}", text.casefold()))
    first, second = words(left), words(right)
    return len(first & second) >= 2 and (len(first & second) >= min(len(first), len(second)) - 1)


def options(store, source, title, due, category=None, position=None, clock=None):
    from .planning import PlanningStore

    issued, grounded = _material(store, source, title)
    if not issued:
        return []
    years = {date.fromisoformat(issued).year}
    if due:
        years.add(date.fromisoformat(due).year)
    db = store._connection
    live = {}
    candidates = [item for year in sorted(years) for item in PlanningStore(store).annual_candidates(year)
                  if item["state"] in _ELIGIBLE and _similar(item["title"], title)]
    occupied = set()
    if enabled(db):
        occupied = {row[0] for row in db.execute("SELECT task_id FROM annual_source_conversions")}
    for candidate in candidates:
        identifier = candidate["task_id"]
        if identifier is None or identifier in live:
            continue
        row = db.execute("""
            SELECT d.due_date,p.due_time FROM tasks t
            LEFT JOIN task_deadlines d ON d.task_id=t.id LEFT JOIN task_plan p ON p.task_id=t.id
            WHERE t.id=? AND t.completed_at IS NULL AND NOT EXISTS(SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
            """, (identifier,)).fetchone()
        if row is not None:
            live[identifier] = (row[0], row[1])
    duplicate_positions = db.execute("""SELECT COUNT(*) FROM ai_registration_items
        WHERE request_id=? AND title=? AND approved=0""", (source, title)).fetchone()[0] > 1
    result = []
    for item in candidates:
        identifier = item["task_id"]
        if identifier is not None and (identifier not in live or identifier in occupied):
            continue
        old_due, old_time = live.get(identifier, (None, None))
        category_matches = category is None or category == item["category"]
        clear = (grounded and _plain(item["title"]) == _plain(title) and category_matches
                 and (old_due is None or due is None or old_due == due)
                 and (old_time is None or clock is None or old_time == clock) and not duplicate_positions)
        token = sha256(json.dumps(
            [source, position, title, item, old_due, old_time, due, category, clock], ensure_ascii=False, sort_keys=True
        ).encode()).hexdigest()
        result.append(dict(**item, token=token, existing_due=old_due, existing_time=old_time, clear=clear))
    return result


def choose(store, source, title, due, category, position, selection, clock=None):
    choices = options(store, source, title, due, category, position, clock)
    if selection is None:
        return None
    if selection is not UNSPECIFIED:
        exact = next((item for item in choices if item["token"] == selection), None)
        if exact is None:
            raise ValueError("예상 업무 후보가 변경되었습니다. 다시 선택하세요.")
        return exact
    certain = [item for item in choices if item["clear"]]
    if len(certain) == 1:
        return certain[0]
    if choices:
        raise ValueError("연간 예상 업무 연결 후보를 확인하세요.")
    return None


def register(store, db, candidate, source, title, due, *, due_time=None, condition=None, category=None, position=None):
    from .annual_preparation import has_annual_preparations, save_annual_preparation
    from .desktop_store import _utc_now
    from .desktop_timing import ANNUAL_SNOOZE_PREFIX
    from .workspace_metadata import attach_work_group, store_habit_defaults
    from .workspace_settings import settings_table

    key = candidate["title"], candidate["category"], candidate["year"]
    identifier = candidate["task_id"]
    if identifier is None:
        identifier = store._add_source_task(db, source, title, due, due_time=due_time, condition=condition,
                                            category=category or candidate["category"] or None, position=position)
    else:
        attach_work_group(db, source, identifier, position=position)
        db.execute("INSERT OR IGNORE INTO ai_task_sources(task_id,request_id) VALUES(?,?)", (identifier, source))
        if due is not None:
            db.execute("""INSERT INTO task_deadlines(task_id,due_date) VALUES(?,?)
                ON CONFLICT(task_id) DO UPDATE SET due_date=excluded.due_date""", (identifier, due))
            db.execute("""UPDATE task_plan SET due_time=CASE WHEN ? IS NOT NULL THEN ?
                WHEN ? IS NOT ? THEN NULL ELSE due_time END WHERE task_id=?""",
                (due_time, due_time, due, candidate["existing_due"], identifier))
            store_habit_defaults(db, identifier, source, position)
        if condition is not None:
            db.execute("UPDATE task_plan SET condition=CASE WHEN condition='' THEN ? ELSE condition END WHERE task_id=?",
                       (condition, identifier))
    db.execute("""
        INSERT INTO annual_decisions(title,category,year,state,task_id) VALUES (?,?,?,'올해도 진행',?)
        ON CONFLICT(title,category,year) DO UPDATE SET state=excluded.state, task_id=excluded.task_id
        """, (*key, identifier))
    if not has_annual_preparations(db) or not db.execute(
        "SELECT 1 FROM annual_preparations WHERE task_id=?", (identifier,)
    ).fetchone():
        save_annual_preparation(db, identifier, date.fromisoformat(candidate["preparation"]))
    db.execute(_SCHEMA)
    db.execute("INSERT INTO annual_source_conversions VALUES(?,?,?,?,?,?)",
               (identifier, source, *key, candidate["preparation"]))
    table = settings_table(db)
    key = ANNUAL_SNOOZE_PREFIX + str(identifier)
    marker = db.execute(f"SELECT value FROM {table} WHERE key=?", (key,)).fetchone()
    if marker:
        db.execute("DELETE FROM notification_snoozes WHERE task_id=? AND due_utc=?", (identifier, marker[0]))
        db.execute(f"DELETE FROM {table} WHERE key=?", (key,))
    event = "예상 업무를 실제 공문에 연결"
    previous = candidate["existing_due"], candidate["existing_time"]
    current = db.execute("""
        SELECT d.due_date,p.due_time FROM task_plan p
        LEFT JOIN task_deadlines d ON d.task_id=p.task_id WHERE p.task_id=?
        """, (identifier,)).fetchone()
    if candidate["task_id"] is not None and current and tuple(current) != previous:
        before = " ".join(filter(None, previous)) or "없음"
        after = " ".join(filter(None, current)) or "없음"
        event += f" · 실제 마감 {before} → {after}"
    db.execute("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
               (event, _utc_now(), identifier))
    return identifier
