"""One reviewed task deletion and its current-workspace retention boundary."""

import json
import re
import unicodedata

from .command_intent import explicit_user_text
from .workspace_settings import TASK_NOTIFICATION_PREFIX, settings_table, write_setting


_REQUEST = re.compile(r"(?:(.+?)\s+)?영구\s*삭제(?:\s*해\s*(?:줘요?|주세요|주십시오))?\s*[.!。]*$")
_DEPENDENTS = {"annual_decisions": "task_id", "annual_source_conversions": "task_id", "recurrence_occurrences": "task_id",
               "recurrence_slots": "task_id", "habit_reminder_occurrences": "task_id", "habit_evidence": "task_id",
               "task_plan": "anchor_task"}


def _name(text):
    return "".join(char for char in unicodedata.normalize("NFKC", text).casefold() if char.isalnum())


def is_delete_request(question):
    return "\n" not in question and bool(explicit_user_text(question) and _REQUEST.fullmatch(question.strip()))


def explicit_delete(question, title):
    if not is_delete_request(question):
        return False
    match = _REQUEST.fullmatch(question.strip())
    subject = (match[1] or "").strip()
    if _name(subject) in {"", "업무", "업무를", "이업무", "이업무를", "선택한업무", "선택한업무를"}:
        return True
    subject = re.sub(r"\s+업무(?:를|을)?$|[을를]$", "", subject).strip(" '‘’\"“”")
    return bool(_name(title) and _name(subject) == _name(title))


def _table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def examine(db, task):
    if any(_table(db, table) and db.execute(f"SELECT 1 FROM {table} WHERE {key}=? LIMIT 1", (task,)).fetchone()
           for table, key in _DEPENDENTS.items()):
        raise ValueError("반복·연간·습관 규칙이나 다른 업무가 사용하는 업무입니다. 보관을 사용하세요.")
    instance = db.execute("SELECT instance FROM task_instances WHERE task_id=?", (task,)).fetchone()[0]
    if db.execute("""WITH related_batches AS (
            SELECT b.id, b.targets FROM command_batches b WHERE EXISTS(
                SELECT 1 FROM json_each(b.targets) j WHERE j.key GLOB 't[0-9]*'
                AND json_extract(j.value,'$.snapshot.instance')=?)
            UNION SELECT b.id,b.targets FROM command_batches b JOIN change_transactions t ON t.batch_id=b.id
                JOIN change_log l ON l.transaction_id=t.id WHERE l.entity_kind='task' AND l.entity_id=? AND l.instance=?
        ), related_transactions AS (
            SELECT t.id FROM change_transactions t JOIN change_log l ON l.transaction_id=t.id
                WHERE l.entity_kind='task' AND l.entity_id=? AND l.instance=?
            UNION SELECT id FROM change_transactions WHERE batch_id IN (SELECT id FROM related_batches)
        ) SELECT 1 FROM related_batches b JOIN json_each(b.targets) j
            WHERE j.key GLOB '[tr][0-9]*' AND json_extract(j.value,'$.snapshot.instance') IS NOT ?
        UNION ALL SELECT 1 FROM change_log WHERE transaction_id IN (SELECT id FROM related_transactions)
            AND (entity_kind<>'task' OR entity_id<>? OR instance IS NOT ?)
        LIMIT 1""", (instance, task, instance, task, instance, instance, task, instance)).fetchone():
        raise ValueError("다른 업무와 묶인 대화나 변경 기록이 있습니다. 관련 기록을 보존하려면 업무를 보관하세요.")
    sources = []
    for row in db.execute("""SELECT r.id,r.revision,r.state FROM ai_task_sources l
        JOIN ai_registration_requests r ON r.id=l.request_id WHERE l.task_id=? ORDER BY r.id""", (task,)):
        identifier = row["id"]
        shared = row["state"] in ("pending", "ready") or db.execute(
            "SELECT 1 FROM ai_task_sources WHERE request_id=? AND task_id<>? LIMIT 1", (identifier, task),
        ).fetchone() is not None
        shared = shared or any(_table(db, table) and db.execute(
            f"SELECT 1 FROM {table} WHERE source_id=? AND task_id<>? LIMIT 1", (identifier, task),
        ).fetchone() for table in ("annual_source_conversions", "task_recommendations", "task_deadline_data"))
        shared = shared or db.execute("SELECT 1 FROM ai_registration_auto_tasks WHERE request_id=? AND task_id<>? LIMIT 1",
                                      (identifier, task)).fetchone() is not None
        if _table(db, "work_group_sources"):
            shared = shared or db.execute("""SELECT 1 FROM work_group_sources g JOIN task_work_groups l ON l.group_id=g.group_id
                WHERE g.request_id=? AND l.task_id<>? LIMIT 1""", (identifier, task)).fetchone() is not None
        sources.append(dict(id=identifier, revision=row["revision"], state=row["state"], shared=bool(shared)))
    return sources


