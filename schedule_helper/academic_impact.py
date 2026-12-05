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
    unique_name = db.execute("SELECT COUNT(*) FROM academic_events WHERE name=?", (event_name,)).fetchone()[0] == 1
    for row in db.execute("""
        SELECT t.id,ti.instance,t.title,p.condition,d.due_date,p.due_time,p.anchor_event
        FROM tasks t JOIN task_instances ti ON ti.task_id=t.id
        LEFT JOIN task_plan p ON p.task_id=t.id
        LEFT JOIN task_deadlines d ON d.task_id=t.id
        WHERE t.completed_at IS NULL
          AND NOT EXISTS(SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
          AND NOT EXISTS(SELECT 1 FROM task_academic_anchors ta WHERE ta.task_id=t.id AND ta.event_id=?)
          AND NOT EXISTS(
              SELECT 1 FROM recurrence_occurrences o JOIN recurrence_schedules s ON s.rule_id=o.rule_id
              WHERE o.task_id=t.id AND json_extract(s.schedule,'$.academic_event')=?
          )
        """, (event_id, event_id)):
        task_id, instance, title, condition, due, due_time, legacy = row
        if due and due[:4] not in years:
            continue
        if legacy == event_name and unique_name:
            continue
        evidence = "title" if _contains(needle, title) else "condition" if _contains(needle, condition) else None
        if evidence:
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


def review(store, identifier: int):
    db = store._connection
    if not _exists(db):
        return None
    row = db.execute(_COLUMNS + _OPEN + " AND i.id=?", (identifier,)).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["reason"] = _LABELS[result["evidence"]]
    return result


def acknowledge(store, identifier: int) -> bool:
    with store._write() as db:
        if review(store, identifier) is None:
            return False
        return db.execute("UPDATE academic_impact_reviews SET state='reviewed' WHERE id=? AND state='pending'",
                          (identifier,)).rowcount == 1
