"""Canonical SQLite schema captured from C# tag v0.7.1-sample (58f760c)."""

DEADLINE_DETAILS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_registration_deadline_details (
    request_id INTEGER NOT NULL, position INTEGER NOT NULL,
    due_time TEXT, due_time_evidence TEXT, condition TEXT,
    time_grounded INTEGER NOT NULL CHECK(time_grounded IN (0,1)),
    condition_grounded INTEGER NOT NULL CHECK(condition_grounded IN (0,1)),
    CHECK((due_time IS NULL AND due_time_evidence IS NULL AND time_grounded=0)
       OR (due_time IS NOT NULL AND due_time_evidence IS NOT NULL)),
    CHECK(condition IS NOT NULL OR condition_grounded=0),
    PRIMARY KEY(request_id,position),
    FOREIGN KEY(request_id,position) REFERENCES ai_registration_items(request_id,position) ON DELETE CASCADE
)
"""
DEADLINE_DETAILS_PURGE = """
CREATE TRIGGER IF NOT EXISTS clear_ai_deadline_details
AFTER INSERT ON ai_deleted_sources
BEGIN DELETE FROM ai_registration_deadline_details WHERE request_id=NEW.request_id; END
"""

DROPPED_NOTICE_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_registration_notices (
    request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id) ON DELETE CASCADE,
    notice TEXT NOT NULL CHECK(length(notice) BETWEEN 1 AND 300)
)
"""

