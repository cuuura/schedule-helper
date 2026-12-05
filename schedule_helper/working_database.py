"""Locked selection of a restored working database without replacing the original."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from typing import Callable, Iterator

from .desktop_lock import database_lock
from .waiting import recheck_clock

_PROFILE_FILE = "working-database.json"
_PROFILE_LOCK = "working-database-profile"


@dataclass(frozen=True)
class WorkingDatabase:
    path: Path
    adopt: Callable[[Path], None] | None


def _selected_path(default: Path, pointer: Path) -> Path:
    if not pointer.exists():
        return default
    try:
        raw = json.loads(pointer.read_text(encoding="utf-8"))
        location = raw["database"]
        if not isinstance(location, str) or not Path(location).is_absolute():
            raise ValueError("invalid working database path")
        selected = Path(location).resolve()
        if not selected.is_file():
            raise FileNotFoundError(selected)
        return selected
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise OSError("선택한 복원 DB를 열 수 없습니다. 원래 DB는 --db 옵션으로 별도로 열 수 있습니다.") from error


def _validate_selected(candidate: Path) -> None:
    if not candidate.is_file():
        raise FileNotFoundError("복원 파일을 찾을 수 없습니다.")
    try:
        with closing(sqlite3.connect(candidate.as_uri() + "?mode=ro", uri=True, timeout=5)) as database:
            validate_workspace_snapshot(database)
    except sqlite3.Error as error:
        raise ValueError("복원 파일을 올바른 SQLite 데이터베이스로 읽을 수 없습니다.") from error


def validate_workspace_snapshot(database: sqlite3.Connection, *, full: bool = False) -> None:
    pragma = "PRAGMA integrity_check" if full else "PRAGMA quick_check"
    if database.execute(pragma).fetchall() != [("ok",)]:
        raise ValueError("SQLite 무결성을 확인하지 못했습니다.")
    if database.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("복원 파일의 연결된 업무 정보가 올바르지 않습니다.")
    objects = dict(database.execute("SELECT name,type FROM sqlite_master"))
    columns = {entry[1] for entry in database.execute("PRAGMA table_info(tasks)")}
    if objects.get("tasks") != "table" or not {"id", "title", "created_at", "reminder_at", "completed_at"} <= columns:
        raise ValueError("스케쥴 헬퍼 업무 데이터베이스를 선택하세요.")
    try:
        for (_, title, created, reminder, completed) in database.execute(
            "SELECT id,title,created_at,reminder_at,completed_at FROM tasks"
        ):
            if not isinstance(title, str) or not title.strip() or created is None:
                raise ValueError("업무 이름 또는 등록 시각을 읽을 수 없습니다.")
            for value in (created, reminder, completed):
                if value is not None and datetime.fromisoformat(value).utcoffset() is None:
                    raise ValueError("업무 시각에 시간대가 없습니다.")
        for table, fields in {
            "task_deadlines": ("due_date",), "task_plan": ("internal_due",),
            "task_board": ("recheck_date",), "academic_events": ("day",),
            "annual_observations": ("observed",),
        }.items():
            if table not in objects:
                continue
            if objects[table] != "table":
                raise ValueError(f"{table} 항목을 테이블로 읽을 수 없습니다.")
            for field in fields:
                for (value,) in database.execute(f"SELECT {field} FROM {table} WHERE {field} IS NOT NULL"):
                    if date.fromisoformat(value).isoformat() != value:
                        raise ValueError(f"{table} 날짜를 읽을 수 없습니다.")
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
        raise ValueError("복원 파일에 앱에서 읽을 수 없는 업무 또는 날짜가 있습니다.") from error


def _write_choice(pointer: Path, candidate: Path) -> None:
    with tempfile.NamedTemporaryFile(
        dir=pointer.parent, prefix=".working-database-", suffix=".tmp", delete=False, mode="w", encoding="utf-8"
    ) as stream:
        staged = Path(stream.name)
        try:
            json.dump({"database": str(candidate)}, stream, ensure_ascii=False)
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


@contextmanager
def working_database(default: Path, explicit: Path | None = None) -> Iterator[WorkingDatabase]:
    """Hold the native application lock across the full use of the selected DB.

    Ordinary launches also take a profile lock, preventing concurrent selection
    and updates to the canonical startup path. Explicit launches never read or
    change that profile and continue to lock the supplied database independently.
    """
    if explicit is not None:
        path = explicit.expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        with database_lock(path):
            yield WorkingDatabase(path, None)
        return

    default = default.expanduser().resolve()
    default.parent.mkdir(parents=True, exist_ok=True)
    pointer = default.parent / _PROFILE_FILE
    with database_lock(default.parent / _PROFILE_LOCK):
        path = _selected_path(default, pointer)
        with database_lock(path):
            def adopt_restored(candidate: Path) -> None:
                candidate = candidate.expanduser().resolve()
                if candidate == path:
                    raise ValueError("현재 업무 DB와 다른 복원 파일을 선택하세요.")
                with database_lock(candidate):
                    _validate_selected(candidate)
                    _write_choice(pointer, candidate)

            yield WorkingDatabase(path, adopt_restored)
