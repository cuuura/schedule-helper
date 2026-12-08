"""The desktop SQLite store, sharing the C# v0.7.1 on-disk format."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import tempfile
import unicodedata
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator, Mapping

from ._desktop_schema import (
    DEADLINE_DETAILS_PURGE, DEADLINE_DETAILS_SCHEMA, DROPPED_NOTICE_SCHEMA, PROPOSAL_CATEGORIES_PURGE,
    PROPOSAL_CATEGORIES_SCHEMA, workspace_schema_plan,
)
from .deadline_evidence import date_grounded, ground_details, normalize_details, omitted_deadline_cue, requires_date_confirmation
from .task_chat import TaskChatStore
from .workspace_settings import TASK_NOTIFICATION_PREFIX, settings_table, write_setting
from . import attachments
from .workspace_metadata import (
    SEED_CATEGORIES, WorkspaceMetadata, attach_work_group, ensure_workspace_metadata, group_proposal_fields,
    has_workspace_metadata, save_habit_request, store_group_proposals, store_habit_defaults,
)
from .habit_learning import has_habit_learning
from .task_recommendations import (
    adopt_schedule, normalize_schedule, read_proposal_schedules, source_reference_day, store_proposal_schedules,
)
from .waiting import close_waiting, waiting_join
from . import voice_transcripts

MAX_IMAGES = 5
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_DOCUMENTS = 4
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_SOURCE_TEXT = 8_000
MAX_MEMO = 2_000
MAX_RECEIPT_BYTES = 64 * 1024
MAX_AI_CATEGORIES = 32

_STATUS = {"할 일", "하는 중", "기다리는 중"}
_COMPLETE = "끝남"
_WAITING = "기다리는 중"
_DATE_STATUS = ("none", "explicit", "inferred", "unreadable")

def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _date(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("날짜를 YYYY-MM-DD 형식으로 입력하세요.")
    try:
        normalized = date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ValueError("날짜를 YYYY-MM-DD 형식으로 입력하세요.") from exc
    if normalized != value:
        raise ValueError("날짜를 YYYY-MM-DD 형식으로 입력하세요.")
    return normalized


def _topic(label: str) -> str:
    last = label[-1:]
    return label + ("은" if not "가" <= last <= "힣" or (ord(last) - 0xAC00) % 28 else "는")


def _bounded(value: str, limit: int, label: str, *, nonempty: bool = False, now: str = "지금") -> str:
    if not isinstance(value, str) or "\0" in value or (nonempty and not value.strip()):
        raise ValueError(f"{label}을 확인하세요.")
    try:
        length = len(value.encode("utf-16-le")) // 2
    except UnicodeError as exc:
        raise ValueError(f"{label}에 잘못된 문자가 있습니다.") from exc
    if length > limit:
        raise ValueError(f"{_topic(label)} {limit:,}자까지 저장됩니다({now} {length:,}자).")
    return value


def _title(value: str) -> str:
    value = _bounded(value, 200, "업무명", nonempty=True).strip()
    if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
        raise ValueError("업무명에 잘못된 문자가 있습니다.")
    return value


def completion_question(title: str) -> str:
    return f"‘{title}’ 업무를 완료하셨나요?"


def _category_name(value: str | None) -> str:
    value = _bounded(value, 100, "분류", nonempty=True)
    if value != value.strip() or any(unicodedata.category(char) in {"Cc", "Cf"} for char in value):
        raise ValueError("업무 분류의 문자를 확인하세요.")
    return value


def _category_fields(category: str | None, evidence: str | None) -> tuple[str, str] | None:
    if category is None and evidence is None:
        return None
    name = _category_name(category)
    quote = _bounded(evidence, 300, "분류 근거", nonempty=True)
    if any(char not in "\t\r\n" and unicodedata.category(char) in {"Cc", "Cf"} for char in quote):
        raise ValueError("업무 분류의 근거 문구를 확인하세요.")
    return name, " ".join(quote.split())


def _images(values: Iterable[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    results = []
    for media, data in values:
        if not isinstance(data, (bytes, bytearray)) or not 0 < len(data) <= MAX_IMAGE_BYTES:
            raise ValueError("캡처는 한 장당 최대 5MB입니다.")
        if not ((media == "image/png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
                or (media == "image/jpeg" and data.startswith(b"\xff\xd8\xff") and b"\xff\xd9" in data)):
            raise ValueError("PNG 또는 JPEG 캡처를 선택하세요.")
        results.append((media, bytes(data)))
        if len(results) > MAX_IMAGES:
            raise ValueError("캡처는 자료마다 최대 5장입니다.")
    return results


class DuplicateSourceError(ValueError):
    """The same text or the same file (by content) is already part of the source."""


def _same_words(value: str) -> str:
    return " ".join(value.split())


def _text_already_in(original: str, text: str) -> bool:
    wanted = _same_words(text)
    return bool(wanted) and (wanted == _same_words(original)
                             or any(wanted == _same_words(block) for block in re.split(r"\n\s*\n", original)))


class DesktopStore(TaskChatStore, WorkspaceMetadata):
    """Open a native desktop database without changing the legacy verification CLI."""

    def __init__(self, path: str | Path, *, read_only: bool = False, product_profile: bool = False,
                 file_attachments: bool | None = None, require_existing: bool = False,
                 legacy_migration: bool = True):
        self.path = Path(path).expanduser().resolve()
        self.closed = False
        self.migration_backup: Path | None = None
        if not read_only and not require_existing:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        mode = "ro" if read_only else "rw" if require_existing else ""
        self._connection = sqlite3.connect(
            self.path.as_uri() + "?mode=" + mode if mode else self.path,
            uri=bool(mode),
            timeout=5,
            isolation_level=None,
        )
        self._connection.row_factory = sqlite3.Row
        try:
            self._connection.execute("PRAGMA foreign_keys=ON")
            from .working_database import SCHEMA_VERSION, check_schema_version

            check_schema_version(self._connection)
            if not read_only:
                self._connection.execute("PRAGMA secure_delete=ON")
                self._ensure_schema(product_profile=product_profile,
                                    file_attachments=product_profile if file_attachments is None else file_attachments,
                                    require_existing=require_existing)
                if product_profile and self._connection.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
                    self._connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                from .workspace_reset import collect_pending

                collect_pending(self)
                if product_profile and legacy_migration:  # False only for tests of the removed analysis flow
                    self.migrate_legacy_analysis()
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> DesktopStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._connection.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield self._connection
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise

    def _ensure_schema(self, *, product_profile=False, file_attachments=False, require_existing=False) -> None:
        from .recurrence_schedule import has_schema as has_repeat_schema, prepare_schema as prepare_repeat_schema

        with self._write() as connection:
            existing, alterations, new_schema = workspace_schema_plan(connection)
            if require_existing and not existing:
                raise ValueError(f"업무 DB에 저장 구조가 없습니다. {self.path}")

            rename_settings = product_profile and "workspace_settings" not in existing
            metadata_upgrade = (product_profile or not existing) and not has_workspace_metadata(connection)
            migrate_files = file_attachments and (not attachments.enabled(connection)
                                                  or not attachments.history_enabled(connection)
                                                  or attachments.has_embedded(connection))
            extend_recurrences = product_profile and not has_repeat_schema(connection)
            if not (alterations or new_schema or rename_settings or metadata_upgrade or migrate_files or extend_recurrences):
                return
            if existing:
                self.migration_backup = self._snapshot_before_migration()

            for statement in alterations:
                connection.execute(statement)
            for statement in new_schema:
                connection.execute(statement)
            if rename_settings:
                connection.execute("ALTER TABLE sample_settings RENAME TO workspace_settings")
            if extend_recurrences:
                prepare_repeat_schema(connection)
            if migrate_files:
                attachments.install(connection, self.path)
                attachments.install_retention(connection)

            connection.execute(
                "INSERT OR IGNORE INTO task_instances(task_id,instance) SELECT id,hex(randomblob(16)) FROM tasks"
            )
            connection.execute(
                """
                UPDATE task_board SET waiting_prior_state=COALESCE(waiting_prior_state,'할 일'),
                    waiting_revision=COALESCE(waiting_revision,hex(randomblob(16)))
                WHERE state='기다리는 중' AND (waiting_prior_state IS NULL OR waiting_revision IS NULL)
                """
            )
            connection.execute(
                """
                UPDATE workspace_chat SET state='dismissed'
                WHERE instance IS NULL AND state IN ('pending','review','applied')
                """
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO ai_task_sources(task_id,request_id)
                SELECT task_id,request_id FROM ai_registration_auto_tasks WHERE task_id IS NOT NULL
                """
            ) if "ai_task_sources" not in existing else None
            if metadata_upgrade:
                ensure_workspace_metadata(connection)

    def _snapshot_before_migration(self) -> Path:
        # The writer holds RESERVED. A separate read-only connection can take a
        # consistent snapshot and still includes any committed WAL contents.
        with tempfile.NamedTemporaryFile(
            prefix=f"{self.path.stem}.pre-python-migration-",
            suffix=".sqlite3",
            dir=self.path.parent,
            delete=False,
        ) as destination:
            path = Path(destination.name)
        try:
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=5)) as source:
                with closing(sqlite3.connect(path, timeout=5)) as target:
                    source.backup(target)
                    target.execute("PRAGMA journal_mode=DELETE")
                    attachments.snapshot_bytes(target, self.path)
                    if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                        raise OSError("업그레이드 전 백업 무결성을 확인하지 못했습니다.")
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path

    def tasks(self) -> list[dict]:
        from .annual_intake import enabled as has_annual_intake
        from .annual_preparation import has_annual_preparations
        from .task_semantics import task_semantics_query

        recheck_clock, recheck_join = waiting_join(self._connection)
        has_preparation = has_annual_preparations(self._connection)
        preparation_date = "ap.preparation_date" if has_preparation else "NULL"
        preparation_join = "LEFT JOIN annual_preparations ap ON ap.task_id=t.id" if has_preparation else ""
        if has_annual_intake(self._connection):
            preparation_date = f"CASE WHEN ai.task_id IS NULL THEN {preparation_date} END"
            preparation_join += " LEFT JOIN annual_source_conversions ai ON ai.task_id=t.id"
        metadata = has_workspace_metadata(self._connection)
        habit_split = "hs.preference" if has_habit_learning(self._connection) else "NULL"
        habit_split_join = "LEFT JOIN work_task_split_preferences hs ON hs.task_id=t.id" if habit_split != "NULL" else ""
        metadata_fields = (
            "wc.id AS category_id,wc.color AS category_color,COALESCE(wc.show_calendar,1) AS category_calendar,"
            "COALESCE(wc.show_board,1) AS category_board,g.group_id,wg.title AS group_title,"
            "h.start_days AS habit_start_days,h.clock AS habit_clock"
            if metadata else
            "NULL AS category_id,NULL AS category_color,1 AS category_calendar,1 AS category_board,"
            "NULL AS group_id,NULL AS group_title,NULL AS habit_start_days,NULL AS habit_clock"
        )
        metadata_joins = """
            LEFT JOIN work_category_tasks ct ON ct.task_id=t.id LEFT JOIN work_categories wc ON wc.id=ct.category_id
            LEFT JOIN task_work_groups g ON g.task_id=t.id LEFT JOIN work_groups wg ON wg.id=g.group_id
            LEFT JOIN work_habit_task_defaults h ON h.task_id=t.id
        """ if metadata else ""
        deadline_fields, deadline_joins, _ = task_semantics_query(self._connection)
        return [dict(row) for row in self._connection.execute(
            f"""
            SELECT t.id,t.title,d.due_date AS due,
                CASE WHEN t.completed_at IS NULL THEN COALESCE(b.state,'할 일') ELSE '끝남' END AS status,
                COALESCE(b.category,'') AS category,t.reminder_at AS reminder_utc,t.completed_at AS completed_utc,
                t.created_at AS created_utc,b.recheck_date,
                CASE WHEN t.completed_at IS NULL THEN {recheck_clock} ELSE NULL END AS recheck_time,
                p.due_time,p.internal_due,p.priority,p.completion_check,{preparation_date} AS annual_preparation,
                {metadata_fields}, {deadline_fields}, {habit_split} AS habit_split
            FROM tasks t LEFT JOIN task_deadlines d ON d.task_id=t.id
            LEFT JOIN task_board b ON b.task_id=t.id LEFT JOIN task_plan p ON p.task_id=t.id
            {recheck_join}
            {preparation_join}
            {metadata_joins}
            {habit_split_join}
            {deadline_joins}
            WHERE NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
            ORDER BY t.id
            """
        )]

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self._connection.execute(f"SELECT value FROM {settings_table(self._connection)} WHERE key=?", (key,)).fetchone()
        return row[0] if row is not None else default

    def set_setting(self, key: str, value: str | None) -> None:
        if key == "ai_engine":
            from .ai_selection import write_engine_setting

            if self._connection.in_transaction:
                write_engine_setting(self._connection, value)
            else:
                with self._write() as connection:
                    write_engine_setting(connection, value)
            return
        if not key.startswith(TASK_NOTIFICATION_PREFIX):
            write_setting(self._connection, key, value)
            return
        from .command_store import record_task_change, task_change_before

        suffix = key[len(TASK_NOTIFICATION_PREFIX):]
        if (not suffix.isascii() or not suffix.isdecimal() or len(suffix) > 19 or suffix.startswith("0")
                or int(suffix) > 2**63 - 1 or value not in (None, "0", "1", "2", "3")):
            raise ValueError("업무별 알림 설정을 확인하세요.")
        task_id = int(suffix)
        if self.get_setting(key) == value:
            return
        with self._write() as connection:
            before = task_change_before(connection, task_id)
            if before is not None:
                write_setting(connection, key, value)
                record_task_change(connection, task_id, before, "notification-policy")

    @staticmethod
    def _insert_task(connection: sqlite3.Connection, title: str, due: str | None) -> int:
        task_id = connection.execute(
            "INSERT INTO tasks(title,created_at) VALUES (?,?)", (title, _utc_now())
        ).lastrowid
        if due is not None:
            connection.execute("INSERT INTO task_deadlines(task_id,due_date) VALUES (?,?)", (task_id, due))
        connection.execute(
            "INSERT INTO task_plan(task_id,condition,completion_check,priority,lead_days) VALUES (?,'',?,0,0)",
            (task_id, completion_question(title)),
        )
        return task_id

    @staticmethod
    def _manual_extras(connection, task_id: int, due: str | None, due_time: str | None, category: str | None,
                       importance: int, memo: str | None = None) -> None:
        """The optional fields of the manual registration form: a clock needs a day, a category must exist."""
        from .operations import field_clock
        from .task_semantics import save_importance

        if due_time:
            clock = field_clock(due_time, "cutoff", "마감 시각")
            if not due:
                raise ValueError("마감 시각과 함께 마감 날짜를 지정하세요.")
            connection.execute("UPDATE task_plan SET due_time=? WHERE task_id=?", (clock, task_id))
        if category:
            if has_workspace_metadata(connection) and not connection.execute(
                    "SELECT 1 FROM work_categories WHERE name=? AND archived=0", (category,)).fetchone():
                raise ValueError("업무 구분을 확인하세요.")
            connection.execute("INSERT INTO task_board(task_id,state,category) VALUES (?,'할 일',?) "
                               "ON CONFLICT(task_id) DO UPDATE SET category=excluded.category",
                               (task_id, _category_name(category)))
        if importance:
            connection.execute("UPDATE task_plan SET priority=? WHERE task_id=?", (importance if importance < 3 else 0, task_id))
            save_importance(connection, task_id, importance)
        if memo:
            from .task_semantics import save_memo

            save_memo(connection, task_id, memo)

    @staticmethod
    def _record_registration(connection, task_id: int, actor: str | None) -> None:
        """A registration made by a tool (not the form) is logged so the change history can undo it."""
        if actor:
            from .command_store import _ensure, record_task_change

            _ensure(connection)
            record_task_change(connection, task_id, None, actor)

    def find_duplicate_task(self, title: str, due: str | None = None) -> dict | None:
        """An open or finished task with the same title (spacing ignored) and the same deadline day, if any."""
        wanted = "".join(_title(title).split()).casefold()
        due = _date(due)
        return next((task for task in self.tasks()
                     if "".join(task["title"].split()).casefold() == wanted and (task["due"] or None) == due), None)

    def add_manual(self, title: str, due: str | None = None, *, due_time: str | None = None,
                   category: str | None = None, importance: int = 0, memo: str | None = None,
                   actor: str | None = None) -> int:
        from .task_semantics import save_deadline

        title, due = _title(title), _date(due)
        with self._write() as connection:
            task_id = self._insert_task(connection, title, due)
            if due:
                save_deadline(connection, task_id, "user")
            self._manual_extras(connection, task_id, due, due_time, category, importance, memo)
            self._record_registration(connection, task_id, actor)
            return task_id

    def set_status(self, task_id: int, status: str, actor: str = "status") -> bool:
        from .command_store import record_task_change, task_change_before

        if status == "완료":
            status = _COMPLETE
        if status not in _STATUS and status != _COMPLETE:
            raise ValueError("업무 상태를 확인하세요.")
        with self._write() as connection:
            task = connection.execute(
                """
                SELECT t.title,t.completed_at,b.state,b.recheck_date,b.waiting_prior_state
                FROM tasks t LEFT JOIN task_board b ON b.task_id=t.id WHERE t.id=?
                AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
                """, (task_id,)
            ).fetchone()
            if task is None:
                return False
            if (task["completed_at"] is not None and status == _COMPLETE) or (
                task["completed_at"] is None and (task["state"] or "할 일") == status
            ):
                return True
            before = task_change_before(connection, task_id)
            if status == _COMPLETE:
                connection.execute(
                    "UPDATE tasks SET completed_at=COALESCE(completed_at,?) WHERE id=?", (_utc_now(), task_id)
                )
                close_waiting(connection, task_id)
                record_task_change(connection, task_id, before, actor)
                return True
            if task["completed_at"] is not None:
                connection.execute(
                    "INSERT INTO task_history(task_id,title,event,at_utc) VALUES (?,?,'이전 완료',?)",
                    (task_id, task["title"], task["completed_at"]),
                )
                connection.execute("UPDATE tasks SET completed_at=NULL WHERE id=?", (task_id,))
            if (task["state"] or "할 일") == status:
                record_task_change(connection, task_id, before, actor)
                return True
            recheck = task["recheck_date"] if status == _WAITING else None
            prior = (task["waiting_prior_state"] or task["state"] or "할 일") if status == _WAITING else None
            connection.execute(
                """
                INSERT INTO task_board(task_id,state,recheck_date,waiting_prior_state,waiting_revision)
                VALUES (?,?,?,?,CASE WHEN ?='기다리는 중' THEN hex(randomblob(16)) END)
                ON CONFLICT(task_id) DO UPDATE SET state=excluded.state,recheck_date=excluded.recheck_date,
                    waiting_prior_state=excluded.waiting_prior_state,waiting_revision=excluded.waiting_revision
                """, (task_id, status, recheck, prior, status)
            )
            connection.execute(
                "INSERT INTO task_history(task_id,title,event,at_utc) VALUES (?,?,?,?)",
                (task_id, task["title"], status, _utc_now()),
            )
            record_task_change(connection, task_id, before, actor)
            return True

    def create_source(self, text: str = "", images: Iterable[tuple[str, bytes]] = (), memo: str = "",
                      *, documents: Iterable[Mapping] = (), attachment_paths: Mapping | None = None,
                      voice: bool = False) -> int:
        text = _bounded(text, MAX_SOURCE_TEXT, "원문", nonempty=voice)
        memo = _bounded(memo, MAX_MEMO, "메모")
        images = _images(images)
        documents = _documents(documents)
        if not text.strip() and not images and not documents:
            raise ValueError("텍스트, 캡처 또는 문서를 추가하세요.")
        with self._write() as connection:
            source_id = connection.execute(
                "INSERT INTO ai_registration_requests(input,state,memo,created_utc) VALUES (?,'pending',?,?)",
                (text, memo, _utc_now()),
            ).lastrowid
            if attachments.enabled(connection):
                connection.execute("INSERT INTO source_retention_choices(request_id,discard_text) VALUES (?,?)",
                                   (source_id, int(self.get_setting("source_retention") == "extracted")))
            self._insert_attachments(connection, source_id, images, documents, attachment_paths=attachment_paths)
            if voice:
                voice_transcripts.record_span(connection, source_id, 0, len(text))
            return source_id

    def _insert_attachments(self, connection, source_id, images, documents, image_offset=0, document_offset=0,
                            *, attachment_paths=None):
        file_format = attachments.enabled(connection)
        link_path = file_format and self.get_setting("source_retention") == "path"
        paths = attachment_paths if link_path and attachment_paths else {}
        if file_format:
            discard = self.get_setting("source_retention") == "extracted"
            for index, (mime, data) in enumerate(images):
                path = paths.get(("image", index))
                name = Path(path).name if path else mime
                attachments.add(connection, self.path, source_id, "image", index + image_offset,
                                name, data, path, discard=discard)
            for index, doc in enumerate(documents):
                attachments.add(connection, self.path, source_id, "document", index + document_offset,
                                doc["file_name"], doc["data"], paths.get(("document", index)), discard=discard)
        connection.executemany(
            "INSERT INTO ai_registration_images(request_id,position,media_type,data) VALUES (?,?,?,?)",
            ((source_id, index, media, b"" if file_format else data)
             for index, (media, data) in enumerate(images, image_offset)),
        )
        connection.executemany(
            """
            INSERT INTO ai_registration_documents(request_id,position,file_name,data,extracted_text,status,detail)
            VALUES (?,?,?,?,?,?,?)
            """,
            ((source_id, index, doc["file_name"], b"" if file_format else doc["data"],
              doc["extracted_text"], doc["status"], doc["detail"])
             for index, doc in enumerate(documents, document_offset)),
        )

    def append_source(self, source_id: int, text: str = "", images: Iterable[tuple[str, bytes]] = (),
                      *, documents: Iterable[Mapping] = (), attachment_paths: Mapping | None = None,
                      voice: bool = False) -> bool:
        text = _bounded(text, MAX_SOURCE_TEXT, "원문", nonempty=voice)
        images = _images(images)
        documents = _documents(documents)
        with self._write() as connection:
            row = connection.execute(
                """
                SELECT input,(SELECT COUNT(*) FROM ai_registration_images WHERE request_id=r.id),
                    (SELECT COUNT(*) FROM ai_registration_documents WHERE request_id=r.id)
                FROM ai_registration_requests r WHERE id=? AND state='pending'
                    AND (NOT ? OR NOT EXISTS (SELECT 1 FROM ai_registration_receipts a
                        WHERE a.request_id=r.id AND a.revision=r.revision))
                """, (source_id, voice)
            ).fetchone()
            if row is None:
                return False
            if not text.strip() and not images and not documents:
                return True
            if not voice:
                self._refuse_duplicates(connection, source_id, row[0], text, images, documents, attachment_paths)
                if text.strip() and _text_already_in(row[0], text):
                    text = ""
            original = row[0]
            if text.strip():
                original = (original + "\n\n" if original else "") + text
            try:
                _bounded(original, MAX_SOURCE_TEXT, "원문", now="합치면")
            except ValueError:
                if voice:
                    return False
                raise
            if row[1] + len(images) > MAX_IMAGES or row[2] + len(documents) > MAX_DOCUMENTS:
                raise ValueError("자료마다 캡처 5장과 문서 4개까지 저장할 수 있습니다.")
            self._insert_attachments(connection, source_id, images, documents, row[1], row[2],
                                     attachment_paths=attachment_paths)
            connection.execute(
                "UPDATE ai_registration_requests SET input=?,revision=revision+1,failed=0 WHERE id=?",
                (original, source_id),
            )
            if voice:
                voice_transcripts.record_span(connection, source_id, len(original) - len(text), len(original))
            return True

    def _refuse_duplicates(self, connection, source_id, original, text, images, documents, attachment_paths):
        """DI-02/DI-03: the same words or the same file content is not added a second time."""
        if text.strip() and not images and not documents and _text_already_in(original, text):
            raise DuplicateSourceError("같은 글이 이미 있습니다")
        if not images and not documents:
            return
        known = set()
        if attachments.enabled(connection):
            for stored, expected in connection.execute(
                    "SELECT object_sha256,expected_sha256 FROM source_attachment_files WHERE request_id=?", (source_id,)):
                known.update(value for value in (stored, expected) if value)
        for table in ("ai_registration_images", "ai_registration_documents"):
            known.update(hashlib.sha256(data).hexdigest() for (data,) in connection.execute(
                f"SELECT data FROM {table} WHERE request_id=? AND length(data)>0", (source_id,)))
        paths = attachment_paths or {}
        for kind, index, name, data in (
                *(("image", i, None, data) for i, (_, data) in enumerate(images)),
                *(("document", i, doc["file_name"], doc["data"]) for i, doc in enumerate(documents))):
            if hashlib.sha256(data).hexdigest() in known:
                path = paths.get((kind, index))
                raise DuplicateSourceError("같은 파일이 이미 있습니다 · " + (name or (Path(path).name if path else "캡처")))

    def remove_source_attachment(self, source_id: int, kind: str, position: int, *,
                                 expected_revision: int | None = None) -> bool:
        """DI-01: take one capture or document out of a source that has not been analysed (its stored copy goes too)."""
        table = {"image": "ai_registration_images", "document": "ai_registration_documents"}.get(kind)
        if table is None:
            raise ValueError("뺄 자료의 종류를 확인하세요.")
        with self._write() as connection:
            row = connection.execute(
                """
                SELECT revision FROM ai_registration_requests r WHERE id=? AND state='pending'
                    AND NOT EXISTS (SELECT 1 FROM ai_registration_receipts a WHERE a.request_id=r.id AND a.revision=r.revision)
                """, (source_id,)
            ).fetchone()
            if row is None or (expected_revision is not None and row[0] != expected_revision):
                return False
            if not connection.execute(f"DELETE FROM {table} WHERE request_id=? AND position=?",
                                      (source_id, position)).rowcount:
                return False
            tables = [(table, "")]
            if attachments.enabled(connection):
                connection.execute("DELETE FROM source_attachment_files WHERE request_id=? AND kind=? AND position=?",
                                   (source_id, kind, position))
                tables.append(("source_attachment_files", f" AND kind='{kind}'"))
            for name, extra in tables:
                # Two steps keep the (request, position) key unique while the later positions close the gap.
                connection.execute(f"UPDATE {name} SET position=position+1000000 WHERE request_id=? AND position>?{extra}",
                                   (source_id, position))
                connection.execute(f"UPDATE {name} SET position=position-1000001 WHERE request_id=? AND position>=1000000{extra}",
                                   (source_id,))
            connection.execute("UPDATE ai_registration_requests SET revision=revision+1,failed=0 WHERE id=?", (source_id,))
        self.collect_attachment_objects()
        return True

    def correct_voice_input(self, source_id: int, ordinal: int, text: str, *, expected_revision: int) -> bool:
        text = _bounded(text, MAX_SOURCE_TEXT, "받아쓰기", nonempty=True)
        if type(source_id) is not int or type(ordinal) is not int or type(expected_revision) is not int:
            raise ValueError("교정할 받아쓰기와 자료를 확인하세요.")
        with self._write() as connection:
            row = connection.execute("""
                SELECT input FROM ai_registration_requests r
                WHERE id=? AND state='pending' AND revision=?
                    AND NOT EXISTS (SELECT 1 FROM ai_registration_receipts a
                        WHERE a.request_id=r.id AND a.revision=r.revision)
            """, (source_id, expected_revision)).fetchone()
            if row is None:
                return False
            original = row["input"]
            segment = next((item for item in voice_transcripts.spans(connection, source_id, original)
                            if item["ordinal"] == ordinal), None)
            if segment is None:
                return False
            if text == segment["text"]:
                return True
            start, end = segment["start"], segment["end"]
            corrected = _bounded(original[:start] + text + original[end:], MAX_SOURCE_TEXT, "원문")
            voice_transcripts.shift_spans(connection, source_id, ordinal, len(text) - (end - start))
            connection.execute("""
                UPDATE ai_registration_requests SET input=?, revision=revision+1, failed=0 WHERE id=?
            """, (corrected, source_id))
            return True

    def relink_attachment(self, source_id, kind, position, path):
        with self._write() as connection:
            return attachments.relink(connection, source_id, kind, position, path)

    def set_source_memo(self, source_id: int, memo: str) -> bool:
        memo = _bounded(memo, MAX_MEMO, "메모")
        return self._connection.execute(
            """
            UPDATE ai_registration_requests SET memo=?1,revision=revision+(memo<>?1),
                failed=CASE WHEN memo<>?1 THEN 0 ELSE failed END WHERE id=?2 AND state='pending'
            """, (memo, source_id)
        ).rowcount == 1

    def sources(self, *, include_dismissed: bool = False) -> list[dict]:
        return [dict(row) for row in self._connection.execute(
            """
            SELECT r.*,(SELECT COUNT(*) FROM ai_registration_images i WHERE i.request_id=r.id) AS image_count,
                (SELECT COUNT(*) FROM ai_registration_documents d WHERE d.request_id=r.id) AS document_count,
                (SELECT file_name FROM ai_registration_documents d WHERE d.request_id=r.id
                    ORDER BY position LIMIT 1) AS first_document,
                (SELECT COUNT(*) FROM ai_registration_items p WHERE p.request_id=r.id AND p.approved=0) AS proposal_count,
                EXISTS (SELECT 1 FROM ai_registration_receipts a
                    WHERE a.request_id=r.id AND a.revision=r.revision AND r.state='pending') AS has_receipt
            FROM ai_registration_requests r
            WHERE (r.state IN ('pending','ready') OR (? AND r.state='dismissed'))
                AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id)
            ORDER BY r.id DESC
            """, (include_dismissed,)
        )]

    def ai_categories(self) -> list[str]:
        """Offer existing active-task and configured category names for review."""
        prefix = "notification_category:"
        rows = self._connection.execute(
            "SELECT name FROM work_categories WHERE archived=0 ORDER BY sort_order,id"
        ) if has_workspace_metadata(self._connection) else self._connection.execute(
            f"""
            SELECT b.category AS name FROM task_board b JOIN tasks t ON t.id=b.task_id
            WHERE t.completed_at IS NULL AND b.category<>''
                AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
                AND NOT EXISTS (SELECT 1 FROM workspace_cancelled c WHERE c.task_id=t.id)
            UNION
            SELECT substr(key,length(?1)+1) AS name FROM {settings_table(self._connection)} WHERE instr(key,?1)=1
            ORDER BY name COLLATE BINARY
            """, (prefix,),
        )
        categories = [] if has_workspace_metadata(self._connection) else [name for name, _ in SEED_CATEGORIES]
        for (name,) in rows:
            try:
                candidate = _category_name(name)
                if candidate not in categories:
                    categories.append(candidate)
            except ValueError:
                continue
            if len(categories) >= MAX_AI_CATEGORIES:
                break
        return categories

    def source(self, source_id: int) -> dict | None:
        # The selected source, attachments and normalized response share one read snapshot.
        owns_snapshot = not self._connection.in_transaction
        if owns_snapshot:
            self._connection.execute("BEGIN")
        try:
            row = self._connection.execute(
                """
                SELECT r.*,n.reason AS no_action_required,s.number AS suggested_number,
                    s.sender AS suggested_sender,s.issued AS suggested_issued,s.evidence AS suggested_evidence,
                    EXISTS (SELECT 1 FROM ai_registration_receipts a
                        WHERE a.request_id=r.id AND a.revision=r.revision AND r.state='pending') AS has_receipt
                FROM ai_registration_requests r
                LEFT JOIN ai_reference_notices n ON n.request_id=r.id
                LEFT JOIN ai_document_suggestions s ON s.request_id=r.id
                WHERE r.id=? AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources WHERE request_id=r.id)
                """, (source_id,)
            ).fetchone()
            if row is None:
                return None
            result = dict(row)
            result["voice_segments"] = (voice_transcripts.spans(self._connection, source_id, result["input"])
                                        if result["state"] == "pending" else [])
            images = {r["position"]: dict(r) for r in self._connection.execute(
                "SELECT position,media_type,data FROM ai_registration_images WHERE request_id=? ORDER BY position", (source_id,)
            )}
            documents = {r["position"]: dict(r) for r in self._connection.execute(
                "SELECT position,file_name,data,extracted_text,status,detail FROM ai_registration_documents "
                "WHERE request_id=? ORDER BY position", (source_id,)
            )}
            result["attachment_files"] = (attachments.load(self._connection, self.path, source_id, images, documents)
                                          if attachments.enabled(self._connection) else [])
            result["images"] = [(item["media_type"], item["data"]) for item in images.values() if item["data"]]
            result["image_positions"] = [position for position, item in images.items() if item["data"]]
            result["document_positions"] = list(documents)
            result["documents"] = [{key: value for key, value in item.items() if key != "position"}
                                   for item in documents.values()]
            result["proposals"] = self._proposals(self._connection, source_id)
            result["dropped_notice"] = None
            if self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_registration_notices'"
            ).fetchone():
                notice = self._connection.execute(
                    "SELECT notice FROM ai_registration_notices WHERE request_id=?", (source_id,)
                ).fetchone()
                result["dropped_notice"] = notice[0] if notice else None
            return result
        finally:
            if owns_snapshot:
                self._connection.rollback()

    @staticmethod
    def _source_evidence(connection, source_id):
        originals = [connection.execute(
            "SELECT input FROM ai_registration_requests WHERE id=?", (source_id,)
        ).fetchone()[0]]
        originals.extend(row[0] for row in connection.execute(
            "SELECT extracted_text FROM ai_registration_documents WHERE request_id=? "
            "AND status IN ('extracted','partial') ORDER BY position", (source_id,),
        ))
        has_images = connection.execute(
            "SELECT 1 FROM ai_registration_images WHERE request_id=? LIMIT 1", (source_id,),
        ).fetchone() is not None
        return originals, has_images

    @staticmethod
    def _proposals(connection, source_id: int) -> list[dict]:
        proposals = []
        for expected_position, row in enumerate(connection.execute(
            "SELECT position,title,due_date,date_status,date_evidence,approved "
            "FROM ai_registration_items WHERE request_id=? ORDER BY position", (source_id,)
        )):
            proposal = dict(row)
            status = proposal["date_status"]
            if (type(proposal["position"]) is not int or proposal["position"] != expected_position
                or expected_position >= 20 or type(status) is not int or not 0 <= status < len(_DATE_STATUS)
                or proposal["approved"] not in (0, 1)):
                raise ValueError("저장한 업무 제안의 순서 또는 상태를 확인할 수 없습니다.")
            proposal["title"] = _title(proposal["title"])
            proposal["due_date"] = _date(proposal["due_date"])
            proposal["date_status"] = _DATE_STATUS[status]
            evidence = proposal["date_evidence"]
            if evidence is not None:
                _bounded(evidence, 300, "날짜 근거", nonempty=True)
            dated = proposal["date_status"] in ("explicit", "inferred")
            if (dated != (proposal["due_date"] is not None) or (dated and evidence is None)
                or (proposal["date_status"] == "none" and evidence is not None)):
                raise ValueError("저장한 업무 제안의 날짜와 근거가 일치하지 않습니다.")
            proposal["approved"] = bool(proposal["approved"])
            proposals.append(proposal)
        needs_evidence = any(not proposal["approved"] for proposal in proposals) and connection.execute(
            "SELECT 1 FROM ai_registration_requests WHERE id=? AND state='ready'", (source_id,),
        ).fetchone() is not None
        if needs_evidence:
            originals, has_images = DesktopStore._source_evidence(connection, source_id)
            normalized_sources = [" ".join(text.split()) for text in originals if text]
            incomplete = has_images or connection.execute(
                "SELECT 1 FROM ai_registration_documents WHERE request_id=? AND status<>'extracted' LIMIT 1",
                (source_id,),
            ).fetchone() is not None
            date_cue = omitted_deadline_cue(originals)
            for proposal in proposals:
                if not proposal["approved"] and proposal["date_status"] == "none" and (incomplete or date_cue):
                    proposal["deadline_omitted"] = True
                    proposal["omission_evidence"] = date_cue
                if not proposal["approved"] and proposal["date_status"] == "explicit":
                    proposal["date_grounded"] = date_grounded(
                        proposal["due_date"], proposal["date_evidence"], originals, title=proposal["title"],
                    )
        if proposals and connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_registration_deadline_details'"
        ).fetchone():
            for details in connection.execute(
                "SELECT position,due_time,due_time_evidence,condition,time_grounded,condition_grounded "
                "FROM ai_registration_deadline_details WHERE request_id=?", (source_id,),
            ):
                data = dict(details)
                position = data.pop("position")
                if type(position) is not int or position < 0 or position >= len(proposals) or proposals[position]["position"] != position:
                    raise ValueError("마감 시각과 조건이 연결된 업무 제안을 확인하세요.")
                if data["time_grounded"] not in (0, 1) or data["condition_grounded"] not in (0, 1):
                    raise ValueError("마감 시각과 조건의 근거 상태를 확인하세요.")
                proposal = proposals[position]
                details = normalize_details({**proposal, **data})
                data.update(time_grounded=bool(data["time_grounded"]),
                            condition_grounded=bool(data["condition_grounded"]), details_need_review=True)
                if needs_evidence and not proposal["approved"] and details is not None:
                    data = ground_details(details, proposal["due_date"], originals, has_images, title=proposal["title"])
                proposal.update(data)
        if proposals and connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_registration_categories'"
        ).fetchone():
            for position, name, evidence, grounded in connection.execute(
                "SELECT position,category,evidence,grounded FROM ai_registration_categories WHERE request_id=?",
                (source_id,),
            ):
                fields = _category_fields(name, evidence)
                if type(position) is not int or not 0 <= position < len(proposals) or fields is None or grounded not in (0, 1):
                    raise ValueError("분류가 연결된 업무 제안을 확인하세요.")
                proposal = proposals[position]
                if needs_evidence and not proposal["approved"]:
                    grounded = any(fields[1] in text for text in normalized_sources)
                    proposal["category_needs_review"] = True
                    if not (grounded or has_images):
                        continue
                proposal.update(category=fields[0], category_evidence=fields[1], category_grounded=bool(grounded))
        if proposals and has_workspace_metadata(connection):
            for position, label, evidence in connection.execute(
                "SELECT position,label,evidence FROM work_group_proposals WHERE request_id=?", (source_id,),
            ):
                if type(position) is not int or not 0 <= position < len(proposals):
                    raise ValueError("업무 묶음의 제안 위치를 확인하세요.")
                label, evidence = group_proposal_fields(label, evidence)
                proposals[position].update(group_label=label, group_evidence=evidence)
        read_proposal_schedules(connection, source_id, proposals)
        return proposals

    def linked_sources(self, task_id: int) -> list[dict]:
        return [dict(row) for row in self._connection.execute(
            """
            SELECT r.id,r.input,r.memo,r.state,r.created_utc,k.number,k.sender,k.issued
            FROM ai_task_sources s JOIN ai_registration_requests r ON r.id=s.request_id
            LEFT JOIN source_document_keys k ON k.request_id=r.id
            WHERE s.task_id=? AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id)
            ORDER BY r.id DESC
            """, (task_id,)
        )]

    def save_receipt(self, source_id: int, response: str, expected_revision: int | None = None,
                     review_mode: int = 0, *, habit_defaults=None, codex_wire=False) -> bool:
        if review_mode not in (0, 1, 2):
            raise ValueError("AI 등록 확인 방식을 선택하세요.")
        if not isinstance(response, str) or "\0" in response or len(response.encode("utf-8")) > MAX_RECEIPT_BYTES:
            raise ValueError("AI 응답 저장 한도를 넘었습니다.")
        with self._write() as connection:
            self._discard_stale_receipt(connection, source_id)
            stored = connection.execute(
                """
                INSERT INTO ai_registration_receipts(request_id,revision,review_mode,response)
                SELECT id,revision,?,? FROM ai_registration_requests r
                WHERE id=? AND state='pending' AND (? IS NULL OR revision=?)
                    AND NOT EXISTS (SELECT 1 FROM ai_registration_receipts a WHERE a.request_id=r.id)
                """, (review_mode, response, source_id, expected_revision, expected_revision)
            ).rowcount == 1
            if stored and codex_wire:
                columns = {row[1] for row in connection.execute("PRAGMA table_info(ai_registration_receipts)")}
                if "codex_wire" not in columns:
                    connection.execute("ALTER TABLE ai_registration_receipts ADD COLUMN codex_wire INTEGER "
                                       "NOT NULL DEFAULT 0 CHECK(codex_wire IN (0,1))")
                connection.execute("UPDATE ai_registration_receipts SET codex_wire=1 WHERE request_id=?", (source_id,))
            if stored:
                save_habit_request(connection, source_id, habit_defaults)
            return stored

    @staticmethod
    def _discard_stale_receipt(connection, source_id: int) -> None:
        connection.execute(
            """
            DELETE FROM ai_registration_receipts WHERE request_id=? AND NOT EXISTS (
                SELECT 1 FROM ai_registration_requests r WHERE r.id=ai_registration_receipts.request_id
                    AND r.state='pending' AND r.revision=ai_registration_receipts.revision
            )
            """, (source_id,)
        )

    def mark_analysis_failed(self, source_id: int, expected_revision: int | None = None) -> bool:
        return self._connection.execute(
            "UPDATE ai_registration_requests SET failed=1 WHERE id=? AND state='pending' "
            "AND (? IS NULL OR revision=?)", (source_id, expected_revision, expected_revision)
        ).rowcount == 1

    def replay_receipt(self, source_id: int, expected_revision: int | None = None) -> str:
        from .claude import ClaudeError, parse_receipt

        with self._write() as connection:
            self._discard_stale_receipt(connection, source_id)
            columns = {item[1] for item in connection.execute("PRAGMA table_info(ai_registration_receipts)")}
            wire_flag = "a.codex_wire" if "codex_wire" in columns else "0"
            row = connection.execute(
                f"""
                SELECT CAST(a.response AS BLOB) AS wire_bytes,a.review_mode,{wire_flag} AS codex_wire FROM ai_registration_receipts a
                JOIN ai_registration_requests r ON r.id=a.request_id AND r.revision=a.revision
                WHERE r.id=? AND r.state='pending' AND (? IS NULL OR r.revision=?)
                """, (source_id, expected_revision, expected_revision)
            ).fetchone()
            if row is None:
                return "missing"
            try:
                raw = row["wire_bytes"].decode("utf-8")
                if row["codex_wire"]:
                    from .codex_registration import parse_saved_receipt
                    parsed = parse_saved_receipt(raw, lenient=True)
                else:
                    parsed = parse_receipt(raw, lenient=True)
                proposals = _normalize_proposals(parsed["tasks"])
                suggestion, reason = _response_metadata(parsed)
            except (ClaudeError, ValueError, TypeError, KeyError, UnicodeError):
                disposition = "rejected"
            else:
                if proposals or reason is not None:
                    self._persist_response(connection, source_id, proposals, suggestion, reason, row["review_mode"],
                                           dropped=parsed.get("dropped"))
                    return "applied"
                disposition = "no_proposals"
            connection.execute("UPDATE ai_registration_requests SET failed=1 WHERE id=?", (source_id,))
            connection.execute("DELETE FROM ai_registration_receipts WHERE request_id=?", (source_id,))
            save_habit_request(connection, source_id, None)
            return disposition

    def replay_pending_receipts(self) -> dict[int, str]:
        source_ids = [row[0] for row in self._connection.execute(
            "SELECT request_id FROM ai_registration_receipts ORDER BY request_id"
        )]
        return {source_id: self.replay_receipt(source_id) for source_id in source_ids}

    def restore_inconclusive_reviews(self) -> None:
        """Older builds could leave an empty result in the review queue."""
        with self._write() as connection:
            source_ids = connection.execute("""
                SELECT id FROM ai_registration_requests r WHERE state='ready'
                    AND NOT EXISTS (SELECT 1 FROM ai_registration_items i WHERE i.request_id=r.id)
                    AND NOT EXISTS (SELECT 1 FROM ai_reference_notices n WHERE n.request_id=r.id)
                    AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id)
                """).fetchall()
            connection.executemany("DELETE FROM ai_registration_policy WHERE request_id=?", source_ids)
            connection.executemany("UPDATE ai_registration_requests SET state='pending',failed=1 WHERE id=?", source_ids)

    # -- legacy AI analysis states -> plain inbox items (the app no longer analyses; an AI app files them through MCP)
    LEGACY_NOTE_PREFIX = "legacy_ai_note:"

    def legacy_ai_note(self, source_id: int) -> str | None:
        """The Korean summary of what the removed AI analysis had proposed for this source, if it had."""
        return self.get_setting(self.LEGACY_NOTE_PREFIX + str(source_id))

    def migrate_legacy_analysis(self) -> int:
        """Turn sources that only the removed analysis flow could handle into normal pending inbox items.

        Mapped states: ``ready`` (proposals waiting for review, or "no action needed"), ``pending`` with a saved but not yet
        replayed AI response, and ``pending`` marked failed/retry. Proposal rows are kept; a short summary (title, due) is
        stored as ``legacy_ai_note:<id>`` and shown by the MCP ``read_inbox_item`` as "이전 AI 제안". Idempotent: once
        converted a source matches none of the selectors. Returns the number of converted sources."""
        db = self._connection
        has_receipts = bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_registration_receipts'").fetchone())
        selector = ("state='ready' OR (state='pending' AND failed=1)"
                    + (" OR (state='pending' AND EXISTS (SELECT 1 FROM ai_registration_receipts a "
                       "WHERE a.request_id=ai_registration_requests.id))" if has_receipts else ""))
        ids = [row[0] for row in db.execute(f"SELECT id FROM ai_registration_requests WHERE {selector} ORDER BY id")]
        if not ids:
            return 0
        if self.migration_backup is None:
            self.migration_backup = self._snapshot_before_migration()
        table = settings_table(db)
        with self._write() as connection:
            for source_id in ids:
                lines = []
                failed = connection.execute("SELECT failed FROM ai_registration_requests WHERE id=?", (source_id,)).fetchone()[0]
                for title, due, approved in connection.execute(
                        "SELECT title,due_date,approved FROM ai_registration_items WHERE request_id=? ORDER BY position", (source_id,)):
                    lines.append(f"- {title} (마감 {due or '없음'})" + (" · 이미 등록함" if approved else ""))
                if has_receipts:
                    wire = "codex_wire" if _has_column(connection, "ai_registration_receipts", "codex_wire") else "0"
                    receipt = connection.execute(
                        f"SELECT CAST(response AS BLOB),{wire} FROM ai_registration_receipts WHERE request_id=?", (source_id,)).fetchone()
                    if receipt is not None:
                        lines.extend(_receipt_lines(bytes(receipt[0]).decode("utf-8", "replace"), bool(receipt[1])))
                        connection.execute("DELETE FROM ai_registration_receipts WHERE request_id=?", (source_id,))
                reason = connection.execute("SELECT reason FROM ai_reference_notices WHERE request_id=?", (source_id,)).fetchone()
                if reason:
                    lines.append(f"- AI 판단: 처리할 업무 없음 ({reason[0]})")
                doc = connection.execute("SELECT number,sender,issued FROM ai_document_suggestions WHERE request_id=?",
                                         (source_id,)).fetchone()
                if doc:
                    lines.append("- 문서 정보 제안: " + " · ".join(str(v) for v in doc if v))
                if failed:
                    lines.append("- 이전 AI 분석이 실패해 다시 시도하는 상태였음")
                connection.execute("UPDATE ai_registration_requests SET state='pending',failed=0 WHERE id=?", (source_id,))
                if lines:
                    note = "앱 안의 AI 분석 기능이 없어지기 전에 만들어진 제안입니다. 참고만 하세요.\n" + "\n".join(lines)
                    connection.execute(
                        f"INSERT INTO {table}(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (self.LEGACY_NOTE_PREFIX + str(source_id), note[:6000]))
        return len(ids)

    def save_proposals(self, source_id: int, proposals: Iterable[Mapping], expected_revision: int | None = None) -> bool:
        """Save manually supplied or test proposals through the same binding checks."""
        normalized = _normalize_proposals(proposals)
        with self._write() as connection:
            original = connection.execute(
                "SELECT revision FROM ai_registration_requests WHERE id=? AND state='pending'", (source_id,)
            ).fetchone()
            if original is None or (expected_revision is not None and expected_revision != original[0]):
                return False
            self._persist_response(connection, source_id, normalized, None, None, 0)
            return True

    def _local_category_candidate(self, title, originals, mixed):
        habits = self.habits_for(title if mixed else "\n".join(originals))
        name = next((row["effect"] for row in habits["rules"] if row["kind"] == "category"), None)
        if not name:
            return None
        phrase = " ".join(habits["patterns"]["category"].split())
        for original in originals:
            if match := re.search(re.escape(phrase), original, re.IGNORECASE):
                return name, match[0]
        return None

    @staticmethod
    def _clause_dates(connection, source_id, proposals):
        """A dateless proposal whose condition quotes its own deadline clause gets the date the app computes from it."""
        undated = (_DATE_STATUS.index("none"), _DATE_STATUS.index("unreadable"))
        inferred = _DATE_STATUS.index("inferred")

        def quotes(row):
            """Quotations of the proposal that could be its own deadline clause: date evidence, then condition."""
            return [(value, kind) for value, kind in ((row[3], "evidence"), ((row[4] or {}).get("condition"), "condition"))
                    if value]

        if not any(row[1] is None and row[2] in undated and not row[7] and quotes(row) for row in proposals):
            return proposals
        from .relative_dates import clause_date

        originals, _ = DesktopStore._source_evidence(connection, source_id)
        created = connection.execute("SELECT created_utc FROM ai_registration_requests WHERE id=?", (source_id,)).fetchone()
        reference = source_reference_day(created[0] if created else None)
        result = []
        for row in proposals:
            title, due, status, evidence, details, category, section, schedule = row
            if due is None and status in undated and not schedule:
                for quote, kind in quotes(row):
                    if found := clause_date(title, quote, originals, reference):
                        kept = dict(details, condition=None) if kind == "condition" else details
                        row = (title, found[0], inferred, found[1], kept if kept and (kept["due_time"] or kept["condition"]) else None,
                               category, section, schedule)
                        break
            result.append(row)
        return result

    def _persist_response(self, connection, source_id, proposals, suggestion, reason, review_mode, *, dropped=None):
        proposals = self._clause_dates(connection, source_id, proposals)
        if dropped:
            connection.execute(DROPPED_NOTICE_SCHEMA)
            connection.execute("INSERT OR REPLACE INTO ai_registration_notices(request_id,notice) VALUES (?,?)",
                               (source_id, "일부 응답을 확인할 수 없어 제외했습니다 · " + ", ".join(dropped[:4])))
        connection.executemany(
            "INSERT INTO ai_registration_items(request_id,position,title,due_date,date_status,date_evidence) "
            "VALUES (?,?,?,?,?,?)",
            ((source_id, index, title, due, status, evidence)
             for index, (title, due, status, evidence, *_) in enumerate(proposals)),
        )
        has_details = any(row[4] is not None for row in proposals)
        has_categories = any(row[5] is not None for row in proposals)
        local_categories = bool(proposals and has_workspace_metadata(connection) and connection.execute(
            "SELECT 1 FROM work_habits WHERE kind='category' AND enabled=1 LIMIT 1"
        ).fetchone())
        sections = [(row[0], row[6]) for row in proposals]
        schedules = [(row[0], row[7]) for row in proposals]
        has_sections = any(section for _, section in sections)
        has_schedules = any(schedule for _, schedule in schedules)
        if has_details or has_categories or has_sections or has_schedules or local_categories:
            originals, has_images = self._source_evidence(connection, source_id)
        if has_schedules:
            store_proposal_schedules(self, connection, source_id, schedules, originals)
        if has_sections:
            store_group_proposals(connection, source_id, sections, originals)
        if has_details:
            connection.execute(DEADLINE_DETAILS_SCHEMA)
            connection.execute(DEADLINE_DETAILS_PURGE)
            for index, (title, due, _, _, details, *_) in enumerate(proposals):
                if details is not None:
                    verified = ground_details(details, due, originals, has_images, title=title)
                    # Keep an unverified time (time_grounded=0) so review can say it was left out and why.
                    kept_time = verified["due_time"] or verified["dropped_time"]
                    kept_evidence = verified["due_time_evidence"] or verified["dropped_time_evidence"]
                    connection.execute(
                        "INSERT INTO ai_registration_deadline_details(request_id,position,due_time,due_time_evidence,"
                        "condition,time_grounded,condition_grounded) VALUES (?,?,?,?,?,?,?)",
                        (source_id, index, kept_time, kept_evidence,
                         verified["condition"], verified["time_grounded"], verified["condition_grounded"]),
                    )
        if has_categories or local_categories:
            categories = set(self.ai_categories())
            normalized_sources = [" ".join(text.split()) for text in originals if text]
            retained = []
            for index, (title, _, _, _, _, candidate, *_) in enumerate(proposals):
                if candidate is not None and candidate[0] in categories:
                    name, quote = candidate
                    grounded = any(quote in text for text in normalized_sources)
                    if grounded or has_images:
                        retained.append((source_id, index, name, quote, grounded))
                        continue
                if local_categories:
                    local = self._local_category_candidate(title, normalized_sources, len(proposals) > 1)
                    if local is not None and local[0] in categories:
                        retained.append((source_id, index, *local, True))
            if retained:
                connection.execute(PROPOSAL_CATEGORIES_SCHEMA)
                connection.execute(PROPOSAL_CATEGORIES_PURGE)
                connection.executemany(
                    "INSERT INTO ai_registration_categories(request_id,position,category,evidence,grounded) VALUES (?,?,?,?,?)",
                    retained,
                )
        connection.execute("UPDATE ai_registration_requests SET state='ready',failed=0 WHERE id=?", (source_id,))
        if review_mode != 0:
            connection.execute(
                "INSERT INTO ai_registration_policy(request_id,mode) VALUES (?,?)", (source_id, review_mode)
            )
        if suggestion is not None:
            connection.execute(
                "INSERT INTO ai_document_suggestions(request_id,number,sender,issued,evidence) VALUES (?,?,?,?,?)",
                (source_id, *suggestion),
            )
        if reason is not None:
            connection.execute("INSERT INTO ai_reference_notices(request_id,reason) VALUES (?,?)", (source_id, reason))

    @staticmethod
    def _mark_approved(connection, source_id: int, position: int) -> None:
        connection.execute(
            "UPDATE ai_registration_items SET approved=1 WHERE request_id=? AND position=?", (source_id, position)
        )

    @staticmethod
    def _finish_source(connection, source_id: int) -> None:
        connection.execute(
            """
            UPDATE ai_registration_requests SET state='approved',failed=0 WHERE id=?
            AND (state='pending' OR NOT EXISTS (SELECT 1 FROM ai_registration_items WHERE request_id=? AND approved=0))
            """, (source_id, source_id)
        )

    def _add_source_task(self, connection, source_id: int, title: str, due: str | None,
                         *, due_time: str | None = None, condition: str | None = None,
                         category: str | None = None, position: int | None = None) -> int:
        task_id = self._insert_task(connection, title, due)
        attach_work_group(connection, source_id, task_id, position=position)
        connection.execute("INSERT INTO ai_task_sources(task_id,request_id) VALUES (?,?)", (task_id, source_id))
        from .operations import retain_capture_key
        retain_capture_key(connection, source_id)
        if category is not None:
            connection.execute(
                "INSERT INTO task_board(task_id,state,category) VALUES (?,'할 일',?)", (task_id, category)
            )
        if due_time is not None or condition is not None:
            connection.execute(
                "UPDATE task_plan SET due_time=?,condition=? WHERE task_id=?",
                (due_time, condition or "", task_id),
            )
        if due is not None:
            store_habit_defaults(connection, task_id, source_id, position)
        return task_id

    def approve(self, source_id: int, indices: Iterable[int],
                confirmed_dates: Mapping[int, str | None] | None = None, *,
                confirmed_details: Mapping[int, tuple[str | None, str | None]] | None = None,
                confirmed_categories: Mapping[int, str | None] | None = None,
                annual_choices: Mapping[int, str | None] | None = None) -> int:
        from . import annual_intake
        from .task_semantics import proposal_deadline

        selected = set()
        for position in indices:
            if type(position) is not int or position < 0:
                raise ValueError("AI 제안 선택을 확인하세요.")
            selected.add(position)
        if not selected:
            return 0
        confirmed = confirmed_dates or {}
        with self._write() as connection:
            if connection.execute(
                "SELECT 1 FROM ai_registration_requests WHERE id=? AND state='ready'", (source_id,)
            ).fetchone() is None:
                return 0
            proposals = self._proposals(connection, source_id)
            if max(selected) >= len(proposals):
                raise ValueError("AI 제안 선택을 확인하세요.")
            categories = set(self.ai_categories()) if confirmed_categories else set()
            approved = 0
            for position in sorted(selected):
                item = proposals[position]
                if item["approved"]:
                    continue
                due = item["due_date"]
                if position in confirmed:
                    due = _date(confirmed[position])
                elif requires_date_confirmation(item):
                    raise ValueError("원문에서 확인되지 않은 마감일을 직접 입력하거나 기한 없음으로 확인하세요.")
                proposed_time, proposed_condition = item.get("due_time"), item.get("condition")
                if (proposed_time is not None or proposed_condition is not None) and (
                    confirmed_details is None or position not in confirmed_details
                ):
                    raise ValueError("마감 시각과 조건을 직접 확인하세요.")
                details = (confirmed_details or {}).get(position, (None, None))
                if not isinstance(details, (tuple, list)) or len(details) != 2:
                    raise ValueError("확인한 마감 시각과 조건을 다시 선택하세요.")
                due_time, condition = details
                if (due_time not in (None, proposed_time) or condition not in (None, proposed_condition)
                    or (due_time is not None and (due is None or due != item["due_date"]))):
                    raise ValueError("확인한 마감 시각과 조건이 원본 제안과 일치하지 않습니다.")
                category = (confirmed_categories or {}).get(position)
                if category is not None and (not isinstance(category, str) or category != item.get("category")
                                             or category not in categories):
                    raise ValueError("확인한 분류가 원본 제안이나 현재 업무 분류와 일치하지 않습니다.")
                annual = annual_intake.choose(self, source_id, item["title"], due, category, position,
                                              (annual_choices or {}).get(position, annual_intake.UNSPECIFIED),
                                              clock=due_time)
                if annual:
                    task_id = annual_intake.register(self, connection, annual, source_id, item["title"], due,
                                                     due_time=due_time, condition=condition, category=category, position=position)
                else:
                    task_id = self._add_source_task(connection, source_id, item["title"], due, due_time=due_time,
                                                    condition=condition, category=category, position=position)
                if not annual or not annual["existing_due"] or (
                    due is not None and (due != annual["existing_due"] or
                                         due_time is not None and due_time != annual["existing_time"])
                ):
                    proposal_deadline(connection, task_id, source_id, item, due, corrected=position in confirmed,
                                      clock=due_time)
                adopt_schedule(connection, task_id, source_id, item, annual["existing_due"] if annual and due is None else due)
                self._mark_approved(connection, source_id, position)
                approved += 1
            if approved:
                self._finish_source(connection, source_id)
        if approved:
            self.collect_attachment_objects()
        return approved

    def register_source_manually(self, source_id: int, title: str, due: str | None = None,
                                 position: int | None = None, *, annual_choice=Ellipsis, due_time: str | None = None,
                                 category: str | None = None, importance: int = 0, memo: str | None = None,
                                 actor: str | None = None, finish: bool = True) -> bool:
        from . import annual_intake
        from .task_semantics import proposal_deadline

        title, due = _title(title), _date(due)
        with self._write() as connection:
            state = connection.execute(
                "SELECT state FROM ai_registration_requests WHERE id=? AND state IN ('pending','ready')", (source_id,)
            ).fetchone()
            if state is None:
                return False
            proposals = self._proposals(connection, source_id)
            if position is None:
                if proposals and state[0] == "ready":  # a pending source with old proposals was moved back by migrate_legacy_analysis
                    raise ValueError("직접 등록할 AI 제안을 선택하세요.")
            elif type(position) is not int or not 0 <= position < len(proposals):
                raise ValueError("직접 등록할 AI 제안을 선택하세요.")
            elif proposals[position]["approved"]:
                return False
            annual = annual_intake.choose(self, source_id, title, due, None, position, annual_choice)
            if annual:
                task_id = annual_intake.register(self, connection, annual, source_id, title, due, position=position)
            else:
                task_id = self._add_source_task(connection, source_id, title, due, position=position)
            self._manual_extras(connection, task_id, due, due_time, category, importance, memo)
            if not annual or not annual["existing_due"] or due is not None and due != annual["existing_due"]:
                proposal_deadline(connection, task_id, source_id, proposals[position] if position is not None else {},
                                  due, corrected=True)
            if position is not None:
                self._mark_approved(connection, source_id, position)
            if finish:  # False: more tasks of the same text follow (the caller finishes with the last one)
                self._finish_source(connection, source_id)
            self._record_registration(connection, task_id, actor)
        self.collect_attachment_objects()
        return True

    def dismiss_source(self, source_id: int) -> bool:
        changed = self._connection.execute(
            "UPDATE ai_registration_requests SET state='dismissed',failed=0 "
            "WHERE id=? AND state IN ('pending','ready')", (source_id,)
        ).rowcount == 1
        if changed:
            self.collect_attachment_objects()
        return changed

    def restore_source(self, source_id: int) -> bool:
        """Put an excluded material back among the unprocessed ones."""
        with self._write() as db:
            return db.execute(
                "UPDATE ai_registration_requests SET state='pending',failed=0 WHERE id=? AND state='dismissed' "
                "AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=?)", (source_id, source_id)
            ).rowcount == 1

    def delete_dismissed_source(self, source_id: int) -> bool:
        """Permanently remove an excluded material's text and attachments (the row stays as a deleted marker)."""
        with self._write() as db:
            if not db.execute(
                "SELECT 1 FROM ai_registration_requests r WHERE r.id=? AND r.state='dismissed' "
                "AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id) "
                "AND NOT EXISTS (SELECT 1 FROM ai_task_sources l WHERE l.request_id=r.id)", (source_id,)
            ).fetchone():
                return False
            db.execute("DELETE FROM ai_registration_images WHERE request_id=?", (source_id,))
            db.execute("DELETE FROM ai_registration_documents WHERE request_id=?", (source_id,))
            db.execute("UPDATE ai_registration_requests SET input='',memo='' WHERE id=?", (source_id,))
            db.execute("INSERT INTO ai_deleted_sources(request_id,deleted_utc) VALUES (?,?)", (source_id, _utc_now()))
        self.collect_attachment_objects()
        return True

    def collect_attachment_objects(self, *, sweep=False) -> bool:
        try:
            attachments.collect(self, sweep=sweep)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            # Deletion is already committed. A concurrent backup or a later
            # successful run can finish the unreferenced file cleanup.
            return False
        return True


def _has_column(connection, table, column):
    return any(row[1] == column for row in connection.execute(f"PRAGMA table_info({table})"))


def _receipt_lines(raw, codex_wire):
    """Titles and due dates of a saved, never replayed AI response; the raw start is kept when it cannot be read."""
    try:
        if codex_wire:
            from .codex_registration import parse_saved_receipt
            parsed = parse_saved_receipt(raw, lenient=True)
        else:
            from .claude import parse_receipt
            parsed = parse_receipt(raw, lenient=True)
        rows = [f"- {item['title']} (마감 {item.get('due_date') or '없음'})" for item in parsed["tasks"]]
        return rows or ["- 저장된 AI 응답에 업무 제안이 없었음"]
    except Exception:
        return ["- 저장된 AI 응답을 읽지 못함. 응답 앞부분: " + " ".join(raw.split())[:500]]


def _normalize_proposals(proposals: Iterable[Mapping]) -> list[
    tuple[str, str | None, int, str | None, dict | None, tuple[str, str] | None, tuple[str, str] | None, dict | None]
]:
    results = []
    seen = set()
    for proposal in proposals:
        if len(results) >= 20:
            raise ValueError("AI 제안은 최대 20건입니다.")
        title = _title(proposal["title"])
        due = _date(proposal["due_date"])
        raw_status = proposal["date_status"]
        if raw_status not in _DATE_STATUS:
            raise ValueError("AI 제안의 날짜 상태를 확인하세요.")
        status = _DATE_STATUS.index(raw_status)
        evidence = proposal["date_evidence"]
        if evidence is not None:
            evidence = _bounded(evidence, 300, "날짜 근거", nonempty=True).strip()
        dated = raw_status in ("explicit", "inferred")
        if dated != (due is not None) or (dated and not evidence) or (raw_status == "none" and evidence is not None):
            raise ValueError("AI 제안의 날짜와 근거를 확인하세요.")
        if (title, due) in seen:
            raise ValueError("제목과 날짜가 같은 제안이 반복되었습니다.")
        seen.add((title, due))
        details = normalize_details(dict(proposal, due_date=due, date_status=raw_status))
        category = _category_fields(proposal.get("category"), proposal.get("category_evidence"))
        section = group_proposal_fields(proposal.get("group_label"), proposal.get("group_evidence"))
        results.append((title, due, status, evidence, details, category, section, normalize_schedule(proposal.get("schedule"))))
    return results


def _response_metadata(parsed: Mapping):
    document = parsed.get("document")
    if document is not None:
        document = (
            _bounded(document["number"], 160, "문서 번호", nonempty=True).strip() if document["number"] is not None else None,
            _bounded(document["sender"], 160, "발신처", nonempty=True).strip() if document["sender"] is not None else None,
            _date(document["issued"]),
            _bounded(document["evidence"], 300, "문서 근거", nonempty=True).strip(),
        )
        if document[:3] == (None, None, None):
            raise ValueError("문서 식별 제안을 확인하세요.")
    reason = parsed.get("no_action_required")
    if reason is not None:
        if isinstance(reason, Mapping):
            reason = reason["reason"]
        reason = _bounded(reason, 300, "참고 사유", nonempty=True).strip()
        if parsed["tasks"]:
            raise ValueError("참고 자료에는 등록 제안을 함께 둘 수 없습니다.")
    return document, reason


def _documents(documents: Iterable[Mapping]) -> list[dict]:
    results = []
    for doc in documents:
        name = _bounded(doc["file_name"], 255, "파일 이름", nonempty=True)
        if Path(name).name != name or "/" in name or "\\" in name or any(ord(char) < 32 for char in name):
            raise ValueError("파일 이름을 확인하세요.")
        data = doc["data"]
        if not isinstance(data, (bytes, bytearray)) or not 0 < len(data) <= MAX_DOCUMENT_BYTES:
            raise ValueError("문서 한 개의 파일 크기는 최대 20MB입니다.")
        status = doc["status"]
        extraction = _bounded(doc.get("extracted_text", ""), 32_000, "문서 추출 결과")
        detail = _bounded(doc.get("detail", ""), 1000, "문서 상태 설명")
        if status not in ("extracted", "partial", "unprocessed") or (status == "unprocessed") != (not extraction.strip()):
            raise ValueError("문서의 추출 상태를 확인하세요.")
        results.append({"file_name": name, "data": bytes(data), "extracted_text": extraction,
                        "status": status, "detail": detail})
        if len(results) > MAX_DOCUMENTS:
            raise ValueError("첨부 문서는 자료마다 최대 4개입니다.")
    return results