PROPOSAL_CATEGORIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_registration_categories (
    request_id INTEGER NOT NULL, position INTEGER NOT NULL,
    category TEXT NOT NULL CHECK(typeof(category)='text' AND length(category) BETWEEN 1 AND 100),
    evidence TEXT NOT NULL CHECK(typeof(evidence)='text' AND length(evidence) BETWEEN 1 AND 300),
    grounded INTEGER NOT NULL CHECK(grounded IN (0,1)),
    PRIMARY KEY(request_id,position),
    FOREIGN KEY(request_id,position) REFERENCES ai_registration_items(request_id,position) ON DELETE CASCADE
)
"""
PROPOSAL_CATEGORIES_PURGE = """
CREATE TRIGGER IF NOT EXISTS clear_ai_categories
AFTER INSERT ON ai_deleted_sources
BEGIN DELETE FROM ai_registration_categories WHERE request_id=NEW.request_id; END
"""

HISTORY_IMPORT_FILES_SCHEMA = """
CREATE TABLE IF NOT EXISTS history_import_files (
    draft_id INTEGER PRIMARY KEY REFERENCES history_import_drafts(id) ON DELETE CASCADE,
    file_name TEXT NOT NULL CHECK(typeof(file_name)='text' AND length(file_name) BETWEEN 1 AND 255
        AND instr(file_name,'/')=0 AND instr(file_name,char(92))=0 AND instr(file_name,char(0))=0),
    data BLOB NOT NULL CHECK(typeof(data)='blob' AND length(data) BETWEEN 1 AND 20*1024*1024),
    detail TEXT NOT NULL CHECK(typeof(detail)='text' AND length(detail)<=1000)
)
"""

from .alert_inbox import INDEX_SQL as _ALERT_INBOX_INDEX, TABLE_SQL as _ALERT_INBOX_SQL

SCHEMA = (
    ('table', 'tasks', 'CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL, reminder_at TEXT, completed_at TEXT, scheduled_utc TEXT)'),
    ('table', 'reminder_checkpoint', 'CREATE TABLE reminder_checkpoint (id INTEGER PRIMARY KEY CHECK (id = 1), through_utc TEXT NOT NULL)'),
    ('table', 'missed_reminders', 'CREATE TABLE missed_reminders (id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, title TEXT NOT NULL, reminder_utc TEXT NOT NULL, acknowledged INTEGER NOT NULL DEFAULT 0, UNIQUE(task_id, reminder_utc))'),
    ('table', 'task_deadlines', 'CREATE TABLE task_deadlines (task_id INTEGER PRIMARY KEY, due_date TEXT NOT NULL)'),
    ('table', 'sample_settings', 'CREATE TABLE sample_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)'),
    ('table', 'recurrence_rules', 'CREATE TABLE recurrence_rules (id INTEGER PRIMARY KEY, title TEXT NOT NULL, first_date TEXT NOT NULL, interval_days INTEGER NOT NULL CHECK (interval_days IN (1, 7)), is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)))'),
    ('table', 'recurrence_occurrences', 'CREATE TABLE recurrence_occurrences (rule_id INTEGER NOT NULL REFERENCES recurrence_rules(id), occurrence_date TEXT NOT NULL, task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id), PRIMARY KEY (rule_id, occurrence_date))'),
    ('table', 'ai_registration_requests', "CREATE TABLE ai_registration_requests (id INTEGER PRIMARY KEY, input TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','ready','approved','dismissed')), memo TEXT NOT NULL DEFAULT '', created_utc TEXT, revision INTEGER NOT NULL DEFAULT 0 CHECK(revision >= 0), failed INTEGER NOT NULL DEFAULT 0 CHECK(failed IN (0, 1)))"),
    ('table', 'ai_registration_items', 'CREATE TABLE ai_registration_items (request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id), position INTEGER NOT NULL, title TEXT NOT NULL, due_date TEXT, date_status INTEGER NOT NULL DEFAULT 0 CHECK(date_status IN (0, 1, 2, 3)), date_evidence TEXT, approved INTEGER NOT NULL DEFAULT 0 CHECK(approved IN (0, 1)), PRIMARY KEY(request_id, position))'),
    ('table', 'ai_registration_images', 'CREATE TABLE ai_registration_images (request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id), position INTEGER NOT NULL, media_type TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY(request_id, position))'),
    ('table', 'ai_registration_policy', 'CREATE TABLE ai_registration_policy (request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id), mode INTEGER NOT NULL CHECK(mode IN (1,2)), applied_utc TEXT, undone_utc TEXT, CHECK(undone_utc IS NULL OR applied_utc IS NOT NULL))'),
    ('table', 'ai_registration_auto_tasks', 'CREATE TABLE ai_registration_auto_tasks (request_id INTEGER NOT NULL REFERENCES ai_registration_policy(request_id), position INTEGER NOT NULL, task_id INTEGER UNIQUE REFERENCES tasks(id), created_utc TEXT NOT NULL, PRIMARY KEY(request_id,position), FOREIGN KEY(request_id,position) REFERENCES ai_registration_items(request_id,position))'),
    ('table', 'ai_registration_documents', "CREATE TABLE ai_registration_documents (request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id), position INTEGER NOT NULL, file_name TEXT NOT NULL, data BLOB NOT NULL, extracted_text TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('extracted','partial','unprocessed')), detail TEXT NOT NULL, PRIMARY KEY(request_id,position))"),
    ('table', 'ai_registration_receipts', 'CREATE TABLE ai_registration_receipts (request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id), revision INTEGER NOT NULL CHECK(revision >= 0), review_mode INTEGER NOT NULL CHECK(review_mode IN (0,1,2)), response TEXT NOT NULL CHECK(length(CAST(response AS BLOB)) <= 65536), codex_wire INTEGER NOT NULL DEFAULT 0 CHECK(codex_wire IN (0,1)))'),
    ('table', 'ai_document_suggestions', 'CREATE TABLE ai_document_suggestions (request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id), number TEXT, sender TEXT, issued TEXT, evidence TEXT NOT NULL, CHECK(number IS NOT NULL OR sender IS NOT NULL OR issued IS NOT NULL))'),
    ('table', 'ai_reference_notices', 'CREATE TABLE ai_reference_notices (request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id), reason TEXT NOT NULL CHECK(length(reason) BETWEEN 1 AND 300))'),
    ('trigger', 'discard_ai_reference_notice_after_source_change', "CREATE TRIGGER discard_ai_reference_notice_after_source_change AFTER UPDATE OF revision,state ON ai_registration_requests WHEN OLD.revision <> NEW.revision OR (OLD.state='ready' AND NEW.state <> 'ready') BEGIN DELETE FROM ai_reference_notices WHERE request_id=NEW.id; END"),
    ('trigger', 'discard_ai_document_suggestion_after_source_change', "CREATE TRIGGER discard_ai_document_suggestion_after_source_change AFTER UPDATE OF revision,state ON ai_registration_requests WHEN OLD.revision <> NEW.revision OR (OLD.state='ready' AND NEW.state <> 'ready') BEGIN DELETE FROM ai_document_suggestions WHERE request_id=NEW.id; END"),
    ('trigger', 'discard_ai_receipt_after_source_change', 'CREATE TRIGGER discard_ai_receipt_after_source_change AFTER UPDATE OF revision,state ON ai_registration_requests WHEN OLD.revision <> NEW.revision OR OLD.state <> NEW.state BEGIN DELETE FROM ai_registration_receipts WHERE request_id=NEW.id; END'),
    ('table', 'task_instances', 'CREATE TABLE task_instances(task_id INTEGER PRIMARY KEY,instance TEXT NOT NULL UNIQUE)'),
    ('trigger', 'chat_task_insert', 'CREATE TRIGGER chat_task_insert AFTER INSERT ON tasks BEGIN INSERT OR REPLACE INTO task_instances VALUES(NEW.id,hex(randomblob(16))); END'),
    ('table', 'workspace_chat', "CREATE TABLE workspace_chat(id INTEGER PRIMARY KEY,task_id INTEGER NOT NULL,title TEXT NOT NULL,original_due TEXT,question TEXT NOT NULL,answer TEXT,action TEXT,new_due TEXT,state TEXT NOT NULL,applied_at TEXT, instance TEXT, session TEXT NOT NULL DEFAULT 'initial')"),
    ('trigger', 'chat_task_delete', "CREATE TRIGGER chat_task_delete AFTER DELETE ON tasks BEGIN UPDATE workspace_chat SET state='dismissed' WHERE task_id=OLD.id AND state IN ('pending','review','applied'); DELETE FROM task_instances WHERE task_id=OLD.id; END"),
    ('table', 'history_import_drafts', 'CREATE TABLE history_import_drafts(id INTEGER PRIMARY KEY,original TEXT NOT NULL,draft TEXT,state TEXT NOT NULL)'),
    ('table', 'task_plan', 'CREATE TABLE task_plan(task_id INTEGER PRIMARY KEY REFERENCES tasks(id),internal_due TEXT,due_time TEXT,condition TEXT NOT NULL,completion_check TEXT NOT NULL,priority INTEGER NOT NULL CHECK(priority BETWEEN 0 AND 2),lead_days INTEGER NOT NULL CHECK(lead_days BETWEEN 0 AND 366),anchor_task INTEGER REFERENCES tasks(id),anchor_event TEXT,CHECK(anchor_task IS NULL OR anchor_event IS NULL))'),
    ('trigger', 'task_plan_cleanup', 'CREATE TRIGGER task_plan_cleanup AFTER DELETE ON tasks BEGIN DELETE FROM task_plan WHERE task_id=OLD.id; UPDATE task_plan SET anchor_task=NULL,lead_days=0 WHERE anchor_task=OLD.id; END'),
    ('table', 'workspace_cancelled', 'CREATE TABLE workspace_cancelled(task_id INTEGER PRIMARY KEY REFERENCES tasks(id),at_utc TEXT NOT NULL)'),
    ('table', 'task_board', "CREATE TABLE task_board(task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,state TEXT NOT NULL,category TEXT NOT NULL DEFAULT '',recheck_date TEXT, waiting_prior_state TEXT CHECK (waiting_prior_state IN ('할 일','하는 중')), waiting_revision TEXT CHECK (length(waiting_revision)=32 AND waiting_revision NOT GLOB '*[^0-9A-F]*'))"),
    ('table', 'task_history', 'CREATE TABLE task_history(id INTEGER PRIMARY KEY,task_id INTEGER NOT NULL,title TEXT NOT NULL,event TEXT NOT NULL,at_utc TEXT NOT NULL)'),
    ('trigger', 'workspace_add', "CREATE TRIGGER workspace_add AFTER INSERT ON tasks BEGIN INSERT INTO task_history(task_id,title,event,at_utc) VALUES(NEW.id,NEW.title,'등록',strftime('%Y-%m-%dT%H:%M:%fZ','now')); END"),
    ('trigger', 'workspace_edit', "CREATE TRIGGER workspace_edit AFTER UPDATE OF title,reminder_at,completed_at ON tasks WHEN OLD.title IS NOT NEW.title OR OLD.reminder_at IS NOT NEW.reminder_at OR OLD.completed_at IS NOT NEW.completed_at BEGIN INSERT INTO task_history(task_id,title,event,at_utc) VALUES(NEW.id,NEW.title,CASE WHEN OLD.completed_at IS NULL AND NEW.completed_at IS NOT NULL THEN '완료' ELSE '편집' END,strftime('%Y-%m-%dT%H:%M:%fZ','now')); END"),
    ('table', 'annual_observations', 'CREATE TABLE annual_observations(title TEXT NOT NULL,category TEXT NOT NULL,observed TEXT NOT NULL,anchor TEXT NOT NULL,PRIMARY KEY(title,category,observed))'),
    ('table', 'academic_events', "CREATE TABLE academic_events(name TEXT NOT NULL,day TEXT NOT NULL,end_day TEXT,kind TEXT NOT NULL DEFAULT '기타',source_url TEXT,memo TEXT NOT NULL DEFAULT '',origin TEXT NOT NULL DEFAULT 'manual',edited INTEGER NOT NULL DEFAULT 0 CHECK(edited IN (0,1)),created_utc TEXT,PRIMARY KEY(name,day))"),
    ('table', 'annual_decisions', 'CREATE TABLE annual_decisions(title TEXT NOT NULL,category TEXT NOT NULL,year INTEGER NOT NULL,state TEXT NOT NULL,task_id INTEGER,PRIMARY KEY(title,category,year))'),
    ('table', 'task_archive', 'CREATE TABLE task_archive (task_id INTEGER PRIMARY KEY REFERENCES tasks(id), archived_utc TEXT NOT NULL, annual_cancellation INTEGER NOT NULL DEFAULT 0 CHECK(annual_cancellation IN (0,1)))'),
    ('table', 'ai_task_sources', 'CREATE TABLE ai_task_sources (task_id INTEGER NOT NULL REFERENCES tasks(id), request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id), PRIMARY KEY(task_id,request_id))'),
    ('index', 'ai_task_sources_request', 'CREATE INDEX ai_task_sources_request ON ai_task_sources(request_id)'),
    ('table', 'ai_deleted_sources', 'CREATE TABLE ai_deleted_sources (request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id), deleted_utc TEXT NOT NULL)'),
    ('table', 'annual_cancellation_checks', "CREATE TABLE annual_cancellation_checks (task_id INTEGER PRIMARY KEY REFERENCES task_archive(task_id), requested_utc TEXT NOT NULL, answered_utc TEXT, answer TEXT CHECK(answer IN ('올해 해당 없음','다시 올 수 있음')), CHECK((answered_utc IS NULL)=(answer IS NULL)))"),
    ('trigger', 'waiting_completed_revision', "CREATE TRIGGER waiting_completed_revision AFTER UPDATE OF completed_at ON tasks WHEN OLD.completed_at IS NOT NEW.completed_at BEGIN UPDATE task_board SET waiting_revision=hex(randomblob(16)) WHERE state='기다리는 중' AND task_id=NEW.id; END"),
    ('trigger', 'waiting_archive_revision', "CREATE TRIGGER waiting_archive_revision AFTER INSERT ON task_archive BEGIN UPDATE task_board SET waiting_revision=hex(randomblob(16)) WHERE state='기다리는 중' AND task_id=NEW.task_id; END"),
    ('trigger', 'waiting_restore_revision', "CREATE TRIGGER waiting_restore_revision AFTER DELETE ON task_archive BEGIN UPDATE task_board SET waiting_revision=hex(randomblob(16)) WHERE state='기다리는 중' AND task_id=OLD.task_id; END"),
    ('table', 'notification_dispatch', "CREATE TABLE notification_dispatch (id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, intended_utc TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('attempting','delivered','unknown')), acknowledged INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0,1)), UNIQUE(task_id,intended_utc))"),
    ('table', 'notification_snoozes', 'CREATE TABLE notification_snoozes (task_id INTEGER PRIMARY KEY REFERENCES tasks(id), due_utc TEXT NOT NULL)'),
    ('trigger', 'clear_snooze_on_task_delete', 'CREATE TRIGGER clear_snooze_on_task_delete AFTER DELETE ON tasks BEGIN DELETE FROM notification_snoozes WHERE task_id=OLD.id; END'),
    ('trigger', 'clear_snooze_on_task_complete', 'CREATE TRIGGER clear_snooze_on_task_complete AFTER UPDATE OF completed_at ON tasks WHEN NEW.completed_at IS NOT NULL BEGIN DELETE FROM notification_snoozes WHERE task_id=NEW.id; END'),
    ('trigger', 'clear_snooze_on_task_archive', 'CREATE TRIGGER clear_snooze_on_task_archive AFTER INSERT ON task_archive BEGIN DELETE FROM notification_snoozes WHERE task_id=NEW.task_id; END'),
    ('table', 'source_document_keys', 'CREATE TABLE source_document_keys(request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id),number TEXT NOT NULL,sender TEXT NOT NULL,issued TEXT NOT NULL)'),
    ('trigger', 'keep_extracted_only', "CREATE TRIGGER keep_extracted_only AFTER UPDATE OF state ON ai_registration_requests WHEN NEW.state IN ('approved','dismissed') AND OLD.state<>NEW.state AND (SELECT value FROM sample_settings WHERE key='source_retention')='extracted' BEGIN DELETE FROM ai_registration_images WHERE request_id=NEW.id; DELETE FROM ai_registration_documents WHERE request_id=NEW.id; UPDATE ai_registration_requests SET input='[원본 미보관 · 추출 결과만 저장]',memo='' WHERE id=NEW.id; END"),
    ('index', 'idx_document_key', 'CREATE INDEX idx_document_key ON source_document_keys(number,sender,issued)'),
    ('trigger', 'clear_document_key', 'CREATE TRIGGER clear_document_key AFTER INSERT ON ai_deleted_sources BEGIN DELETE FROM source_document_keys WHERE request_id=NEW.request_id; END'),
    ('table', 'task_id_floor', 'CREATE TABLE task_id_floor (id INTEGER PRIMARY KEY CHECK (id = 1), floor INTEGER NOT NULL CHECK (floor >= 0))'),
    ('trigger', 'task_id_floor_insert', 'CREATE TRIGGER task_id_floor_insert AFTER INSERT ON tasks BEGIN INSERT INTO task_id_floor(id,floor) VALUES(1,NEW.id) ON CONFLICT(id) DO UPDATE SET floor=MAX(floor,NEW.id); END'),
    ('table', 'habit_proposals', "CREATE TABLE habit_proposals (id INTEGER PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL, interval_days INTEGER NOT NULL CHECK(interval_days IN (1,7)), state TEXT NOT NULL CHECK(state IN ('pending','active','dismissed','stopped')), proposed_utc TEXT NOT NULL, first_local TEXT, CHECK((state IN ('active','stopped'))=(first_local IS NOT NULL)), UNIQUE(title,category,interval_days))"),
    ('table', 'habit_evidence', 'CREATE TABLE habit_evidence (proposal_id INTEGER NOT NULL REFERENCES habit_proposals(id), task_id INTEGER NOT NULL REFERENCES tasks(id), completed_utc TEXT NOT NULL, PRIMARY KEY(proposal_id,task_id))'),
    ('table', 'alert_inbox', _ALERT_INBOX_SQL),
    ('index', 'alert_inbox_state', _ALERT_INBOX_INDEX),
    ('table', 'habit_reminder_occurrences', 'CREATE TABLE habit_reminder_occurrences (proposal_id INTEGER NOT NULL REFERENCES habit_proposals(id), local_day TEXT NOT NULL, task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id), PRIMARY KEY(proposal_id,local_day))'),
)

COLUMNS = {
    'command_batches': ('id', 'request_key', 'question', 'targets', 'mode', 'state', 'fingerprint', 'clarifications', 'summary', 'created_utc'),
    'command_items': ('batch_id', 'operation_id', 'ordinal', 'spec', 'state'),
    'command_receipts': ('batch_id', 'response', 'received_utc'),
    'task_change_versions': ('task_id', 'version'),
    'command_entity_versions': ('entity_kind', 'entity_id', 'version'),
    'change_transactions': ('id', 'batch_id', 'actor', 'occurred_utc', 'undo_of'),
    'change_log': ('transaction_id', 'ordinal', 'entity_kind', 'entity_id', 'instance', 'before_json', 'after_json', 'schema_version'),
    'task_deadline_data': ('task_id', 'source_kind', 'raw_expression', 'source_id', 'source_position', 'estimated_due', 'estimate_status'),
    'task_importance': ('task_id', 'level'),
    'task_memo': ('task_id', 'memo'),
    'task_links': ('task_id', 'links'),
    'tasks': ('id', 'title', 'created_at', 'reminder_at', 'completed_at', 'scheduled_utc'),
    'reminder_checkpoint': ('id', 'through_utc'),
    'missed_reminders': ('id', 'task_id', 'title', 'reminder_utc', 'acknowledged'),
    'task_deadlines': ('task_id', 'due_date'),
    'sample_settings': ('key', 'value'),
    'workspace_settings': ('key', 'value'),
    'attachment_storage_format': ('id', 'version', 'embedded_utc'),
    'attachment_objects': ('sha256', 'size_bytes'),
    'source_attachment_files': ('request_id', 'kind', 'position', 'mode', 'original_name', 'object_sha256',
                                'external_locator', 'expected_sha256', 'discard_after_review'),
    'source_retention_choices': ('request_id', 'discard_text'),
    'history_attachment_files': ('draft_id', 'file_name', 'detail', 'object_sha256', 'external_locator', 'expected_sha256'),
    'recurrence_rules': ('id', 'title', 'first_date', 'interval_days', 'is_active'),
    'recurrence_occurrences': ('rule_id', 'occurrence_date', 'task_id'),
    'ai_registration_requests': ('id', 'input', 'state', 'memo', 'created_utc', 'revision', 'failed'),
    'ai_registration_items': ('request_id', 'position', 'title', 'due_date', 'date_status', 'date_evidence', 'approved'),
    'ai_registration_deadline_details': ('request_id', 'position', 'due_time', 'due_time_evidence',
                                         'condition', 'time_grounded', 'condition_grounded'),
    'ai_registration_categories': ('request_id', 'position', 'category', 'evidence', 'grounded'),
    'ai_registration_images': ('request_id', 'position', 'media_type', 'data'),
    'ai_registration_policy': ('request_id', 'mode', 'applied_utc', 'undone_utc'),
    'ai_registration_auto_tasks': ('request_id', 'position', 'task_id', 'created_utc'),
    'ai_registration_documents': ('request_id', 'position', 'file_name', 'data', 'extracted_text', 'status', 'detail'),
    'ai_registration_receipts': ('request_id', 'revision', 'review_mode', 'response'),
    'source_voice_spans': ('request_id', 'ordinal', 'start_char', 'end_char'),
    'ai_document_suggestions': ('request_id', 'number', 'sender', 'issued', 'evidence'),
    'ai_reference_notices': ('request_id', 'reason'),
    'task_instances': ('task_id', 'instance'),
    'workspace_chat': ('id', 'task_id', 'title', 'original_due', 'question', 'answer', 'action', 'new_due', 'state', 'applied_at', 'instance', 'session'),
    'history_import_drafts': ('id', 'original', 'draft', 'state'),
    'history_import_files': ('draft_id', 'file_name', 'data', 'detail'),
    'task_plan': ('task_id', 'internal_due', 'due_time', 'condition', 'completion_check', 'priority', 'lead_days', 'anchor_task', 'anchor_event'),
    'workspace_cancelled': ('task_id', 'at_utc'),
    'task_board': ('task_id', 'state', 'category', 'recheck_date', 'waiting_prior_state', 'waiting_revision'),
    'waiting_recheck_times': ('task_id', 'revision', 'local_time', 'archived'),
    'task_history': ('id', 'task_id', 'title', 'event', 'at_utc'),
    'annual_observations': ('title', 'category', 'observed', 'anchor'),
    'academic_events': ('name', 'day', 'end_day', 'kind', 'source_url', 'memo', 'origin', 'edited', 'created_utc'),
    'annual_decisions': ('title', 'category', 'year', 'state', 'task_id'),
    'annual_preparations': ('task_id', 'preparation_date'),
    'task_archive': ('task_id', 'archived_utc', 'annual_cancellation'),
    'ai_task_sources': ('task_id', 'request_id'),
    'ai_deleted_sources': ('request_id', 'deleted_utc'),
    'annual_cancellation_checks': ('task_id', 'requested_utc', 'answered_utc', 'answer'),
    'notification_dispatch': ('id', 'task_id', 'intended_utc', 'state', 'acknowledged'),
    'notification_snoozes': ('task_id', 'due_utc'),
    'alert_inbox': ('id', 'task_id', 'kind', 'title', 'detail', 'intended_utc', 'created_utc', 'state',
                    'snooze_until_utc', 'source'),
    'source_document_keys': ('request_id', 'number', 'sender', 'issued'),
    'task_id_floor': ('id', 'floor'),
    'habit_proposals': ('id', 'title', 'category', 'interval_days', 'state', 'proposed_utc', 'first_local'),
    'habit_evidence': ('proposal_id', 'task_id', 'completed_utc'),
    'habit_reminder_occurrences': ('proposal_id', 'local_day', 'task_id'),
}


# Released pre-v7 variants had these tables without the later additive columns.
_ADDITIONS = {
    "tasks": {"scheduled_utc": "TEXT"},
    "ai_registration_requests": {
        "memo": "TEXT NOT NULL DEFAULT ''",
        "created_utc": "TEXT",
        "revision": "INTEGER NOT NULL DEFAULT 0 CHECK(revision >= 0)",
        "failed": "INTEGER NOT NULL DEFAULT 0 CHECK(failed IN (0,1))",
    },
    "ai_registration_items": {
        "due_date": "TEXT",
        "date_status": "INTEGER NOT NULL DEFAULT 0 CHECK(date_status IN (0,1,2,3))",
        "date_evidence": "TEXT",
        "approved": "INTEGER NOT NULL DEFAULT 0 CHECK(approved IN (0,1))",
    },
    "workspace_chat": {"instance": "TEXT"},
    "academic_events": {
        "end_day": "TEXT",
        "kind": "TEXT NOT NULL DEFAULT '기타'",
        "source_url": "TEXT",
        "memo": "TEXT NOT NULL DEFAULT ''",
        "origin": "TEXT NOT NULL DEFAULT 'manual'",
        "edited": "INTEGER NOT NULL DEFAULT 0 CHECK(edited IN (0,1))",
        "created_utc": "TEXT",
    },
    "task_board": {
        "waiting_prior_state": "TEXT CHECK(waiting_prior_state IN ('할 일','하는 중'))",
        "waiting_revision": "TEXT CHECK(length(waiting_revision)=32 AND waiting_revision NOT GLOB '*[^0-9A-F]*')",
    },
}


def workspace_schema_plan(connection):
    """Check existing workspace objects and list supported additive migrations."""
    existing = dict(connection.execute(
        "SELECT name,type FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
    ))
    if existing and existing.get("tasks") != "table":
        raise ValueError("업무 비서 업무 데이터베이스를 선택하세요.")
    if "workspace_settings" in existing and "sample_settings" in existing:
        raise ValueError("업무 DB에 새 설정과 이전 설정이 모두 있습니다.")

    alterations = []
    for table, required in COLUMNS.items():
        if table not in existing:
            continue
        if existing[table] != "table":
            raise ValueError(f"데이터베이스에 올바른 {table} 테이블이 없습니다.")
        columns = {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}
        for column in required:
            if column in columns:
                continue
            definition = _ADDITIONS.get(table, {}).get(column)
            if definition is None:
                raise ValueError(f"데이터베이스에 필요한 열이 없습니다. {table}.{column}")
            alterations.append(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {definition}')

    new_schema = []
    for kind, name, sql in SCHEMA:
        if "workspace_settings" in existing:
            if name == "sample_settings":
                continue
            sql = sql.replace("sample_settings", "workspace_settings")
        if name not in existing:
            new_schema.append(sql)
        elif existing[name] != kind:
            raise ValueError(f"데이터베이스 항목 형식이 올바르지 않습니다. {name}")
    return existing, alterations, new_schema
