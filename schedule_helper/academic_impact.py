"""Local review suggestions for independently scheduled academic work."""

from datetime import date
import unicodedata


_SCHEMA = """
CREATE TABLE IF NOT EXISTS academic_impact_reviews(
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES academic_event_ids(id) ON DELETE CASCADE,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    task_instance TEXT NOT NULL,
    old_day TEXT NOT NULL,
    new_day TEXT NOT NULL,
    prior_due TEXT,
    prior_time TEXT,
    evidence TEXT NOT NULL CHECK(evidence IN ('title','condition')),
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','reviewed','superseded'))
)
"""
_LABELS = {"title": "업무명에 학사 일정 이름이 있습니다.", "condition": "마감 조건에 학사 일정 이름이 있습니다."}
_OPEN = """
    FROM academic_impact_reviews i
    JOIN academic_event_ids e ON e.id=i.event_id AND e.day=i.new_day
    JOIN tasks t ON t.id=i.task_id
    JOIN task_instances ti ON ti.task_id=t.id AND ti.instance=i.task_instance
    LEFT JOIN task_deadlines d ON d.task_id=t.id
    LEFT JOIN task_plan p ON p.task_id=t.id
    WHERE i.state='pending' AND t.completed_at IS NULL
      AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
      AND NOT EXISTS (
          SELECT 1 FROM task_academic_anchors ta WHERE ta.task_id=t.id AND ta.event_id=i.event_id
      )
"""
_COLUMNS = """
    SELECT i.id,i.task_id,e.name AS event,t.title,i.old_day,i.new_day,
           i.prior_due,i.prior_time,d.due_date AS due,p.due_time,i.evidence
"""


def _exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='academic_impact_reviews'").fetchone() is not None


def _plain(text):
    return "".join(char for char in unicodedata.normalize("NFKC", text).casefold() if char.isalnum())


def _contains(name, evidence):
    normalized = _plain(evidence or "")
    return name == normalized or len(name) >= 2 and name in normalized


def queue(db, event_id: int, event_name: str, old_day: date, new_day: date) -> int:
    needle = _plain(event_name)
    if not needle:
        return 0
    result = []
    years = {str(old_day.year).zfill(4), str(new_day.year).zfill(4)}
    # Every event of this name as it was before the move: a task is attributed to the nearest one.
    same_name = [date.fromisoformat(row[0]) for row in db.execute(
        "SELECT day FROM academic_events WHERE name=? AND day<>?", (event_name, new_day.isoformat()))] + [old_day]
    unique_name = len(same_name) == 1
    for row in db.execute("""
        SELECT t.id,ti.instance,t.title,p.condition,d.due_date,p.due_time,p.anchor_event,
               EXISTS(
                   SELECT 1 FROM recurrence_occurrences o JOIN recurrence_schedules s ON s.rule_id=o.rule_id
                   WHERE o.task_id=t.id AND json_extract(s.schedule,'$.academic_event')=?
               ) AS repeated
        FROM tasks t JOIN task_instances ti ON ti.task_id=t.id
        LEFT JOIN task_plan p ON p.task_id=t.id
        LEFT JOIN task_deadlines d ON d.task_id=t.id
        WHERE t.completed_at IS NULL
          AND NOT EXISTS(SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
          AND NOT EXISTS(SELECT 1 FROM task_academic_anchors ta WHERE ta.task_id=t.id AND ta.event_id=?)
        """, (event_id, event_id)):
        task_id, instance, title, condition, due, due_time, legacy, repeated = row
        if repeated:
            # A repeat rule tied to this event created the task: it does not follow the event by itself.
            result.append((event_id, task_id, instance, old_day.isoformat(), new_day.isoformat(), due, due_time, "title"))
            continue
        if due and due[:4] not in years:
            continue
        if legacy == event_name and unique_name:
            continue
        evidence = "title" if _contains(needle, title) else "condition" if _contains(needle, condition) else None
        if not evidence:
            continue
        if not unique_name:
            try:
                when = date.fromisoformat(due) if due else None
            except ValueError:
                when = None
            if when is None or abs(old_day - when) > min(abs(day - when) for day in same_name):
                continue
        result.append((event_id, task_id, instance, old_day.isoformat(), new_day.isoformat(), due, due_time, evidence))
    if not result and not _exists(db):
        return 0
    db.execute(_SCHEMA)
    db.execute("UPDATE academic_impact_reviews SET state='superseded' WHERE event_id=? AND state='pending'", (event_id,))
    db.executemany("""
        INSERT INTO academic_impact_reviews(event_id,task_id,task_instance,old_day,new_day,prior_due,prior_time,evidence)
        VALUES(?,?,?,?,?,?,?,?)
        """, result)
    return len(result)


