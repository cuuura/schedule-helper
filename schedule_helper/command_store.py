"""Durable request binding, approval, and reversible conversation commands."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from . import recurrence_commands as repetition

from .command_intent import workspace_reset_requested
from .waiting import set_recheck_clock
from .workspace_settings import TASK_NOTIFICATION_PREFIX, settings_table, write_setting

RESET_WORKSPACE = "RESET_WORKSPACE"
_CHAT_REMOVED = "앱 안의 대화 기능이 없어져 처리하지 않은 요청입니다. AI 앱에서 다시 요청하세요."
_TASK_TABLES = {"tasks": "id", "task_board": "task_id", "task_deadlines": "task_id", "task_plan": "task_id",
                "task_archive": "task_id", "workspace_cancelled": "task_id", "waiting_recheck_times": "task_id",
                "annual_cancellation_checks": "task_id", "task_deadline_data": "task_id", "task_importance": "task_id",
                "task_academic_anchors": "task_id", "waiting_auto_returns": "task_id", "task_memo": "task_id",
                "task_links": "task_id", "work_habit_task_defaults": "task_id"}
_OPTIONAL_TASK_TABLES = {"waiting_recheck_times", "task_deadline_data", "task_importance", "task_academic_anchors",
                         "waiting_auto_returns", "task_memo", "task_links", "work_habit_task_defaults"}
_TRACKED = {**_TASK_TABLES, "ai_task_sources": "task_id", "recurrence_occurrences": "task_id"}
_RESET_OPERATION = dict(id="reset", action=RESET_WORKSPACE, target=None, depends_on=[], payload={})
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS command_batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT, request_key TEXT NOT NULL UNIQUE, question TEXT NOT NULL,
        targets TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('confirm','auto','risk')),
        state TEXT NOT NULL CHECK(state IN ('pending','review','applied','dismissed','failed','undone')),
        fingerprint TEXT, clarifications TEXT NOT NULL DEFAULT '[]', summary TEXT NOT NULL DEFAULT '',
        created_utc TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS command_items (
        batch_id INTEGER NOT NULL REFERENCES command_batches(id), operation_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL, spec TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('ready','applied','blocked')),
        PRIMARY KEY(batch_id,operation_id), UNIQUE(batch_id,ordinal)
    )""",
    """CREATE TABLE IF NOT EXISTS command_receipts (
        batch_id INTEGER PRIMARY KEY REFERENCES command_batches(id), response TEXT NOT NULL,
        received_utc TEXT NOT NULL, CHECK(length(CAST(response AS BLOB))<=65536)
    )""",
    "CREATE TABLE IF NOT EXISTS task_change_versions(task_id INTEGER PRIMARY KEY, version INTEGER NOT NULL CHECK(version>0))",
    """CREATE TABLE IF NOT EXISTS change_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id INTEGER REFERENCES command_batches(id),
        actor TEXT NOT NULL, occurred_utc TEXT NOT NULL, undo_of INTEGER UNIQUE REFERENCES change_transactions(id)
    )""",
    """CREATE TABLE IF NOT EXISTS change_log (
        transaction_id INTEGER NOT NULL REFERENCES change_transactions(id), ordinal INTEGER NOT NULL,
        entity_kind TEXT NOT NULL, entity_id INTEGER NOT NULL, instance TEXT,
        before_json TEXT, after_json TEXT, schema_version INTEGER NOT NULL DEFAULT 1 CHECK(schema_version=1),
        PRIMARY KEY(transaction_id,ordinal)
    )""",
)
_ENTITY_VERSION_SCHEMA = """CREATE TABLE IF NOT EXISTS command_entity_versions(
    entity_kind TEXT NOT NULL, entity_id INTEGER NOT NULL, version INTEGER NOT NULL CHECK(version>0),
    PRIMARY KEY(entity_kind,entity_id))"""


class WorkspaceResetStale(ValueError):
    def __init__(self):
        super().__init__("업무 데이터나 설정이 변경되었습니다. 초기화를 다시 요청하세요.")


