"""Preview and clear only work data in the current SQLite workspace."""

from hashlib import sha256
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from .workspace_settings import settings_table, write_setting


# Child tables precede their parents. All are optional for legacy workspaces.
_CLEAR = (
    "command_items", "command_receipts", "change_log", "change_transactions", "command_batches", "workspace_chat",
    "history_attachment_files", "history_import_files", "history_import_drafts",
    "source_attachment_files", "source_retention_choices", "source_voice_spans", "source_document_keys",
    "ai_registration_auto_tasks", "ai_registration_deadline_details", "ai_registration_categories", "ai_registration_notices",
    "ai_registration_schedules", "work_group_proposals", "ai_registration_items", "ai_registration_policy",
    "ai_registration_receipts", "ai_registration_images", "ai_registration_documents", "ai_document_suggestions",
    "ai_reference_notices", "ai_deleted_sources",
    "work_habit_learning_reviews", "work_habit_corrections", "work_task_split_preferences", "work_habit_history",
    "work_habit_edits", "work_habit_suggestion_decisions", "work_habit_task_defaults", "work_habit_source_defaults",
    "work_habits", "habit_evidence", "habit_reminder_occurrences", "habit_proposals",
    "annual_cancellation_checks", "annual_source_conversions", "annual_preparations", "annual_decisions", "annual_observations",
    "academic_impact_reviews", "task_academic_anchors", "academic_event_ids", "academic_events",
    "recurrence_slots", "recurrence_overrides", "recurrence_schedules", "recurrence_schedule_history",
    "recurrence_occurrences", "recurrence_rules", "work_group_sources", "task_work_groups", "work_groups",
    "ai_task_sources", "work_category_tasks", "task_recommendations", "task_deadline_data", "task_importance", "task_memo", "task_links",
    "waiting_recheck_times", "waiting_auto_returns", "notification_snoozes", "notification_dispatch",
    "alert_inbox", "missed_reminders", "reminder_checkpoint", "workspace_cancelled", "task_archive", "task_history", "task_plan",
    "task_board", "task_deadlines", "task_instances", "tasks", "ai_registration_requests", "task_change_versions",
    "command_entity_versions",
)
_KEEP = {"onboarding_state", "work_categories", "sample_settings", "workspace_settings", "attachment_storage_format",
         "task_id_floor", "sync_meta", "sync_ids", "sync_dirty", "sync_shadow", "sync_outbox"}
_MIXED = {"reference_reminders", "attachment_objects"}
_CLOCK_STATE = {"reminder_checkpoint", "notification_dispatch", "missed_reminders", "alert_inbox", "task_change_versions",
                "command_entity_versions", "attachment_objects"}
_CALLBACK_IDS = ("tasks", "workspace_chat", "ai_registration_requests", "history_import_drafts", "recurrence_rules",
                 "academic_event_ids", "academic_impact_reviews", "habit_proposals", "missed_reminders", "notification_dispatch")
_KEY_PATTERNS = ("notification_task:*", "task_chat_session/*", "notification_date_only_seen:*",
                 "annual_preparation_snooze:*", "annual_later:*", "academic_moved:*", "academic_edge:*", "academic_workday:*")  # [4], [5]: cleared, not in the digest
_DATA_KEYS = ("chat_session", "queued_notifications_v1", "reminder_recovery_counts_v1",
              "reminder_recovery_overdue_v1", "reminder_inactive_interval_v1")
_GENERATION = "workspace_reset_generation"
_CLEANUP = "workspace_reset_attachment_cleanup"
_COUNTS = {
    "tasks": ("tasks",), "sources": ("ai_registration_requests",), "history_imports": ("history_import_drafts",),
    "attachments": ("ai_registration_images", "ai_registration_documents", "history_attachment_files"),
    "conversations": ("workspace_chat", "command_batches"), "history": ("task_history", "change_transactions"),
    "recurrences": ("recurrence_rules",), "academic_events": ("academic_events",), "annual_records": ("annual_observations",),
    "habits": ("work_habits", "habit_proposals"),
}
_ID_KEY = re.compile(r"\bid\s+INTEGER\s+PRIMARY\s+KEY\b(?!\s+AUTOINCREMENT)", re.IGNORECASE)