def pending(store):
    db = store._connection
    if not _exists(db):
        return []
    return [dict(row) for row in db.execute(_COLUMNS + _OPEN + " ORDER BY i.id")]


def _proposal(store, row):
    """The new deadline of a repeat occurrence tied to the moved event, or None for any other task."""
    from .desktop_timing import read_workday_calendar
    from .recurrence_schedule import RecurrenceRule, project

    db = store._connection
    link = db.execute("""
        SELECT o.rule_id,r.title,s.schedule FROM recurrence_occurrences o
        JOIN recurrence_schedules s ON s.rule_id=o.rule_id JOIN recurrence_rules r ON r.id=o.rule_id
        WHERE o.task_id=? AND json_extract(s.schedule,'$.academic_event')=?
        """, (row["task_id"], row["event_id"])).fetchone()
    if link is None:
        return None
    rule = RecurrenceRule.decode(link["schedule"])
    found = next(iter(project(link["rule_id"], link["title"], rule, read_workday_calendar(store), rule.first,
                              date.max, date.fromisoformat(row["new_day"]))), None)
    return found


def review(store, identifier: int):
    db = store._connection
    if not _exists(db):
        return None
    row = db.execute(_COLUMNS + ",i.event_id AS event_id" + _OPEN + " AND i.id=?", (identifier,)).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["reason"] = _LABELS[result["evidence"]]
    result["proposed_due"] = None
    occurrence = _proposal(store, result)
    if occurrence is not None:
        result["reason"] = "학사 일정에 연결된 반복 업무입니다. 이미 만들어진 회차는 일정이 바뀌어도 저절로 옮겨지지 않습니다."
        if occurrence.due.isoformat() != result["due"]:
            result["proposed_due"] = occurrence.due.isoformat()
    return result


def apply_proposal(store, identifier: int):
    """Move the repeat occurrence to the deadline that follows the changed event. Returns the new date or None."""
    from .desktop_store import _utc_now
    from .desktop_timing import KST, _stamp
    from .recurrence_schedule import RecurrenceRule
    from datetime import datetime, time

    with store._write() as db:
        item = review(store, identifier)
        if item is None or item["proposed_due"] is None:
            return None
        occurrence = _proposal(store, item)
        db.execute("UPDATE task_deadlines SET due_date=? WHERE task_id=?", (occurrence.due.isoformat(), item["task_id"]))
        db.execute("UPDATE recurrence_slots SET preparation_date=? WHERE task_id=?",
                   (occurrence.preparation.isoformat(), item["task_id"]))
        clock = RecurrenceRule.decode(db.execute(
            "SELECT s.schedule FROM recurrence_occurrences o JOIN recurrence_schedules s ON s.rule_id=o.rule_id "
            "WHERE o.task_id=?", (item["task_id"],)).fetchone()[0]).reminder_clock
        if clock is not None:
            db.execute("UPDATE tasks SET reminder_at=?,scheduled_utc=created_at WHERE id=? AND completed_at IS NULL",
                       (_stamp(datetime.combine(occurrence.preparation, time.fromisoformat(clock), KST)), item["task_id"]))
        db.execute("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
                   (f"학사 일정 변경에 맞춰 마감 이동 · {item['due']} → {occurrence.due.isoformat()}", _utc_now(), item["task_id"]))
        db.execute("UPDATE academic_impact_reviews SET state='reviewed' WHERE id=? AND state='pending'", (identifier,))
        return occurrence.due.isoformat()


def acknowledge(store, identifier: int) -> bool:
    with store._write() as db:
        if review(store, identifier) is None:
            return False
        return db.execute("UPDATE academic_impact_reviews SET state='reviewed' WHERE id=? AND state='pending'",
                          (identifier,)).rowcount == 1
