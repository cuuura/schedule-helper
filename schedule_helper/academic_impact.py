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
_OPEN_SQL = """
    FROM academic_impact_reviews i
    JOIN academic_event_ids e ON e.id=i.event_id
    JOIN academic_events ev ON ev.name=e.name AND ev.day=e.day AND (e.day=i.new_day OR ev.end_day=i.new_day)
    JOIN tasks t ON t.id=i.task_id
    JOIN task_instances ti ON ti.task_id=t.id AND ti.instance=i.task_instance
    LEFT JOIN task_deadlines d ON d.task_id=t.id
    LEFT JOIN task_plan p ON p.task_id=t.id
    WHERE i.state='pending' AND t.completed_at IS NULL
      AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
"""
_COLUMNS = """
    SELECT i.id,i.task_id,e.name AS event,t.title,i.old_day,i.new_day,
           i.prior_due,i.prior_time,d.due_date AS due,p.due_time,i.evidence
"""


def _exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='academic_impact_reviews'").fetchone() is not None


def _has_end_day(db):
    return any(row[1] == "end_day" for row in db.execute("PRAGMA table_info(academic_events)"))


def _open(db):
    """The open-review query; a file whose events have no end day (the C# sample's) only matches on the first day."""
    return _OPEN_SQL if _has_end_day(db) else _OPEN_SQL.replace(" AND (e.day=i.new_day OR ev.end_day=i.new_day)", " AND e.day=i.new_day")