def _scope(db):
    tables = dict(db.execute("SELECT name,sql FROM main.sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'"))
    if "tasks" not in tables or set(tables) - set(_CLEAR) - _KEEP - _MIXED:
        raise ValueError("이 데이터베이스의 업무 초기화 범위를 확인할 수 없습니다.")
    if not db.execute("PRAGMA foreign_keys").fetchone()[0]:
        raise ValueError("업무 데이터의 연결 검사가 활성화되지 않았습니다.")
    database = next((path for _, name, path in db.execute("PRAGMA database_list") if name == "main"), "")
    if not database:
        raise ValueError("현재 업무 데이터베이스 경로를 확인할 수 없습니다.")
    return tables, database


def _filter(table, batch_id):
    if table in ("command_batches", "command_items", "command_receipts") and batch_id is not None:
        key = "id" if table == "command_batches" else "batch_id"
        return f" WHERE {key}<>?", (batch_id,)
    if table == "reference_reminders":
        return " WHERE kind<>'브리핑'", ()
    return "", ()


def _add(digest, value):
    if isinstance(value, bytes):
        digest.update(b"blob:")
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)
        return
    if isinstance(value, str):
        raw = value.encode("utf-8")
        tag = b"text:"
    else:
        raw = repr(value).encode("ascii")
        tag = b"value:"
    digest.update(tag)
    digest.update(len(raw).to_bytes(8, "big"))
    digest.update(raw)


def _snapshot(db, batch_id):
    tables, database = _scope(db)
    digest = sha256()
    _add(digest, database)
    try:
        identity = Path(database).stat()
    except OSError as error:
        raise ValueError("현재 업무 데이터베이스 파일을 확인할 수 없습니다.") from error
    _add(digest, identity.st_dev)
    _add(digest, identity.st_ino)
    _add(digest, batch_id)
    table = settings_table(db)
    generation = db.execute(f"SELECT value FROM {table} WHERE key=?", (_GENERATION,)).fetchone()
    _add(digest, generation[0] if generation else None)
    for row in db.execute(f"""SELECT key,value FROM {table} WHERE key='chat_session'
        OR key GLOB ? OR key GLOB ? OR key GLOB ? ORDER BY key""",
        (_KEY_PATTERNS[0], _KEY_PATTERNS[1], _KEY_PATTERNS[3])):
        for value in row:
            _add(digest, value)

    totals = {}
    for name in (*_CLEAR, "reference_reminders"):
        if name not in tables:
            continue
        where, values = _filter(name, batch_id)
        if name in _CLOCK_STATE:
            continue
        _add(digest, name)
        _add(digest, tables[name])
        columns = db.execute(f'PRAGMA table_info("{name}")').fetchall()
        selected = [row[1] for row in columns if not (name == "tasks" and row[1] == "scheduled_utc")]
        fields = ",".join('"' + column.replace('"', '""') + '"' for column in selected)
        count = 0
        for row in db.execute(f'SELECT {fields} FROM "{name}"{where} ORDER BY rowid', values):
            for value in row:
                _add(digest, value)
            count += 1
        _add(digest, count)
        totals[name] = count
    counts = {label: sum(totals.get(name, 0) for name in names) for label, names in _COUNTS.items()}
    if "history_attachment_files" not in tables:
        counts["attachments"] += totals.get("history_import_files", 0)
    return dict(workspace=database, digest=digest.hexdigest(), counts=counts)


def examine(db, *, batch_id):
    """Materialize a repeatable, bounded-memory preview without modifying the DB."""
    if db.in_transaction:
        return _snapshot(db, batch_id)
    db.execute("BEGIN")
    try:
        return _snapshot(db, batch_id)
    finally:
        db.rollback()