def caption(label, sources):
    shared = sum(item["shared"] for item in sources)
    return (f"{label}\n이 업무 1건과 이 업무에만 연결된 원본 {len(sources) - shared}건을 영구 삭제합니다.\n"
            f"공유 원본 {shared}건은 연결만 해제하며, 연결 경로의 원래 파일은 유지합니다.\n"
            "이 업무에 연결된 대화와 변경 기록을 삭제합니다. 실행 취소할 수 없습니다.\n"
            "자동 백업에는 최대 30일 남습니다. 정리가 지연될 수 있으며 직접 저장한 백업은 별도로 남습니다.")


def _forget_history(db, task, instance, current_batch):
    # examine() rejects mixed transactions before any history is removed.
    db.execute("CREATE TEMP TABLE forgotten_batches(id INTEGER PRIMARY KEY)")
    db.execute("CREATE TEMP TABLE forgotten_transactions(id INTEGER PRIMARY KEY)")
    db.execute("""INSERT INTO forgotten_batches SELECT b.id FROM command_batches b WHERE b.id<>? AND (
        EXISTS(SELECT 1 FROM json_each(b.targets) j WHERE j.key GLOB 't[0-9]*'
               AND json_extract(j.value,'$.snapshot.instance')=?)
        OR json_extract(b.targets,'$._conversation[2]')=?)""", (current_batch, instance, instance))
    db.execute("""INSERT OR IGNORE INTO forgotten_batches SELECT t.batch_id FROM change_transactions t
        JOIN change_log l ON l.transaction_id=t.id WHERE l.entity_kind='task' AND l.entity_id=? AND l.instance=?
        AND t.batch_id IS NOT NULL AND t.batch_id<>?""", (task, instance, current_batch))
    db.execute("""INSERT INTO forgotten_transactions SELECT t.id FROM change_transactions t
        WHERE t.batch_id IN (SELECT id FROM forgotten_batches) OR EXISTS(
            SELECT 1 FROM change_log l WHERE l.transaction_id=t.id AND l.entity_kind='task' AND l.entity_id=? AND l.instance=?)""",
        (task, instance))
    db.execute("""INSERT OR IGNORE INTO forgotten_transactions SELECT id FROM change_transactions
        WHERE undo_of IN (SELECT id FROM forgotten_transactions) OR id IN (
            SELECT undo_of FROM change_transactions WHERE id IN (SELECT id FROM forgotten_transactions))""")
    db.execute("DELETE FROM change_log WHERE transaction_id IN (SELECT id FROM forgotten_transactions)")
    db.execute("DELETE FROM change_transactions WHERE id IN (SELECT id FROM forgotten_transactions)")
    db.execute("DROP TABLE forgotten_transactions")
    db.execute("INSERT OR IGNORE INTO forgotten_batches VALUES (?)", (current_batch,))
    for table in ("command_items", "command_receipts"):
        db.execute(f"DELETE FROM {table} WHERE batch_id IN (SELECT id FROM forgotten_batches)")
    db.execute("DELETE FROM command_batches WHERE id<>? AND id IN (SELECT id FROM forgotten_batches)", (current_batch,))
    db.execute("DROP TABLE forgotten_batches")
    db.execute("DELETE FROM workspace_chat WHERE task_id=? AND (instance=? OR instance IS NULL)", (task, instance))
    db.execute("DELETE FROM task_history WHERE task_id=?", (task,))