def _anchored(db, event_id: int, edge: str, has_end: bool):
    """Open tasks tied to the event (착수 기준) that follow its ``edge`` day: (task id, instance, due, due time)."""
    from .academic_events import anchor_edge

    for task_id, instance, due, due_time in db.execute("""
        SELECT t.id,ti.instance,d.due_date,p.due_time FROM task_academic_anchors a
        JOIN tasks t ON t.id=a.task_id JOIN task_instances ti ON ti.task_id=t.id
        LEFT JOIN task_deadlines d ON d.task_id=t.id LEFT JOIN task_plan p ON p.task_id=t.id
        WHERE a.event_id=? AND t.completed_at IS NULL AND NOT EXISTS(SELECT 1 FROM task_archive x WHERE x.task_id=t.id)
        """, (event_id,)).fetchall():
        follows = anchor_edge(db, task_id) if has_end else "start"
        if follows == edge:
            yield task_id, instance, due, due_time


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
    has_end = _has_end_day(db) and db.execute("SELECT end_day FROM academic_events WHERE name=? AND day=?",
                                              (event_name, new_day.isoformat())).fetchone()[0] is not None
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
                     AND (?=0 OR COALESCE(json_extract(s.schedule,'$.academic_anchor'),'start')='start')
               ) AS repeated
        FROM tasks t JOIN task_instances ti ON ti.task_id=t.id
        LEFT JOIN task_plan p ON p.task_id=t.id
        LEFT JOIN task_deadlines d ON d.task_id=t.id
        WHERE t.completed_at IS NULL
          AND NOT EXISTS(SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
          AND NOT EXISTS(SELECT 1 FROM task_academic_anchors ta WHERE ta.task_id=t.id AND ta.event_id=?)
        """, (event_id, int(has_end), event_id)):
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
    # A task tied to the event itself follows its day (the recommended start moves on its own); its deadline is the user's,
    # so it only gets a review row that proposes the same shift.
    for edge in (("start",) if has_end else ("start", "end")):
        result.extend((event_id, task_id, instance, old_day.isoformat(), new_day.isoformat(), due, due_time, "title")
                      for task_id, instance, due, due_time in _anchored(db, event_id, edge, _has_end_day(db)))
    return _store(db, event_id, result, supersede_all=True)


def queue_end(db, event_id: int, event_name: str, old_end: date, new_end: date) -> int:
    """The event's last day moved (its first day did not): reviews for the tasks and repeat occurrences that follow the end."""
    result = [(event_id, task_id, instance, old_end.isoformat(), new_end.isoformat(), due, due_time, "title")
              for task_id, instance, due, due_time in _anchored(db, event_id, "end", True)]
    for task_id, instance, due, due_time in db.execute("""
        SELECT o.task_id,ti.instance,d.due_date,p.due_time FROM recurrence_occurrences o
        JOIN recurrence_schedules s ON s.rule_id=o.rule_id JOIN tasks t ON t.id=o.task_id
        JOIN task_instances ti ON ti.task_id=t.id LEFT JOIN task_deadlines d ON d.task_id=t.id LEFT JOIN task_plan p ON p.task_id=t.id
        WHERE json_extract(s.schedule,'$.academic_event')=? AND json_extract(s.schedule,'$.academic_anchor')='end'
          AND t.completed_at IS NULL AND NOT EXISTS(SELECT 1 FROM task_archive x WHERE x.task_id=t.id)
        """, (event_id,)).fetchall():
        result.append((event_id, task_id, instance, old_end.isoformat(), new_end.isoformat(), due, due_time, "title"))
    return _store(db, event_id, result, supersede_all=False)


def _store(db, event_id, result, *, supersede_all):
    if not result and not _exists(db):
        return 0
    db.execute(_SCHEMA)
    if supersede_all:
        db.execute("UPDATE academic_impact_reviews SET state='superseded' WHERE event_id=? AND state='pending'", (event_id,))
    else:
        db.executemany("UPDATE academic_impact_reviews SET state='superseded' WHERE event_id=? AND task_id=? AND state='pending'",
                       [(event_id, row[1]) for row in result])
    db.executemany("""
        INSERT INTO academic_impact_reviews(event_id,task_id,task_instance,old_day,new_day,prior_due,prior_time,evidence)
        VALUES(?,?,?,?,?,?,?,?)
        """, [row for row in result])
    return len(result)


def pending(store):
    db = store._connection
    if not _exists(db):
        return []
    return [dict(row) for row in db.execute(_COLUMNS + _open(db) + " ORDER BY i.id")]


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


def _anchored_proposal(store, row):
    """For a task tied to the moved event: the day its deadline would move to by the same shift ('' when it has no deadline),
    or None when the task is not tied to the event."""
    from .desktop_timing import read_workday_calendar

    db = store._connection
    if not db.execute("SELECT 1 FROM task_academic_anchors WHERE task_id=? AND event_id=?", (row["task_id"], row["event_id"])).fetchone():
        return None
    if not row["due"]:
        return ""
    shift = date.fromisoformat(row["new_day"]) - date.fromisoformat(row["old_day"])
    moved = read_workday_calendar(store).preparation_day(date.fromisoformat(row["due"]) + shift)
    return moved.isoformat() if moved is not None else ""


def review(store, identifier: int):
    db = store._connection
    if not _exists(db):
        return None
    row = db.execute(_COLUMNS + ",i.event_id AS event_id" + _open(db) + " AND i.id=?", (identifier,)).fetchone()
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
    anchored = _anchored_proposal(store, result)
    if anchored is not None:
        result["reason"] = ("이 일정으로 만든 준비 업무입니다. 권장 착수일은 일정을 따라 옮겨졌고, 마감은 그대로입니다."
                            + ("" if result["due"] else " 마감이 없어 제안할 날짜가 없습니다."))
        if anchored and anchored != result["due"]:
            result["proposed_due"] = anchored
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
        if occurrence is None:  # a task tied to the event itself: the same shift as the event
            db.execute("UPDATE task_deadlines SET due_date=? WHERE task_id=?", (item["proposed_due"], item["task_id"]))
            db.execute("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
                       (f"학사 일정 변경에 맞춰 마감 이동 · {item['due']} → {item['proposed_due']}", _utc_now(), item["task_id"]))
            db.execute("UPDATE academic_impact_reviews SET state='reviewed' WHERE id=? AND state='pending'", (identifier,))
            return item["proposed_due"]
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
