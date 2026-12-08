"""Snapshots of repeat rules for the reversible change history (undo of an AI app's change)."""

from __future__ import annotations

from datetime import date
from hashlib import sha256

from .recurrence_schedule import RecurrenceRule, has_schema


def _old_rule(entry):
    state = entry["schedule"]
    record = entry["rule"]
    return (RecurrenceRule.decode(state["schedule"]) if state else RecurrenceRule(
        date.fromisoformat(record["first_date"]), "daily" if record["interval_days"] == 1 else "weekly"
    ))


def snapshot(db, rule_id):
    rule = db.execute("SELECT * FROM recurrence_rules WHERE id=?", (rule_id,)).fetchone()
    if rule is None:
        return None
    current, slots, overrides, latest = None, [], [], None
    if has_schema(db):
        current = db.execute("SELECT * FROM recurrence_schedules WHERE rule_id=?", (rule_id,)).fetchone()
        slots = [dict(row) for row in db.execute(
            "SELECT * FROM recurrence_slots WHERE rule_id=? AND task_id IS NULL ORDER BY slot", (rule_id,))]
        overrides = [dict(row) for row in db.execute(
            "SELECT * FROM recurrence_overrides WHERE rule_id=? ORDER BY slot", (rule_id,))]
        latest = db.execute(
            "SELECT MAX(id) FROM recurrence_schedule_history WHERE rule_id=?", (rule_id,)
        ).fetchone()[0]
    generated = sha256()
    for row in db.execute("SELECT occurrence_date,task_id FROM recurrence_occurrences WHERE rule_id=? ORDER BY occurrence_date",
                          (rule_id,)):
        generated.update(f"{row[0]}:{row[1]}\n".encode())
    return dict(rule=dict(rule), schedule=dict(current) if current else None, slots=slots, overrides=overrides,
                generated=generated.hexdigest(), latest=latest)


def restore(db, rule_id, before, after):
    if snapshot(db, rule_id) != after:
        raise ValueError("반복 규칙이 이후 변경되었습니다.")
    if before is None:
        db.execute("UPDATE recurrence_rules SET is_active=0 WHERE id=?", (rule_id,))
        return
    if before["generated"] != after["generated"]:
        raise ValueError("새 회차가 생겼습니다. 반복 규칙 화면에서 직접 조정하세요.")
    previous = before["rule"]
    db.execute("UPDATE recurrence_rules SET title=?,first_date=?,interval_days=?,is_active=? WHERE id=?",
               (previous["title"], previous["first_date"], previous["interval_days"], previous["is_active"], rule_id))
    if not has_schema(db):
        return
    if current := before["schedule"]:
        db.execute("UPDATE recurrence_schedules SET schedule=?,effective_date=?,revision=revision+1 WHERE rule_id=?",
                   (current["schedule"], current["effective_date"], rule_id))
    elif after["schedule"]:
        db.execute("DELETE FROM recurrence_schedules WHERE rule_id=?", (rule_id,))
    db.execute("DELETE FROM recurrence_slots WHERE rule_id=? AND task_id IS NULL", (rule_id,))
    for slot in before["slots"]:
        if slot["task_id"] is None:
            db.execute("INSERT INTO recurrence_slots(rule_id,slot,nominal_date) VALUES(?,?,?)",
                       (rule_id, slot["slot"], slot["nominal_date"]))
    historical = _old_rule(after)
    revision = after["schedule"]["revision"] if after["schedule"] else 0
    db.execute("""INSERT INTO recurrence_schedule_history(rule_id,revision,title,schedule,effective_date)
                  VALUES(?,?,?,?,?)""", (rule_id, revision, after["rule"]["title"], historical.encode(),
                                           after["schedule"].get("effective_date") if after["schedule"] else None))
