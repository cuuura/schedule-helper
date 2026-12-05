"""Locked selection of a restored working database without replacing the original."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time
import json
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
from typing import Callable, Iterator

from ._desktop_schema import workspace_schema_plan
from .desktop_lock import database_lock
from .waiting import recheck_clock
from .workspace_settings import settings_table
from . import attachments

_PROFILE_FILE = "working-database.json"
_PROFILE_LOCK = "working-database-profile"
_MIGRATION_FILE = "profile-migration.json"


@dataclass(frozen=True)
class WorkingDatabase:
    path: Path
    adopt: Callable[[Path], None] | None
    create: bool = False
    remember_opened: Callable[[], None] | None = None


def recorded_database_path(pointer: Path) -> Path:
    raw = json.loads(pointer.read_text(encoding="utf-8"))
    location = raw["database"]
    if not isinstance(location, str) or not Path(location).is_absolute():
        raise ValueError("저장된 업무 DB 경로 형식이 올바르지 않습니다.")
    return Path(location)


def _selected_path(default: Path, pointer: Path) -> Path:
    if not pointer.exists() and not pointer.is_symlink():
        return default
    try:
        selected = recorded_database_path(pointer).resolve()
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        raise ValueError(f"업무 DB 선택 기록을 읽을 수 없습니다. {pointer}") from error
    if not selected.is_file():
        raise FileNotFoundError(f"선택한 업무 DB를 찾을 수 없습니다. {selected}")
    return selected


def _backup_history(default: Path) -> bool:
    directory = default.parent / (default.stem + "-automatic-backups")
    return (any(directory.glob("automatic-*.sqlite3"))
            or any(default.parent.glob(f"{default.stem}.pre-python-migration-*.sqlite3"))
            or any(default.with_name(default.name + suffix).exists() for suffix in ("-wal", "-journal", "-shm")))


def validate_existing_workspace(candidate: Path) -> None:
    if not candidate.is_file():
        raise FileNotFoundError(f"업무 DB를 찾을 수 없습니다. {candidate}")
    if candidate.stat().st_size == 0:
        raise ValueError(f"업무 DB에 저장 구조가 없습니다. {candidate}")
    try:
        with closing(sqlite3.connect(candidate.as_uri() + "?mode=ro", uri=True, timeout=5)) as database:
            validate_workspace_snapshot(database)
    except sqlite3.Error as error:
        raise ValueError(f"업무 DB를 올바른 SQLite 파일로 읽을 수 없습니다. {candidate}") from error


def _validate_schedule_settings(database: sqlite3.Connection) -> None:
    for key, value in database.execute(f"""
        SELECT key,value FROM {settings_table(database)}
        WHERE key IN ('work_end','notification_quiet_hours','notification_date_only_time') OR key GLOB 'workday_override:*'
    """):
        if key in {"work_end", "notification_date_only_time"}:
            recheck_clock(value)
        elif key == "notification_quiet_hours":
            if value:
                start, end = value.split("/")
                if not recheck_clock(start) or not recheck_clock(end) or start == end:
                    raise ValueError("조용한 시간의 시작과 종료 시각을 확인하세요.")
        else:
            day = key.split(":", 1)[1]
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError("날짜별 근무 예외를 읽을 수 없습니다.")
            if value not in {"holiday", "workday"} and not (value.startswith("short:") and recheck_clock(value[6:])):
                raise ValueError("날짜별 근무 예외의 종료 시각을 확인하세요.")


def validate_workspace_snapshot(database: sqlite3.Connection, *, full: bool = False) -> None:
    from .workspace_metadata import validate_workspace_metadata

    from .recurrence_schedule import validate_schema as validate_recurrences
    pragma = "PRAGMA integrity_check" if full else "PRAGMA quick_check"
    if database.execute(pragma).fetchall() != [("ok",)]:
        raise ValueError("SQLite 무결성을 확인하지 못했습니다.")
    if database.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("복원 파일의 연결된 업무 정보가 올바르지 않습니다.")
    objects, _, _ = workspace_schema_plan(database)
    if "tasks" not in objects:
        raise ValueError("스케쥴 헬퍼 업무 데이터베이스를 선택하세요.")
    attachments.validate(database)
    try:
        from .task_recommendations import validate_task_schedules

        validate_task_schedules(database)
        validate_workspace_metadata(database)
        validate_recurrences(database, objects)
        if "sample_settings" in objects or "workspace_settings" in objects:
            _validate_schedule_settings(database)
        for (_, title, created, reminder, completed) in database.execute(
            "SELECT id,title,created_at,reminder_at,completed_at FROM tasks"
        ):
            if not isinstance(title, str) or not title.strip() or created is None:
                raise ValueError("업무 이름 또는 등록 시각을 읽을 수 없습니다.")
            for value in (created, reminder, completed):
                if value is not None and datetime.fromisoformat(value).utcoffset() is None:
                    raise ValueError("업무 시각에 시간대가 없습니다.")
        for table, fields in {
            "task_deadlines": ("due_date",), "task_plan": ("internal_due",), "task_deadline_data": ("estimated_due",),
            "task_board": ("recheck_date",), "academic_events": ("day",),
            "academic_impact_reviews": ("old_day", "new_day", "prior_due"),
            "annual_observations": ("observed",),
            "annual_preparations": ("preparation_date",),
            "annual_source_conversions": ("preparation_date",),
            "recurrence_rules": ("first_date",), "recurrence_occurrences": ("occurrence_date",),
            "habit_reminder_occurrences": ("local_day",),
            "ai_registration_items": ("due_date",), "ai_document_suggestions": ("issued",),
            "source_document_keys": ("issued",),
        }.items():
            if table not in objects:
                continue
            columns = {entry[1] for entry in database.execute(f"PRAGMA table_info({table})")}
            for field in fields:
                if field not in columns:  # Older AI proposal rows have no date column.
                    continue
                for (value,) in database.execute(f"SELECT {field} FROM {table} WHERE {field} IS NOT NULL"):
                    if date.fromisoformat(value).isoformat() != value:
                        raise ValueError(f"{table} 날짜를 읽을 수 없습니다.")
        if "task_plan" in objects:
            for (value,) in database.execute("SELECT due_time FROM task_plan WHERE due_time IS NOT NULL"):
                if time.fromisoformat(value).strftime("%H:%M") != value:
                    raise ValueError("업무 마감 시각을 읽을 수 없습니다.")
        for table, column in (
            ("reminder_checkpoint", "through_utc"), ("missed_reminders", "reminder_utc"),
            ("notification_dispatch", "intended_utc"), ("notification_snoozes", "due_utc"),
            ("command_batches", "created_utc"), ("command_receipts", "received_utc"),
            ("change_transactions", "occurred_utc"),
        ):
            if table in objects:
                for (value,) in database.execute(f"SELECT {column} FROM {table}"):
                    if datetime.fromisoformat(value).utcoffset() is None:
                        raise ValueError("알림 시각에 시간대가 없습니다.")
        command_tables = {"command_batches", "command_items", "command_receipts", "task_change_versions", "change_transactions", "change_log"}
        if command_tables & objects.keys():
            if not command_tables <= objects.keys() or database.execute("""SELECT 1 FROM change_log
                WHERE schema_version<>1 OR entity_kind NOT IN ('task','category','habit','repeat')
                    OR NOT COALESCE(json_valid(before_json),0) OR NOT COALESCE(json_valid(after_json),0)
                    OR json_type(before_json) NOT IN ('object','null') OR json_type(after_json) NOT IN ('object','null')
                LIMIT 1""").fetchone():
                raise ValueError("변경 이력의 구조를 확인할 수 없습니다.")
        if "waiting_recheck_times" in objects:
            if objects["waiting_recheck_times"] != "table":
                raise ValueError("대기 재확인 시각 테이블을 읽을 수 없습니다.")
            for clock, revision, active_revision, state, day, completed, stored_archive, archived in database.execute("""
                SELECT w.local_time,w.revision,b.waiting_revision,b.state,b.recheck_date,t.completed_at,
                    w.archived,EXISTS(SELECT 1 FROM task_archive a WHERE a.task_id=w.task_id)
                FROM waiting_recheck_times w LEFT JOIN task_board b ON b.task_id=w.task_id
                LEFT JOIN tasks t ON t.id=w.task_id
                """):
                if (not recheck_clock(clock) or not revision or revision != active_revision
                        or state != "기다리는 중" or day is None or completed is not None
                        or stored_archive != archived):
                    raise ValueError("현재 대기 업무와 재확인 시각이 일치하지 않습니다.")
    except (sqlite3.Error, TypeError, ValueError) as error:
        raise ValueError("복원 파일에 앱에서 읽을 수 없는 업무, 날짜 또는 설정이 있습니다.") from error


def _write_choice(pointer: Path, candidate: Path) -> None:
    _write_profile_state(pointer, {"database": str(candidate)})


def _write_profile_state(pointer: Path, state: dict) -> None:
    with tempfile.NamedTemporaryFile(
        dir=pointer.parent, prefix=".working-database-", suffix=".tmp", delete=False, mode="w", encoding="utf-8"
    ) as stream:
        staged = Path(stream.name)
        try:
            json.dump(state, stream, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            staged.unlink(missing_ok=True)
            raise
    try:
        os.replace(staged, pointer)
    finally:
        staged.unlink(missing_ok=True)


def _migrate_legacy_profile(legacy: Path, target: Path) -> None:
    from .desktop_store import DesktopStore

    with database_lock(legacy.parent / _PROFILE_LOCK):
        pointer = legacy.parent / _PROFILE_FILE
        source = _selected_path(legacy, pointer)
        journal = target.parent / _MIGRATION_FILE
        previous_migration = _migration_state(target)
        if previous_migration and previous_migration["state"] == "published":
            raise FileNotFoundError(f"이전이 끝난 업무 DB를 찾을 수 없습니다. {target}")
        if previous_migration and Path(previous_migration["source"]) != source:
            raise ValueError(f"이전 중이던 원본과 현재 선택한 원본이 다릅니다. {previous_migration['source']}")
        if not source.exists():
            if previous_migration or _backup_history(source):
                raise FileNotFoundError(f"이전 업무 DB를 찾을 수 없습니다. {source}")
            return
        if source == target:
            return
        state = {"version": 1, "source": str(source), "state": "copying"}
        _write_profile_state(journal, state)
        with database_lock(source), database_lock(target):
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".profile-migration-",
                                             suffix=".db", delete=False) as staged:
                temporary = Path(staged.name)
            previous = None
            try:
                with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
                    with closing(sqlite3.connect(temporary)) as copied:
                        original.backup(copied)
                        copied.execute("PRAGMA journal_mode=DELETE")
                        attachments.snapshot_bytes(copied, source)
                        validate_workspace_snapshot(copied, full=True)
                with DesktopStore(temporary, product_profile=True, file_attachments=False) as migrated:
                    previous = migrated.migration_backup
                with closing(sqlite3.connect(temporary.as_uri() + "?mode=ro", uri=True)) as checked:
                    validate_workspace_snapshot(checked, full=True)
                with temporary.open("rb") as raw:
                    state["sha256"] = hashlib.file_digest(raw, "sha256").hexdigest()
                state["state"] = "verified"
                _write_profile_state(journal, state)
                if os.name == "nt":
                    temporary.rename(target)
                else:
                    os.link(temporary, target)
                _write_profile_state(journal, dict(state, state="published"))
            finally:
                temporary.unlink(missing_ok=True)
                if previous is not None:
                    previous.unlink(missing_ok=True)


def _migration_state(target: Path) -> dict | None:
    journal = target.parent / _MIGRATION_FILE
    if not journal.exists() and not journal.is_symlink():
        return None
    try:
        state = json.loads(journal.read_text(encoding="utf-8"))
        if (not isinstance(state, dict) or state.get("version") != 1
                or state.get("state") not in ("copying", "verified", "published")
                or not isinstance(state.get("source"), str) or not Path(state["source"]).is_absolute()):
            raise ValueError("잘못된 이전 기록")
    except (OSError, ValueError) as error:
        raise ValueError(f"업무 DB 이전 기록 형식을 확인할 수 없습니다. {journal}") from error
    return state


def _finish_interrupted_migration(target: Path) -> None:
    state = _migration_state(target)
    if state is None:
        return
    if state.get("state") == "published":
        return
    if state.get("state") != "verified":
        raise ValueError("이전 중 나타난 새 업무 DB를 자동으로 선택할 수 없습니다.")
    with database_lock(target), target.open("rb") as raw:
        if hashlib.file_digest(raw, "sha256").hexdigest() != state.get("sha256"):
            raise ValueError("이전을 재개하기 전에 새 DB와 검증한 사본이 일치하는지 확인하세요.")
        validate_existing_workspace(target)
        _write_profile_state(target.parent / _MIGRATION_FILE, dict(state, state="published"))


@contextmanager
def working_database(default: Path, explicit: Path | None = None, *, legacy: Path | None = None) -> Iterator[WorkingDatabase]:
    """Hold the native application lock across the full use of the selected DB.

    Ordinary launches also take a profile lock, preventing concurrent selection
    and updates to the canonical startup path. Explicit launches never read or
    change that profile and continue to lock the supplied database independently.
    """
    if explicit is not None:
        path = explicit.expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"지정한 업무 DB를 찾을 수 없습니다. {path}")
        with database_lock(path):
            yield WorkingDatabase(path, None)
        return

    default = default.expanduser().resolve()
    default.parent.mkdir(parents=True, exist_ok=True)
    pointer = default.parent / _PROFILE_FILE
    with database_lock(default.parent / _PROFILE_LOCK):
        unselected = not pointer.exists() and not pointer.is_symlink()
        if unselected and not default.exists() and _backup_history(default):
            raise FileNotFoundError(f"기존 백업은 있지만 업무 DB를 찾을 수 없습니다. {default}")
        if legacy is not None and unselected and not default.exists():
            legacy = legacy.expanduser().resolve()
            if legacy.parent != default.parent and legacy.parent.is_dir():
                _migrate_legacy_profile(legacy, default)
            elif (default.parent / _MIGRATION_FILE).exists():
                raise FileNotFoundError(f"이전 중이던 업무 DB의 폴더를 찾을 수 없습니다. {legacy.parent}")
        if legacy is not None and unselected and default.exists():
            _finish_interrupted_migration(default)
        path = _selected_path(default, pointer)
        with database_lock(path):
            def remember_opened() -> None:
                if unselected:
                    _write_choice(pointer, path)

            def adopt_restored(candidate: Path) -> None:
                candidate = candidate.expanduser().resolve()
                if candidate == path:
                    raise ValueError("현재 업무 DB와 다른 복원 파일을 선택하세요.")
                with database_lock(candidate):
                    validate_existing_workspace(candidate)
                    _write_choice(pointer, candidate)

            yield WorkingDatabase(path, adopt_restored, create=unselected and not path.exists(),
                                  remember_opened=remember_opened)