def _monotonic_tables(db, tables, floors):
    previous = db.execute("PRAGMA legacy_alter_table").fetchone()[0]
    db.execute("PRAGMA legacy_alter_table=ON")
    try:
        for table, floor in floors.items():
            body = tables[table].partition("(")[2]
            body, changed = _ID_KEY.subn("id INTEGER PRIMARY KEY AUTOINCREMENT", body, count=1)
            if changed:
                objects = [row[0] for row in db.execute("""SELECT sql FROM main.sqlite_master
                    WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL ORDER BY type,name""", (table,))]
                db.execute(f'CREATE TABLE "reset_preserve_identity" ({body}')
                db.execute(f'DROP TABLE "{table}"')
                db.execute(f'ALTER TABLE "reset_preserve_identity" RENAME TO "{table}"')
                for statement in objects:
                    db.execute(statement)
            if db.execute("UPDATE sqlite_sequence SET seq=MAX(seq,?) WHERE name=?", (floor, table)).rowcount == 0:
                db.execute("INSERT INTO sqlite_sequence(name,seq) VALUES (?,?)", (table, floor))
    finally:
        db.execute(f"PRAGMA legacy_alter_table={int(previous)}")


def clear(db, snapshot, *, batch_id):
    """Clear the reviewed state within the caller's write transaction.

    Keep the current batch for the caller to replace with a sanitized outcome.
    Unreferenced attachment objects remain indexed for post-commit collection.
    """
    if not db.in_transaction or _snapshot(db, batch_id) != snapshot:
        raise ValueError("업무 데이터나 작업공간이 변경되었습니다. 초기화할 범위를 다시 확인하세요.")
    tables, _ = _scope(db)
    floors = {table: db.execute(f'SELECT COALESCE(MAX(id),0) FROM "{table}"').fetchone()[0]
              for table in _CALLBACK_IDS if table in tables}
    if "task_id_floor" in tables and "tasks" in floors:
        floors["tasks"] = max(floors["tasks"], db.execute("SELECT COALESCE(MAX(floor),0) FROM task_id_floor").fetchone()[0])
    for table in ("task_history", "workspace_chat", "missed_reminders", "notification_dispatch", "alert_inbox",
                  "task_change_versions"):
        if table in tables:
            floors["tasks"] = max(floors["tasks"], db.execute(f'SELECT COALESCE(MAX(task_id),0) FROM "{table}"').fetchone()[0])
    if "command_batches" in tables and _ID_KEY.search(tables["tasks"]):
        # Earlier permanent deletions erased their IDs. Reserve their number of possible rowid gaps
        # before switching the allocator. The UI also invalidates pre-reset callback handles.
        floors["tasks"] += db.execute("""SELECT count(*) FROM command_batches WHERE state='applied'
            AND question='업무 영구 삭제' AND summary='업무 1건을 영구 삭제했습니다.' AND targets='{}'""").fetchone()[0]
    if any(floor >= 2**63 - 1 for floor in floors.values()):
        raise ValueError("새 업무 번호를 안전하게 할당할 수 없습니다.")
    for table in (*_CLEAR, "reference_reminders"):
        if table not in tables:
            continue
        where, values = _filter(table, batch_id) if table == "command_batches" else _filter(table, None)
        db.execute(f'DELETE FROM "{table}"{where}', values)
    from .recurrence_schedule import has_schema as has_recurrences, prepare_schema as prepare_recurrences

    if "recurrence_rules" in tables and not has_recurrences(db):
        prepare_recurrences(db)
        tables, _ = _scope(db)
    _monotonic_tables(db, tables, floors)

    settings = settings_table(db)
    for pattern in _KEY_PATTERNS:
        db.execute(f"DELETE FROM {settings} WHERE key GLOB ?", (pattern,))
    for key in _DATA_KEYS:
        write_setting(db, key, None)
    generation = uuid4().hex
    write_setting(db, _GENERATION, generation)
    if "attachment_objects" in tables and db.execute("SELECT 1 FROM attachment_objects LIMIT 1").fetchone():
        write_setting(db, _CLEANUP, generation)
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("초기화 후 데이터베이스 연결을 확인하지 못했습니다.")
    return snapshot["counts"]["tasks"]


def cleanup_pending(store):
    return store.get_setting(_CLEANUP) is not None


def collect_pending(store):
    """Retry only recorded, unreferenced app copies after the reset commits."""
    generation = store.get_setting(_CLEANUP)
    if generation is None:
        return True
    if not store.collect_attachment_objects():
        return False
    try:
        with store._write() as db:
            db.execute(f"DELETE FROM {settings_table(db)} WHERE key=? AND value=?", (_CLEANUP, generation))
    except sqlite3.Error:
        return False
    return not cleanup_pending(store)
