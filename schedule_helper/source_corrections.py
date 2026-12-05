"""Explicitly reviewed corrections to tasks linked to the same notice."""

from dataclasses import dataclass
import re

from .command_store import record_task_change, task_change_before
from .operations import matches
from .task_semantics import save_deadline
from .workspace_metadata import attach_work_group


_CORRECTION = re.compile(r"(?:정정|변경)\s*(?:안내|공고|통보|사항)|(?:마감|기한|일정)\s*(?:을|이|은)?\s*정정")


@dataclass(frozen=True)
class SourceCorrection:
    source_id: int
    revision: int
    position: int
    task_id: int
    snapshot: dict
    title: str
    before: str
    before_clock: str | None
    after: str
    after_clock: str | None
    evidence: str


def _name(text):
    return "".join(char for char in text.casefold() if char.isalnum())


def has_correction_text(store, source):
    originals, _ = store._source_evidence(store._connection, source)
    return any(_CORRECTION.search(text) for text in originals)


def _eligible(store, db, source, task, position):
    if type(position) is not int or position < 0:
        return None
    row = db.execute("SELECT revision FROM ai_registration_requests WHERE id=? AND state='ready'", (source,)).fetchone()
    if row is None or not any(item["id"] == task for item in matches(store, source)):
        return None
    if not has_correction_text(store, source):
        return None
    proposals = store._proposals(db, source)
    if position >= len(proposals):
        return None
    item = proposals[position]
    if (item["approved"] or not item.get("date_grounded") or not item.get("date_evidence") or
            (item.get("due_time") and not item.get("time_grounded"))):
        return None
    snapshot = task_change_before(db, task)
    if snapshot is None:
        return None
    state = snapshot["state"]
    title = state["tasks"]["title"]
    before = (state["task_deadlines"] or {}).get("due_date")
    before_clock = (state["task_plan"] or {}).get("due_time")
    after, after_clock = item["due_date"], item.get("due_time") or before_clock
    if (state["task_archive"] or state["tasks"]["completed_at"] or not before or
            _name(item["title"]) != _name(title) or (before, before_clock) == (after, after_clock)):
        return None
    return SourceCorrection(source, row[0], position, task, snapshot, title, before, before_clock, after,
                            after_clock, item["date_evidence"])


def preview_source_correction(store, source, task, position):
    with store._write() as db:
        return _eligible(store, db, source, task, position)


def apply_source_correction(store, approval):
    if not isinstance(approval, SourceCorrection):
        raise ValueError("정정할 마감과 대상 업무를 먼저 확인하세요.")
    from .desktop_store import _utc_now

    with store._write() as db:
        current = _eligible(store, db, approval.source_id, approval.task_id, approval.position)
        if current != approval:
            raise ValueError("원본이나 대상 업무가 변경되었습니다. 정정 내용을 다시 확인하세요.")
        db.execute("UPDATE task_deadlines SET due_date=? WHERE task_id=?", (approval.after, approval.task_id))
        db.execute("UPDATE task_plan SET due_time=? WHERE task_id=?", (approval.after_clock, approval.task_id))
        attach_work_group(db, approval.source_id, approval.task_id, position=approval.position)
        db.execute("INSERT OR IGNORE INTO ai_task_sources(task_id,request_id) VALUES (?,?)",
                   (approval.task_id, approval.source_id))
        save_deadline(db, approval.task_id, "document", expression=approval.evidence,
                      source_id=approval.source_id, position=approval.position)
        db.execute("INSERT INTO task_history(task_id,title,event,at_utc) VALUES (?,?,'정정 공문 확인 후 마감 변경',?)",
                   (approval.task_id, approval.title, _utc_now()))
        transaction = record_task_change(db, approval.task_id, approval.snapshot, "document-correction")
        store._mark_approved(db, approval.source_id, approval.position)
        store._finish_source(db, approval.source_id)
    store.collect_attachment_objects()
    return transaction