class WorkspaceResetBackupError(ValueError):
    def __init__(self):
        super().__init__("초기화 전 복원 사본을 만들거나 검증하지 못했습니다. 업무 데이터는 유지됩니다.")


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _ensure(db):
    if not _exists(db, "command_batches"):
        for statement in _SCHEMA:
            db.execute(statement)
    setting_table = settings_table(db)
    for event, rows in (("INSERT", ("NEW",)), ("UPDATE", ("OLD", "NEW")), ("DELETE", ("OLD",))):
        references = " UNION ".join(f"SELECT {row}.key" for row in rows)
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS command_version_task_notifications_{event.lower()}
            AFTER {event} ON {setting_table} BEGIN
                INSERT INTO task_change_versions(task_id,version)
                    SELECT task_id,1 FROM ({references}) AS setting
                    JOIN task_instances ti ON ti.task_id=CAST(substr(setting.key,{len(TASK_NOTIFICATION_PREFIX) + 1}) AS INTEGER)
                    WHERE setting.key='{TASK_NOTIFICATION_PREFIX}' || CAST(ti.task_id AS TEXT)
                ON CONFLICT(task_id) DO UPDATE SET version=version+1;
            END""")
    if _exists(db, "work_categories"):
        db.execute(_ENTITY_VERSION_SCHEMA)
        for event, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS command_version_category_{event.lower()}
                AFTER {event} ON work_categories BEGIN
                    INSERT INTO command_entity_versions VALUES ('category',{row}.id,1)
                    ON CONFLICT(entity_kind,entity_id) DO UPDATE SET version=version+1;
                END""")
    for table, key in _TRACKED.items():
        if table in _OPTIONAL_TASK_TABLES and not _exists(db, table):
            continue
        for event, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS command_version_{table}_{event.lower()}
                AFTER {event} ON {table} BEGIN
                    INSERT INTO task_change_versions(task_id,version) VALUES ({row}.{key},1)
                    ON CONFLICT(task_id) DO UPDATE SET version=version+1;
                END""")


def _snapshot(db, task_id):
    row = db.execute("SELECT instance FROM task_instances WHERE task_id=?", (task_id,)).fetchone()
    if not row:
        return None
    version = db.execute("SELECT version FROM task_change_versions WHERE task_id=?", (task_id,)).fetchone()
    state = {}
    for table, field in _TASK_TABLES.items():
        record = None if table in _OPTIONAL_TASK_TABLES and not _exists(db, table) else db.execute(
            f"SELECT * FROM {table} WHERE {field}=?", (task_id,),
        ).fetchone()
        if table not in _OPTIONAL_TASK_TABLES - {"waiting_recheck_times"} or record is not None:
            state[table] = dict(record) if record is not None else None
            if table == "task_deadline_data":
                state[table]["raw_expression"] = None
    override = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?",
                          (TASK_NOTIFICATION_PREFIX + str(task_id),)).fetchone()
    state["notification_override"] = override[0] if override is not None else None
    return dict(instance=row[0], version=version[0] if version else 0, state=state)


def _matches_snapshot(kind, actual, expected):
    if kind == "task" and actual and expected:
        state = actual["state"].copy()
        for key in ("notification_override", "work_habit_task_defaults"):  # keys older change logs never recorded
            if key not in expected["state"]:
                state.pop(key, None)
        actual = {**actual, "state": state}
    return actual == expected


def _title(snapshot):
    return snapshot["state"]["tasks"]["title"]


def task_change_before(db, task_id):
    _ensure(db)
    return _snapshot(db, task_id)


def record_task_change(db, task_id, before, actor):
    after = _snapshot(db, task_id)
    if after is None or (before and before["state"] == after["state"]):
        return None
    transaction = db.execute("INSERT INTO change_transactions(actor,occurred_utc) VALUES (?,?)",
                             (actor, _stamp())).lastrowid
    db.execute("INSERT INTO change_log VALUES (?,0,'task',?,?,?,?,1)",
               (transaction, task_id, after["instance"], _json(before), _json(after)))
    return transaction


def category_change_before(db, category_id):
    _ensure(db)
    return _entity_snapshot(db, "category", category_id)


def record_category_change(db, category_id, before, actor):
    """Log one category row change (created, renamed, reordered, archived, deleted) so a batch can undo it."""
    _ensure(db)
    after = _entity_snapshot(db, "category", category_id)
    if before == after:
        return None
    transaction = db.execute("INSERT INTO change_transactions(actor,occurred_utc) VALUES (?,?)",
                             (actor, _stamp())).lastrowid
    db.execute("INSERT INTO change_log VALUES (?,0,'category',?,NULL,?,?,1)",
               (transaction, category_id, _json(before), _json(after)))
    return transaction


def habit_change_before(db, habit_id):
    _ensure(db)
    return _entity_snapshot(db, "habit", habit_id)


def record_habit_change(db, habit_id, before, actor):
    """Log one work-habit row change (created, edited, stopped) so a batch can undo it."""
    _ensure(db)
    after = _entity_snapshot(db, "habit", habit_id)
    if before == after:
        return None
    transaction = db.execute("INSERT INTO change_transactions(actor,occurred_utc) VALUES (?,?)",
                             (actor, _stamp())).lastrowid
    db.execute("INSERT INTO change_log VALUES (?,0,'habit',?,NULL,?,?,1)",
               (transaction, habit_id, _json(before), _json(after)))
    return transaction


def academic_change_before(db, event_id):
    _ensure(db)
    return _entity_snapshot(db, "academic_event", event_id)


def record_academic_change(db, event_id, before, actor):
    """Log one academic event change (added, edited, moved, deleted) so a batch can undo it."""
    _ensure(db)
    after = _entity_snapshot(db, "academic_event", event_id)
    if before == after:
        return None
    transaction = db.execute("INSERT INTO change_transactions(actor,occurred_utc) VALUES (?,?)",
                             (actor, _stamp())).lastrowid
    db.execute("INSERT INTO change_log VALUES (?,0,'academic_event',?,NULL,?,?,1)",
               (transaction, event_id, _json(before), _json(after)))
    return transaction


def _deadline(snapshot):
    state = snapshot["state"]
    return ((state["task_deadlines"] or {}).get("due_date"), (state["task_plan"] or {}).get("due_time"))


def _caption(day, clock):
    return f"{day} {clock}" if day and clock else f"{day} (시각 미지정)" if day else "없음"


def _status(snapshot):
    state = snapshot["state"]
    if state["workspace_cancelled"] or (state["task_archive"] or {}).get("annual_cancellation"):
        return "취소"
    if state["task_archive"]:
        return "보관"
    if state["tasks"]["completed_at"]:
        return "끝남"
    return (state["task_board"] or {}).get("state", "할 일")


def _plain(value):
    return "".join(re.findall(r"[\w]+", value.casefold()))


def _entity_snapshot(db, kind, identifier):
    if kind == "task":
        return _snapshot(db, identifier)
    if kind == "category":
        row = db.execute("SELECT * FROM work_categories WHERE id=?", (identifier,)).fetchone()
        if row is None:
            return None
        version = db.execute("SELECT version FROM command_entity_versions WHERE entity_kind='category' AND entity_id=?",
                             (identifier,)).fetchone()
        tables = {"task_board": "task_id", "annual_observations": "json_array(title,observed)",
                  "annual_decisions": "json_array(title,year)",
                  "habit_proposals": "id", "ai_registration_categories": "request_id || ':' || position"}
        references = {table: [r[0] for r in db.execute(
            f"SELECT {key} FROM {table} WHERE category=? ORDER BY 1", (row["name"],))]
            for table, key in tables.items() if _exists(db, table)}
        references["work_habits"] = [r[0] for r in db.execute(
            "SELECT id FROM work_habits WHERE category_id=? ORDER BY id", (identifier,))]
        notification = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?",
                                  ("notification_category:" + row["name"],)).fetchone()
        return dict(values=dict(row), version=version[0] if version else 0, references=references,
                    notification=notification[0] if notification else None)
    if kind == "habit":
        row = db.execute("SELECT * FROM work_habits WHERE id=?", (identifier,)).fetchone()
        return dict(row) if row else None
    if kind == "repeat":
        return repetition.snapshot(db, identifier)
    if kind == "academic_event":
        from . import academic_events

        return academic_events.snapshot(db, identifier)
    if kind == "annual_observation":
        from . import annual_changes

        return annual_changes.snapshot(db, identifier)
    raise ValueError("업무 변경 기록의 종류를 확인하세요.")


class CommandService:
    def __init__(self, store):
        self.store = store

    def _batch(self, db, identifier):
        return db.execute("SELECT * FROM command_batches WHERE id=?", (identifier,)).fetchone()

    def _items(self, db, identifier, state="ready"):
        return [json.loads(row[0]) for row in db.execute(
            "SELECT spec FROM command_items WHERE batch_id=? AND state=? ORDER BY ordinal", (identifier, state),
        )]

    def resume(self):
        """Close what the removed chat left half done: only the data reset still waits for a confirmation."""
        db = self.store._connection
        if not _exists(db, "command_batches"):
            return
        db.execute("""UPDATE command_batches SET state='dismissed',summary=?,fingerprint=NULL
            WHERE state IN ('review','pending') AND json_type(targets,'$._reset') IS NULL""", (_CHAT_REMOVED,))

    @staticmethod
    def _deletion_fingerprint(request, targets, command):
        return sha256(_json(dict(request=request, targets=targets, command=command)).encode()).hexdigest()

    def _reset_scope(self, db, identifier):
        from . import workspace_reset

        return dict(_reset=workspace_reset.examine(db, batch_id=identifier))

    def _reset_summary(self, snapshot):
        counts = snapshot["counts"]
        return (f"작업공간 · {snapshot['workspace']}\n"
                f"업무 {counts['tasks']}건 · 원본 자료 {counts['sources']}건 · 보관 첨부 {counts['attachments']}건\n"
                f"업무일지 {counts['history_imports']}건 · 학사 일정 {counts['academic_events']}건 · "
                f"연간 관측 {counts['annual_records']}건 · 반복 규칙 {counts['recurrences']}건 · 업무 습관 {counts['habits']}건\n"
                "업무, 미처리 자료, 앱 안의 원본 사본, 업무 이력과 대화, 업무 묶음, 업무 알림, 업무일지, 학사 일정, "
                "연간 관측과 기록, 반복 업무와 회차, 직접 등록하거나 학습한 업무 습관을 초기화합니다.\n"
                "사용자 설정·업무 구분·브리핑 알림·기존 백업·연결 경로의 원래 파일을 유지합니다.\n"
                "검증된 복원 사본을 만든 뒤 초기화합니다. 앱에서 실행 취소할 수 없습니다.\n"
                f"복원 사본 저장 폴더 · {self.reset_backup_directory()}\n"
                "자동 백업에는 최대 30일 남습니다. 정리가 지연될 수 있으며 직접 저장한 백업은 별도로 남습니다.")

    def request_workspace_reset(self, question="업무 데이터 초기화"):
        """Open one local, explicitly approved work-data reset. This uses no AI provider."""
        if not workspace_reset_requested(question):
            raise ValueError("업무 데이터 초기화만 별도로 요청하세요.")
        with self.store._write() as db:
            _ensure(db)
            previous = db.execute("""SELECT id,targets,fingerprint,request_key FROM command_batches WHERE state='review'
                AND json_type(targets,'$._reset') IS NOT NULL ORDER BY id DESC LIMIT 1""").fetchone()
            if previous is not None:
                scope = self._reset_scope(db, previous["id"])
                if (json.loads(previous["targets"]) == scope and
                        previous["fingerprint"] == self._deletion_fingerprint(previous["request_key"], scope, _RESET_OPERATION)):
                    return self.review(previous["id"])
                db.execute("UPDATE command_batches SET state='dismissed' WHERE id=?", (previous["id"],))
            request_key = uuid4().hex
            identifier = db.execute("""INSERT INTO command_batches(request_key,question,targets,mode,state,created_utc)
                VALUES (?,?,'{}',?,'pending',?)""", (request_key, question.strip(), "confirm", _stamp())).lastrowid
            scope = self._reset_scope(db, identifier)
            summary = self._reset_summary(scope["_reset"])
            fingerprint = self._deletion_fingerprint(request_key, scope, _RESET_OPERATION)
            db.execute("INSERT INTO command_items VALUES (?,?,0,?,'ready')", (identifier, _RESET_OPERATION["id"], _json(_RESET_OPERATION)))
            db.execute("UPDATE command_batches SET state='review',targets=?,summary=?,fingerprint=? WHERE id=?",
                       (_json(scope), summary, fingerprint, identifier))
        return self.review(identifier)

    def reset_backup_path(self, identifier):
        if not _exists(self.store._connection, "command_batches"):
            return None
        row = self._batch(self.store._connection, identifier)
        path = json.loads(row["targets"]).get("reset_backup") if row and row["state"] == "applied" else None
        return Path(path) if path else None

    def reset_backup_directory(self):
        from .planning import PlanningStore

        return PlanningStore(self.store).backup_directory

    def reset_cleanup_pending(self):
        from .workspace_reset import cleanup_pending

        return cleanup_pending(self.store)

    def retry_reset_cleanup(self):
        from .workspace_reset import collect_pending

        return collect_pending(self.store)

    def review(self, identifier):
        if not _exists(self.store._connection, "command_batches"):
            return None
        row = self._batch(self.store._connection, identifier)
        if row is None or row["state"] != "review":
            return None
        targets = json.loads(row["targets"])
        reset = "_reset" in targets
        return dict(row, permanent=reset or "_deletion" in targets, reset=reset)

    def pending(self):
        if not _exists(self.store._connection, "command_batches"):
            return []
        return [dict(row) for row in self.store._connection.execute(
            "SELECT id,COALESCE(json_extract(targets,'$._deletion.label'),question) AS question,summary,"
            "(json_type(targets,'$._deletion') IS NOT NULL OR json_type(targets,'$._reset') IS NOT NULL) AS permanent,"
            "json_type(targets,'$._reset') IS NOT NULL AS reset "
            "FROM command_batches WHERE state='review' ORDER BY id DESC",
        )]

    def last_applied(self):
        """The newest applied batch that can still be undone (an AI app's change recorded through the MCP server)."""
        if not _exists(self.store._connection, "command_batches"):
            return None
        row = self.store._connection.execute("""SELECT b.id,b.summary FROM command_batches b WHERE b.state='applied'
            AND EXISTS(SELECT 1 FROM change_transactions t WHERE t.batch_id=b.id AND t.undo_of IS NULL)
            ORDER BY b.id DESC LIMIT 1""").fetchone()
        return dict(row) if row else None

    def dismiss(self, identifier, *, failed=False):
        return self.store._connection.execute("UPDATE command_batches SET state=? WHERE id=? AND state IN ('review','pending')",
                                              ("failed" if failed else "dismissed", identifier)).rowcount == 1

    def apply(self, identifier, fingerprint, *, permanent=False, skip_recovery_copy=False):
        """Approve a pending data reset. Chat commands and chat-driven deletions no longer exist."""
        review = self.review(identifier)
        if review is None:
            return 0
        if permanent is True and review["reset"]:
            return self._apply_workspace_reset(identifier, fingerprint, skip_recovery_copy=skip_recovery_copy is True)
        raise ValueError("업무 데이터 초기화 확인 창에서 승인하세요.")

    def _apply_workspace_reset(self, identifier, fingerprint, *, skip_recovery_copy=False):
        from . import attachments, workspace_reset
        from .workspace_reset_backup import create_reset_backup

        with attachments.storage_lock(self.store.path), self.store._write() as db:
            row = self._batch(db, identifier)
            if row is None or row["state"] != "review":
                return 0
            targets = json.loads(row["targets"])
            if ("_reset" not in targets or not workspace_reset_requested(row["question"]) or
                    not fingerprint or row["fingerprint"] != fingerprint or
                    self._items(db, identifier) != [_RESET_OPERATION] or
                    self._deletion_fingerprint(row["request_key"], targets, _RESET_OPERATION) != fingerprint or
                    self._reset_scope(db, identifier) != targets):
                raise WorkspaceResetStale()
            backup = None
            if not skip_recovery_copy:  # the user asked twice to reset without a recovery copy
                try:
                    backup = create_reset_backup(self.store, storage_locked=True)
                except (OSError, ValueError, sqlite3.Error) as error:
                    raise WorkspaceResetBackupError() from error
            workspace_reset.clear(db, targets["_reset"], batch_id=identifier)
            db.execute("""UPDATE command_batches SET state='applied',question='업무 데이터 초기화',targets=?,
                summary='업무 데이터를 초기화했습니다.',fingerprint=NULL,clarifications='[]' WHERE id=?""",
                (_json(dict(reset_backup=str(backup) if backup else None)), identifier))
        self.retry_reset_cleanup()
        return 1

    def undo(self, identifier):
        with self.store._write() as db:
            batch = self._batch(db, identifier)
            if not batch or batch["state"] != "applied":
                return 0
            rows = list(db.execute("""SELECT l.*,t.id AS txn FROM change_log l JOIN change_transactions t ON t.id=l.transaction_id
                WHERE t.batch_id=? AND t.undo_of IS NULL ORDER BY t.id DESC,l.ordinal DESC""", (identifier,)))
            _reverse_rows(db, rows, identifier)
            db.execute("UPDATE command_batches SET state='undone' WHERE id=?", (identifier,))
            return len(self._items(db, identifier, "applied"))

    def task_change_history(self, term="", *, limit=100):
        db = self.store._connection
        if not _exists(db, "change_log"):
            return []
        rows = db.execute("""SELECT t.id,t.actor,t.occurred_utc,l.entity_id,l.before_json,l.after_json,b.summary,
                (t.undo_of IS NOT NULL OR EXISTS(SELECT 1 FROM change_transactions u WHERE u.undo_of=t.id)) AS closed
            FROM change_transactions t JOIN change_log l ON l.transaction_id=t.id
            LEFT JOIN command_batches b ON b.id=t.batch_id WHERE l.entity_kind='task'
            ORDER BY t.id DESC,l.ordinal LIMIT ?""", (limit,))
        results = []
        for row in rows:
            before, after = json.loads(row["before_json"]), json.loads(row["after_json"])
            title = _title(after or before)
            if term and _plain(term) not in _plain(title):
                continue
            event = row["summary"] or _describe_task_change(before, after)
            restorable = not row["closed"] and _matches_current(db, "task", row["entity_id"], row["id"], after)
            results.append(dict(transaction=row["id"], task_id=row["entity_id"], title=title, actor=row["actor"],
                                at_utc=row["occurred_utc"], event=event, closed=bool(row["closed"]),
                                restorable=restorable,
                                reason="" if restorable or row["closed"] else NOT_RESTORABLE))
        return results

    def recent_task_change(self, task_id):
        return next((row for row in self.task_change_history(limit=20)
                     if row["task_id"] == task_id and not row["closed"]), None)

    def restore_transaction(self, transaction):
        db = self.store._connection
        if not _exists(db, "change_transactions"):
            return 0
        item = db.execute("SELECT batch_id FROM change_transactions WHERE id=?", (transaction,)).fetchone()
        if item and item["batch_id"] is not None:
            return self.undo(item["batch_id"])
        with self.store._write() as db:
            rows = list(db.execute("""SELECT l.*,t.id AS txn FROM change_log l JOIN change_transactions t ON t.id=l.transaction_id
                WHERE t.id=? AND t.undo_of IS NULL AND t.batch_id IS NULL
                AND NOT EXISTS(SELECT 1 FROM change_transactions u WHERE u.undo_of=t.id)
                ORDER BY l.ordinal DESC""", (transaction,)))
            if rows:
                _reverse_rows(db, rows, None)
            return len(rows)


def _recheck(snapshot):
    state = snapshot["state"]
    board = state["task_board"] or {}
    if board.get("state") != "기다리는 중" or not board.get("recheck_date"):
        return None
    clock = (state.get("waiting_recheck_times") or {}).get("local_time")
    return f"{board['recheck_date']} {clock}" if clock else board["recheck_date"]


def _wait_mode(snapshot):
    state = snapshot["state"]
    board = state["task_board"] or {}
    if board.get("state") != "기다리는 중":
        return None
    auto = state.get("waiting_auto_returns")
    return "지정 시각까지 대기(자동 복귀)" if auto and auto.get("revision") == board.get("waiting_revision") else "회신·결재 대기"


def _plan_changes(before, after):
    """History lines for importance, lead days, recheck and wait mode, which the snapshots already hold."""
    from .task_semantics import IMPORTANCE_LABELS

    lines = []
    levels = [(snapshot["state"].get("task_importance") or {}).get(
        "level", (snapshot["state"]["task_plan"] or {}).get("priority", 0)) for snapshot in (before, after)]
    if levels[0] != levels[1]:
        lines.append(f"중요도 {IMPORTANCE_LABELS[levels[0]]} → {IMPORTANCE_LABELS[levels[1]]}")
    lead = [(snapshot["state"]["task_plan"] or {}).get("lead_days", 0) for snapshot in (before, after)]
    if lead[0] != lead[1]:
        lines.append(f"권장 착수 {lead[0]}근무일 전 → {lead[1]}근무일 전")
    old, new = ((snapshot["state"].get("task_memo") or {}).get("memo") for snapshot in (before, after))
    if old != new:
        lines.append("메모 " + ("추가" if not old else "삭제" if not new else "변경"))
    old, new = ((snapshot["state"].get("task_links") or {}).get("links") for snapshot in (before, after))
    if old != new:
        lines.append("링크 " + ("추가" if not old else "삭제" if not new else "변경"))
    old, new = _recheck(before), _recheck(after)
    if old != new:
        lines.append(f"재확인 {old or '없음'} → {new or '없음'}")
    old, new = _wait_mode(before), _wait_mode(after)
    if old != new and (old or new):
        lines.append(f"대기 방식 {old or '없음'} → {new or '없음'}")
    return lines


def _describe_task_change(before, after):
    if before is None:
        return "업무 등록"
    if after is None:
        return "업무 등록 되돌림"
    old, new = _status(before), _status(after)
    lines = [f"상태 {old} → {new}"] if old != new else []
    if _deadline(before) != _deadline(after):
        lines.append(f"마감 {_caption(*_deadline(before))} → {_caption(*_deadline(after))}")
    if _title(before) != _title(after):
        lines.append(f"업무명 {_title(before)} → {_title(after)}")
    for label, table, field in (("구분", "task_board", "category"), ("알림", "tasks", "reminder_at")):
        old = (before["state"][table] or {}).get(field)
        new = (after["state"][table] or {}).get(field)
        if (old or None) != (new or None):  # None and '' both mean 없음
            lines.append(f"{label} {old or '없음'} → {new or '없음'}")
    lines.extend(_plan_changes(before, after))
    old, new = (snapshot["state"].get("notification_override") for snapshot in (before, after))
    if old != new:
        from .desktop_timing import MODE_LABELS

        labels = {None: "상속", **{str(i): label for i, label in enumerate(MODE_LABELS)}}
        lines.append(f"업무별 알림 강도 {labels.get(old, '상속')} → {labels.get(new, '상속')}")
    return " · ".join(lines) or "업무 상세 변경"


NOT_RESTORABLE = "이후 변경이 있어 되돌릴 수 없습니다. 더 최근 변경을 먼저 되돌리세요."


def _matches_current(db, kind, entity_id, transaction, after):
    """The entity still looks as this change left it; versions are ignored once later logged changes were all undone."""
    actual = _entity_snapshot(db, kind, entity_id)
    if _matches_snapshot(kind, actual, after):
        return True
    if kind not in ("task", "habit") or not actual or not after or db.execute(
            """SELECT 1 FROM change_log l JOIN change_transactions t ON t.id=l.transaction_id
            WHERE l.entity_kind=? AND l.entity_id=? AND t.id>? AND t.undo_of IS NULL
            AND NOT EXISTS(SELECT 1 FROM change_transactions u WHERE u.undo_of=t.id) LIMIT 1""",
            (kind, entity_id, transaction)).fetchone():
        return False
    counter = "revision" if kind == "habit" else "version"
    return _matches_snapshot(kind, {**actual, counter: after[counter]}, after)


def _reverse_rows(db, rows, batch):
    if not rows or any(not _matches_current(db, row["entity_kind"], row["entity_id"], row["txn"],
                                             json.loads(row["after_json"])) for row in rows):
        raise ValueError("이후 변경이 있거나 되돌릴 수 있는 기록이 없습니다.")
    for row in rows:
        _restore_entity(db, row["entity_kind"], row["entity_id"], json.loads(row["before_json"]), json.loads(row["after_json"]))
    for transaction in {row["txn"] for row in rows}:
        reversal = db.execute("INSERT INTO change_transactions(batch_id,actor,occurred_utc,undo_of) VALUES (?,'undo',?,?)",
                             (batch, _stamp(), transaction)).lastrowid
        for row in rows:
            if row["txn"] == transaction:
                kind, key = row["entity_kind"], row["entity_id"]
                db.execute("INSERT INTO change_log VALUES (?,?,?,?,?,?,?,1)", (reversal, row["ordinal"], kind,
                           key, row["instance"], row["after_json"], _json(_entity_snapshot(db, kind, key))))


def _restore_entity(db, kind, key, before, after):
    if kind == "task":
        if before is None:
            if db.execute("SELECT 1 FROM task_plan WHERE anchor_task=? LIMIT 1", (key,)).fetchone():
                raise ValueError("다른 업무가 이 업무를 기준으로 사용하고 있어 등록을 되돌릴 수 없습니다.")
            db.execute("DELETE FROM annual_cancellation_checks WHERE task_id=?", (key,))
            db.execute("DELETE FROM workspace_cancelled WHERE task_id=?", (key,))
            db.execute("DELETE FROM task_archive WHERE task_id=?", (key,))
            db.execute("DELETE FROM task_deadlines WHERE task_id=?", (key,))
            db.execute("DELETE FROM ai_task_sources WHERE task_id=?", (key,))  # a registration that was linked to its source text
            if _exists(db, "task_academic_anchors"):  # a preparation task registered against a 학사 일정
                db.execute("DELETE FROM task_academic_anchors WHERE task_id=?", (key,))
            db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", (f"academic_edge:{key}",))
            db.execute("DELETE FROM tasks WHERE id=?", (key,))
            # Undoing a registration means the task was never registered: no record of it stays (AR-08).
            db.execute("DELETE FROM task_history WHERE task_id=?", (key,))
        else:
            original, current = before["state"].copy(), after["state"].copy()
            old = original.pop("notification_override", None)
            new = current.pop("notification_override", None)
            if original != current:
                _restore(db, key, original)
            if old != new:
                write_setting(db, TASK_NOTIFICATION_PREFIX + str(key), old)
    elif kind == "category":
        if before is None:
            if any(after["references"].values()) or after["notification"] is not None:
                raise ValueError("현재 업무가 사용하는 구분을 되돌릴 수 없습니다.")
            db.execute("DELETE FROM work_categories WHERE id=?", (key,))
        else:
            from .workspace_metadata import restore_category_in_transaction

            restore_category_in_transaction(db, key, before)
    elif kind == "habit":
        from .workspace_metadata import restore_habit_in_transaction

        # the revision counter keeps rising through earlier undos; "still as this change left it" was checked by the caller
        current = db.execute("SELECT revision FROM work_habits WHERE id=?", (key,)).fetchone()
        restore_habit_in_transaction(db, key, before, current[0] if current else after["revision"])
    elif kind == "repeat":
        repetition.restore(db, key, before, after)
    elif kind == "academic_event":
        from . import academic_events

        academic_events.restore(db, key, before, after)
    elif kind == "annual_observation":
        from . import annual_changes

        annual_changes.restore(db, key, before, after)


def _restore(db, task_id, state):
    row = state["tasks"]
    db.execute("UPDATE tasks SET title=?,reminder_at=?,completed_at=?,scheduled_utc=? WHERE id=?",
               (row["title"], row["reminder_at"], row["completed_at"], row["scheduled_utc"], task_id))
    if state["annual_cancellation_checks"] is None:
        db.execute("DELETE FROM annual_cancellation_checks WHERE task_id=?", (task_id,))
    for table in ("task_archive", "workspace_cancelled", "task_board", "task_deadlines", "task_plan",
                  "annual_cancellation_checks", "task_deadline_data", "task_importance", "task_academic_anchors",
                  "waiting_auto_returns", "task_memo", "task_links", "work_habit_task_defaults"):
        if table in _OPTIONAL_TASK_TABLES and not _exists(db, table):
            continue
        record = state.get(table)
        if not record:
            db.execute(f"DELETE FROM {table} WHERE task_id=?", (task_id,))
            continue
        if table == "task_deadline_data" and record["source_id"] is not None and record["source_position"] is None:
            record = {**record, "raw_expression": None}  # a manual registration from a source text keeps no proposal row
        elif table == "task_deadline_data" and record["source_id"] is not None:
            source = db.execute("""SELECT i.date_evidence FROM ai_registration_items i
                WHERE i.request_id=? AND i.position=? AND NOT EXISTS (
                    SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=i.request_id)""",
                (record["source_id"], record["source_position"])).fetchone()
            if source is None:
                raise ValueError("이 변경의 연결 원본을 읽을 수 없습니다.")
            record = {**record, "raw_expression": source[0]}
        columns = {entry[1] for entry in db.execute(f"PRAGMA table_info({table})")}
        if set(record) != columns or record["task_id"] != task_id or any(not re.fullmatch(r"[a-z_][a-z0-9_]*", col) for col in columns):
            raise ValueError("현재 저장 형식과 호환되지 않는 변경 기록입니다.")
        fields = tuple(record)
        names = ",".join(fields)
        placeholders = ",".join("?" for _ in fields)
        current = db.execute(f"SELECT * FROM {table} WHERE task_id=?", (task_id,)).fetchone()
        if current is None:
            db.execute(f"INSERT INTO {table} ({names}) VALUES ({placeholders})", tuple(record[field] for field in fields))
        elif dict(current) != record:
            mutable = tuple(field for field in fields if field != "task_id")
            assignments = ",".join(f"{field}=?" for field in mutable)
            db.execute(f"UPDATE {table} SET {assignments} WHERE task_id=?",
                       (*[record[field] for field in mutable], task_id))
    timed = state.get("waiting_recheck_times")
    set_recheck_clock(db, task_id, timed["local_time"] if timed else None)


# ---- sources attached to a live task (task detail 원본·근거 tab). Each change leaves a task_history line, like other edits.
def _source_event(db, task_id, event):
    db.execute("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
               (event, _stamp(), task_id))


def _source_label(db, source_id):
    row = db.execute("SELECT number FROM source_document_keys WHERE request_id=?", (source_id,)).fetchone() \
        if _exists(db, "source_document_keys") else None
    return row[0] if row and row[0] else f"자료 {source_id}"


def open_inbox_sources(store):
    """Inbox items a task can take as its source: unprocessed or excluded, without proposals still waiting for review."""
    return [row for row in store.sources(include_dismissed=True) if not row["proposal_count"]]


def attach_source(store, task_id, *, source_id=None, text="", images=(), documents=(), attachment_paths=None):
    """Link an inbox item (``source_id``) or a new source made from ``text``/files to the task; returns the source id."""
    from .operations import link_source

    if source_id is None:
        source_id = store.create_source(text, images, documents=documents, attachment_paths=attachment_paths)
        created = True
    else:
        created = False
    try:
        with store._write() as db:
            row = db.execute("SELECT state FROM ai_registration_requests r WHERE id=? AND NOT EXISTS "
                             "(SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id)", (source_id,)).fetchone()
            if row is None:
                raise ValueError("입력함 항목을 찾을 수 없습니다.")
            if row[0] == "dismissed":
                db.execute("UPDATE ai_registration_requests SET state='pending',failed=0 WHERE id=?", (source_id,))
            if store._proposals(db, source_id):
                raise ValueError("검토할 제안이 남은 항목은 입력함에서 연결하세요.")
        link_source(store, source_id, task_id, None)
        with store._write() as db:
            _source_event(db, task_id, f"원본 연결 · {_source_label(db, source_id)}")
    except Exception:
        if created:
            store.dismiss_source(source_id)  # the new source never reached the task: keep it in the inbox, not lost
        raise
    return source_id


def unlink_source(store, task_id, source_id):
    """Detach a source from the task. A source no other task uses goes back to the inbox as an open item (nothing is deleted)."""
    with store._write() as db:
        if not db.execute("SELECT 1 FROM ai_task_sources WHERE task_id=? AND request_id=?", (task_id, source_id)).fetchone():
            raise ValueError("이미 연결이 해제된 원본입니다.")
        label = _source_label(db, source_id)
        db.execute("DELETE FROM ai_task_sources WHERE task_id=? AND request_id=?", (task_id, source_id))
        shared = db.execute("SELECT 1 FROM ai_task_sources WHERE request_id=?", (source_id,)).fetchone() is not None
        if not shared:
            db.execute("UPDATE ai_registration_requests SET state='pending',failed=0 WHERE id=? AND state='approved'",
                       (source_id,))
        _source_event(db, task_id, f"원본 연결 해제 · {label}" + ("" if shared else " (입력함으로 되돌림)"))
    return not shared


def update_source_text(store, source_id, text):
    """Replace the text of a source (linked or not); attachments stay. History is written for every task that uses it."""
    from .desktop_store import MAX_SOURCE_TEXT, _bounded

    text = _bounded(text, MAX_SOURCE_TEXT, "원문")
    with store._write() as db:
        row = db.execute("""SELECT input,(SELECT COUNT(*) FROM ai_registration_images WHERE request_id=r.id),
                (SELECT COUNT(*) FROM ai_registration_documents WHERE request_id=r.id)
            FROM ai_registration_requests r WHERE id=? AND NOT EXISTS
                (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id)""", (source_id,)).fetchone()
        if row is None:
            raise ValueError("원본을 찾을 수 없습니다.")
        if not text.strip() and not row[1] and not row[2]:
            raise ValueError("원문을 비울 수 없습니다. 연결을 해제하세요.")
        if text == row[0]:
            return False
        db.execute("UPDATE ai_registration_requests SET input=?,revision=revision+1 WHERE id=?", (text, source_id))
        label = _source_label(db, source_id)
        for (task_id,) in db.execute("SELECT task_id FROM ai_task_sources WHERE request_id=?", (source_id,)).fetchall():
            _source_event(db, task_id, f"원본 글 수정 · {label}")
    return True
