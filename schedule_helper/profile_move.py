r"""One-time move of the old ``%LOCALAPPDATA%\ScheduleHelper`` data next to the exe (never deletes the old copy)."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from . import app_paths
from .desktop_lock import database_lock

_POINTER = "working-database.json"
_PENDING = "pending_restore"


def needs_move(new_default: Path, previous_root: Path | None) -> bool:
    if previous_root is None or not (previous_root / app_paths.DATA).is_dir():
        return False
    if (previous_root / app_paths.MOVED_MARKER).exists():
        return False
    return not new_default.exists() and not (new_default.parent / _POINTER).exists()


def _copy_tree(source: Path, target: Path) -> int:
    """Copy missing files (never overwrite) and verify every file size; returns the file count."""
    count = 0
    for path in source.rglob("*"):
        destination = target / path.relative_to(source)
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif path.is_file() and not path.name.endswith(".lock"):
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                shutil.copy2(path, destination)
            if destination.stat().st_size != path.stat().st_size:
                raise OSError(f"복사본 크기가 원본과 다릅니다. {destination}")
            count += 1
    return count


def _table_counts(connection: sqlite3.Connection) -> dict[str, int]:
    names = [row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in names}


def _copy_database(source: Path, target: Path) -> None:
    """SQLite backup API into a staged file, verify, then publish atomically as ``target``."""
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".moving-", suffix=".db", delete=False) as staged:
        temporary = Path(staged.name)
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=10)) as original:
            with closing(sqlite3.connect(temporary)) as copied:
                original.backup(copied)
                copied.execute("PRAGMA journal_mode=DELETE")
                if copied.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise ValueError("옮긴 업무 DB의 무결성 검사에 실패했습니다.")
                if _table_counts(original) != _table_counts(copied):
                    raise ValueError("옮긴 업무 DB의 항목 수가 원본과 다릅니다.")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _write_json(path: Path, state: dict) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".working-database-", suffix=".tmp", delete=False,
                                     mode="w", encoding="utf-8") as stream:
        staged = Path(stream.name)
        json.dump(state, stream, ensure_ascii=False)
        stream.write("\n")
    os.replace(staged, path)


def move_previous_profile(new_default: Path, previous_root: Path) -> str:
    """Copy data, backups, logs from ``previous_root`` to the new root.  Returns a notice ("" when nothing moved).

    Raises OSError/ValueError (the start-up failure dialog shows it) when the old workspace is in use or a copy fails
    verification; the old folder is never modified except for the final marker file.
    """
    old_data = previous_root / app_paths.DATA
    new_data = new_default.parent
    new_root = new_data.parent
    pointer = old_data / _POINTER
    old_default = old_data / app_paths.DEFAULT_DB_NAME
    chosen: Path | None = None
    state: dict = {}
    if pointer.exists():
        state = json.loads(pointer.read_text(encoding="utf-8"))
        location = Path(state["database"])
        if not location.is_absolute():
            raise ValueError(f"이전 업무 DB 선택 기록의 경로가 올바르지 않습니다. {pointer}")
        if os.path.normcase(os.path.abspath(location.parent)) != os.path.normcase(os.path.abspath(old_data)):
            chosen = location  # the user picked a workspace elsewhere: it stays where it is
    if chosen is None and not old_default.is_file():
        return ""
    new_data.mkdir(parents=True, exist_ok=True)
    try:
        with database_lock(old_data / "working-database-profile"):
            if chosen is None:
                with database_lock(old_default):
                    _move_default(old_data, old_default, new_data, new_default, state)
            else:
                _write_json(new_data / _POINTER, {"database": str(chosen)})
            old_logs = previous_root / app_paths.LOGS
            if old_logs.is_dir():
                _copy_tree(old_logs, new_root / app_paths.LOGS)
    except OSError as error:
        raise OSError(f"이전 위치의 업무 데이터를 새 위치로 옮기지 못했습니다. 이전 위치를 쓰는 앱을 모두 닫고 다시 실행하세요. "
                      f"({previous_root}) {error}") from error
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    (previous_root / app_paths.MOVED_MARKER).write_text(
        f"{stamp}\n이 폴더의 업무 데이터는 아래 위치로 옮겨졌습니다. 앞으로는 아래 위치를 사용합니다.\n{new_root}\n\n"
        "이 폴더는 옮기기 전의 복사본입니다. 지우지 않았으니 새 위치를 확인한 뒤 필요 없으면 직접 지우세요.\n",
        encoding="utf-8")
    return (f"업무 데이터를 앱 폴더로 옮겼습니다. {new_root}\n"
            f"이전 복사본은 지우지 않고 그대로 남겨 두었습니다. {previous_root}")


def _move_default(old_data: Path, old_default: Path, new_data: Path, new_default: Path, state: dict) -> None:
    attachments = old_data / "attachments"
    if attachments.is_dir():
        _copy_tree(attachments, new_data / "attachments")
    backups = old_data / (old_default.stem + "-automatic-backups")
    if backups.is_dir():
        _copy_tree(backups, app_paths.backup_directory(new_default))
    for extra in (*old_data.glob(f"{old_default.stem}.pre-python-migration-*.sqlite3"),
                  *old_data.glob(f"{old_default.stem}.restore-pending.sqlite3"), old_data / "profile-migration.json"):
        if extra.is_file():
            target = new_data / extra.name
            if not target.exists():
                shutil.copy2(extra, target)
    pending = state.get(_PENDING)
    _copy_database(old_default, new_default)
    if pending and (new_data / Path(pending).name).is_file():
        _write_json(new_data / _POINTER, {"database": str(new_default), _PENDING: str(new_data / Path(pending).name)})