def _forget_source(db, source, now):
    for table in ("ai_registration_images", "ai_registration_documents", "source_attachment_files", "source_retention_choices",
                  "source_voice_spans", "ai_registration_auto_tasks", "ai_registration_policy", "ai_registration_items",
                  "ai_registration_receipts", "ai_document_suggestions", "ai_reference_notices", "ai_registration_notices"):
        if _table(db, table):
            db.execute(f"DELETE FROM {table} WHERE request_id=?", (source,))
    db.execute("UPDATE ai_registration_requests SET input='',memo='',failed=0 WHERE id=?", (source,))
    db.execute("INSERT OR IGNORE INTO ai_deleted_sources(request_id,deleted_utc) VALUES (?,?)", (source, now))


def remove(db, task, instance, sources, current_batch, now):
    from .desktop_timing import ANNUAL_SNOOZE_PREFIX, _QUEUE_KEY

    group_ids = [row[0] for row in db.execute("SELECT group_id FROM task_work_groups WHERE task_id=?", (task,))] if _table(
        db, "task_work_groups") else []
    _forget_history(db, task, instance, current_batch)
    db.execute("UPDATE ai_registration_auto_tasks SET task_id=NULL WHERE task_id=?", (task,))
    for source in sources:
        if not source["shared"]:
            _forget_source(db, source["id"], now)
    table = settings_table(db)
    db.execute(f"""DELETE FROM {table} WHERE key IN (?,?,?) OR instr(key,?)=1""", (
        TASK_NOTIFICATION_PREFIX + str(task), ANNUAL_SNOOZE_PREFIX + str(task), f"task_chat_session/{task}/{instance}",
        f"notification_date_only_seen:{task}:",
    ))
    queue = db.execute(f"SELECT value FROM {table} WHERE key=?", (_QUEUE_KEY,)).fetchone()
    if queue:
        remaining = [row for row in json.loads(queue[0]) if row[0] != task]
        write_setting(db, _QUEUE_KEY, json.dumps(remaining, ensure_ascii=False, separators=(",", ":")) if remaining else None)
    for table in ("ai_task_sources", "annual_cancellation_checks", "workspace_cancelled", "task_archive",
                  "task_academic_anchors", "task_deadlines", "task_memo", "missed_reminders", "notification_dispatch"):
        if _table(db, table):
            db.execute(f"DELETE FROM {table} WHERE task_id=?", (task,))
    db.execute("DELETE FROM tasks WHERE id=?", (task,))
    db.execute("DELETE FROM task_change_versions WHERE task_id=?", (task,))
    for group in group_ids:
        db.execute("""DELETE FROM work_groups WHERE id=?
            AND NOT EXISTS(SELECT 1 FROM task_work_groups WHERE group_id=work_groups.id)
            AND NOT EXISTS(SELECT 1 FROM work_group_sources WHERE group_id=work_groups.id)""", (group,))


def _archived_label(db, task):
    row = db.execute("""SELECT t.title,d.due_date,a.annual_cancellation,c.task_id IS NOT NULL AS cancelled,
        COALESCE(b.category,'') AS category FROM task_archive a JOIN tasks t ON t.id=a.task_id
        LEFT JOIN task_deadlines d ON d.task_id=t.id LEFT JOIN workspace_cancelled c ON c.task_id=t.id
        LEFT JOIN task_board b ON b.task_id=t.id WHERE a.task_id=?""", (task,)).fetchone()
    if row is None:
        raise ValueError("보관 목록에 없는 업무는 여기서 영구 삭제할 수 없습니다.")
    status = "취소" if row["cancelled"] or row["annual_cancellation"] else "보관"
    return f"‘{row['title']}’ · 업무 #{task} · 마감 {row['due_date'] or '없음'} · {row['category'] or '미분류'} · {status}"


def review_archived(store, task):
    """The confirmation text and source scope for deleting one archived task from the archive list."""
    from .command_store import _ensure

    with store._write() as db:
        _ensure(db)
        label = _archived_label(db, task)
        sources = examine(db, task)
    return dict(sources=sources, caption=caption(label, sources))


def delete_archived(store, task, expected_sources, now):
    """Delete one archived task after the same scope check the chat-reviewed deletion makes."""
    from .command_store import _ensure

    with store._write() as db:
        _ensure(db)
        _archived_label(db, task)
        sources = examine(db, task)
        if sources != expected_sources:
            raise ValueError("업무나 원본 연결이 변경되었습니다. 삭제 범위를 다시 확인하세요.")
        instance = db.execute("SELECT instance FROM task_instances WHERE task_id=?", (task,)).fetchone()[0]
        remove(db, task, instance, sources, -1, now)
    store.collect_attachment_objects()
