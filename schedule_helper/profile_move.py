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
IMPORT_MARKER = "previous-data-import.json"
LOG_NAME = "data-move.log"
# Tables the user fills by hand.  Rows seeded on first creation (settings, schedule defaults) are deliberately absent.
_USER_TABLES = ("tasks", "recurrence_rules", "habit_proposals", "ai_registration_requests",
                "history_import_drafts", "task_history", "workspace_chat")


def log(step: str, status: str, detail: str = "") -> None:
    """One tab-separated line in ``logs\\data-move.log``; never raises."""
    try:
        path = app_paths.logs_dir() / LOG_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        clean = " ".join(str(detail).split())
        with open(path, "a", encoding="utf-8", errors="replace") as handle:
            handle.write(f"{stamp}\t{step}\t{status}\t{clean}\n")
    except Exception:  # noqa: BLE001
        pass


def _same_path(first: Path, second: Path) -> bool:
    """True when both spellings name the same file or folder (junctions, 8.3 names, case, redirections)."""
    first, second = Path(first), Path(second)
    try:
        if first.exists() and second.exists():
            return os.path.samefile(first, second)
    except OSError:
        pass
    try:
        return os.path.normcase(first.resolve(strict=False)) == os.path.normcase(second.resolve(strict=False))
    except (OSError, RuntimeError, ValueError):
        return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def needs_move(new_default: Path, previous_root: Path | None) -> bool:
    if previous_root is None or not (previous_root / app_paths.DATA).is_dir():
        return False
    if (previous_root / app_paths.MOVED_MARKER).exists():
        return False
    return not new_default.exists() and not (new_default.parent / _POINTER).exists()


def log_skip(new_default: Path, previous_root: Path | None) -> None:
    """Why no move happens although the new default database is missing (called only in that case)."""
    if previous_root is None:
        return
    if not (previous_root / app_paths.DATA).is_dir():
        reason = "no-old-data"
    elif (previous_root / app_paths.MOVED_MARKER).exists():
        reason = "marker"
    elif (new_default.parent / _POINTER).exists():
        reason = "pointer"
    else:
        return
    log("move-check", "skip", f"{reason} old={previous_root} new={new_default}")


def _read_pointer(pointer: Path) -> dict | None:
    try:
        state = json.loads(pointer.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) and isinstance(state.get("database"), str) else None


def needs_repair(new_default: Path, previous_root: Path | None) -> bool:
    """An earlier release recorded a pointer to the old database instead of copying it: the new default is missing."""
    if previous_root is None or new_default.exists():
        return False
    old_default = previous_root / app_paths.DATA / app_paths.DEFAULT_DB_NAME
    state = _read_pointer(new_default.parent / _POINTER)
    if state is None or state.get(_PENDING) or not old_default.is_file():
        return False
    location = Path(state["database"])
    return location.is_absolute() and _same_path(location, old_default)


def _copy_tree(source: Path, target: Path) -> int:
    """Copy missing files (never overwrite) and verify the size of each file copied here; returns copied + already present."""
    count = 0
    for path in source.rglob("*"):
        destination = target / path.relative_to(source)
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif path.is_file() and not path.name.endswith(".lock"):
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                # The new app may already have written/backed up a file of the same name: keep it, never fail on it.
                if destination.stat().st_size != path.stat().st_size:
                    log("move", "skip", f"exists {destination}")
            else:
                shutil.copy2(path, destination)
                if destination.stat().st_size != path.stat().st_size:
                    raise OSError(f"복사본 크기가 원본과 다릅니다. {destination}")
            count += 1
    return count


def _table_counts(connection: sqlite3.Connection) -> dict[str, int]:
    names = [row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in names}


def _stage_database(source: Path, folder: Path) -> tuple[Path, dict[str, int]]:
    """SQLite backup API into a staged file next to the target and verify it; the caller publishes or removes it."""
    with tempfile.NamedTemporaryFile(dir=folder, prefix=".moving-", suffix=".db", delete=False) as staged:
        temporary = Path(staged.name)
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=10)) as original:
            with closing(sqlite3.connect(temporary)) as copied:
                original.backup(copied)
                copied.execute("PRAGMA journal_mode=DELETE")
                if copied.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise ValueError("옮긴 업무 DB의 무결성 검사에 실패했습니다.")
                counts = _table_counts(original)
                if counts != _table_counts(copied):
                    raise ValueError("옮긴 업무 DB의 항목 수가 원본과 다릅니다.")
        return temporary, counts
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _copy_database(source: Path, target: Path) -> dict[str, int]:
    """Stage, verify, then publish atomically as ``target`` (an existing target is replaced).  Returns table counts."""
    temporary, counts = _stage_database(source, target.parent)
    try:
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return counts


def _write_json(path: Path, state: dict) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".working-database-", suffix=".tmp", delete=False,
                                     mode="w", encoding="utf-8") as stream:
        staged = Path(stream.name)
        json.dump(state, stream, ensure_ascii=False)
        stream.write("\n")
    os.replace(staged, path)


def move_previous_profile(new_default: Path, previous_root: Path, *, repair: bool = False) -> str:
    """Copy data, backups, logs from ``previous_root`` to the new root.  Returns a notice ("" when nothing moved).

    Raises OSError/ValueError (the start-up failure dialog shows it) when the old workspace is in use or a copy fails
    verification; the old folder is never modified except for the final marker file.  ``repair`` redoes a move that
    an earlier release recorded as a bare pointer: the old default is always copied and the pointer is rewritten.
    """
    old_data = previous_root / app_paths.DATA
    new_data = new_default.parent
    new_root = new_data.parent
    pointer = old_data / _POINTER
    old_default = old_data / app_paths.DEFAULT_DB_NAME
    chosen: Path | None = None
    state: dict = {}
    if pointer.exists():
        if repair:
            state = _read_pointer(pointer) or {}
        else:
            state = json.loads(pointer.read_text(encoding="utf-8"))
            location = Path(state["database"])
            if not location.is_absolute():
                raise ValueError(f"이전 업무 DB 선택 기록의 경로가 올바르지 않습니다. {pointer}")
            if not _same_path(location, old_default):
                chosen = location  # the user picked a workspace elsewhere (even in the same folder): it stays there
                log("move-check", "ok", f"pointer-elsewhere {location}")
            else:
                log("move-check", "ok", f"pointer-same {location} == {old_default}")
    if chosen is None and not old_default.is_file():
        if pointer.exists() and not repair:
            log("move", "skip", f"pointer targets the old data but {old_default} is missing")
        return ""
    new_data.mkdir(parents=True, exist_ok=True)
    log("move", "ok", f"start repair={repair} old={previous_root} new={new_root}")
    counts: dict[str, int] = {}
    files = 0
    try:
        with database_lock(old_data / "working-database-profile"):
            if chosen is None:
                with database_lock(old_default):
                    counts = _move_default(old_data, old_default, new_data, new_default, state)
                if repair and not (_read_pointer(new_data / _POINTER) or {}).get(_PENDING):
                    _write_json(new_data / _POINTER, {"database": str(new_default)})
            else:
                _write_json(new_data / _POINTER, {"database": str(chosen)})
            old_logs = previous_root / app_paths.LOGS
            if old_logs.is_dir():
                files = _copy_tree(old_logs, new_root / app_paths.LOGS)
    except (OSError, ValueError) as error:
        log("move", "fail", f"{type(error).__name__} {error}")
        if isinstance(error, ValueError):
            raise
        raise OSError(f"이전 위치의 업무 데이터를 새 위치로 옮기지 못했습니다. 이전 위치를 쓰는 앱을 모두 닫고 다시 실행하세요. "
                      f"({previous_root}) {error}") from error
    log("move", "ok", f"done logs={files} tables={json.dumps(counts, ensure_ascii=False)}")
    _write_marker(previous_root, new_root)
    return (f"업무 데이터를 앱 폴더로 {'다시 ' if repair else ''}옮겼습니다. {new_root}\n"
            f"이전 복사본은 지우지 않고 그대로 남겨 두었습니다. {previous_root}")


def _write_marker(previous_root: Path, new_root: Path) -> None:
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    (previous_root / app_paths.MOVED_MARKER).write_text(
        f"{stamp}\n이 폴더의 업무 데이터는 아래 위치로 옮겨졌습니다. 앞으로는 아래 위치를 사용합니다.\n{new_root}\n\n"
        "이 폴더는 옮기기 전의 복사본입니다. 지우지 않았으니 새 위치를 확인한 뒤 필요 없으면 직접 지우세요.\n",
        encoding="utf-8")


def _copy_side_files(old_data: Path, old_default: Path, new_data: Path, new_default: Path) -> int:
    """Attachments, automatic backups and migration leftovers (never overwrites); returns the copied file count."""
    count = 0
    attachments = old_data / "attachments"
    if attachments.is_dir():
        count += _copy_tree(attachments, new_data / "attachments")
    backups = old_data / (old_default.stem + "-automatic-backups")
    if backups.is_dir():
        count += _copy_tree(backups, app_paths.backup_directory(new_default))
    for extra in (*old_data.glob(f"{old_default.stem}.pre-python-migration-*.sqlite3"),
                  *old_data.glob(f"{old_default.stem}.restore-pending.sqlite3"), old_data / "profile-migration.json"):
        if extra.is_file():
            target = new_data / extra.name
            if not target.exists():
                shutil.copy2(extra, target)
                count += 1
    return count


def _move_default(old_data: Path, old_default: Path, new_data: Path, new_default: Path, state: dict) -> dict[str, int]:
    files = _copy_side_files(old_data, old_default, new_data, new_default)
    pending = state.get(_PENDING)
    counts = _copy_database(old_default, new_default)
    log("move", "ok", f"files={files}")
    if pending and (new_data / Path(pending).name).is_file():
        _write_json(new_data / _POINTER, {"database": str(new_default), _PENDING: str(new_data / Path(pending).name)})
    return counts


def _count_rows(database: Path, tables: tuple[str, ...]) -> dict[str, int]:
    """Row counts of the listed tables that exist (read-only; raises sqlite3.Error)."""
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5)) as connection:
        present = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return {name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                for name in tables if name in present}


def previous_data_offer(default: Path, previous_root: Path | None) -> dict | None:
    """``{"old": folder, "tasks": n}`` when the new default database is empty and the old location still holds tasks.

    Qt-free and side-effect free (databases are opened read-only), so the GUI can ask before opening anything.
    """
    try:
        if previous_root is None:
            return None
        default = Path(default).expanduser().resolve()
        old_default = previous_root / app_paths.DATA / app_paths.DEFAULT_DB_NAME
        if not old_default.is_file() or not default.is_file() or (default.parent / IMPORT_MARKER).exists():
            return None
        if _same_path(old_default, default):
            return None
        pointer = default.parent / _POINTER
        if pointer.exists() or pointer.is_symlink():
            state = _read_pointer(pointer)
            if state is None or state.get(_PENDING) or not Path(state["database"]).is_absolute():
                return None
            if not _same_path(Path(state["database"]), default):
                return None
        if sum(_count_rows(default, _USER_TABLES).values()) != 0:
            return None
        tasks = _count_rows(old_default, ("tasks",)).get("tasks", 0)
        if tasks < 1:
            return None
        log("import-offer", "ok", f"tasks={tasks} old={old_default} new={default}")
        return {"old": str(old_default.parent), "tasks": tasks}
    except (OSError, ValueError, sqlite3.Error) as error:
        log("import-offer", "fail", f"{type(error).__name__} {error}")
        return None


def record_import_decision(default: Path, decision: str) -> None:
    """Remember ``"imported"`` or ``"declined"`` so the question is not asked again."""
    _write_json(Path(default).parent / IMPORT_MARKER,
                {"decision": decision, "at": datetime.now().astimezone().isoformat(timespec="seconds")})


def decline_previous_data(default: Path) -> None:
    try:
        record_import_decision(default, "declined")
        log("import", "skip", "declined by the user")
    except OSError as error:
        log("import", "fail", f"declined marker not written: {error}")


def import_previous_data(default: Path, previous_root: Path) -> str:
    """Replace the empty new database with the old one (the new one is backed up first).  "" when no longer needed.

    Raises a Korean OSError when a database is in use; nothing has been replaced in that case.
    """
    offer = previous_data_offer(default, previous_root)
    if offer is None:
        return ""
    old_data = previous_root / app_paths.DATA
    old_default = old_data / app_paths.DEFAULT_DB_NAME
    new_data = default.parent
    backup = ""
    try:
        with database_lock(default), database_lock(old_default):
            folder = app_paths.backup_directory(default)
            folder.mkdir(parents=True, exist_ok=True)
            backup_path = folder / f"before-previous-import-{datetime.now().strftime('%Y%m%d-%H%M%S')}.sqlite3"
            with closing(sqlite3.connect(default, timeout=10)) as current:
                current.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                with closing(sqlite3.connect(backup_path)) as saved:
                    current.backup(saved)
                    if saved.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                        raise ValueError("지금 업무 DB의 백업 검사에 실패했습니다.")
            backup = str(backup_path)
            temporary, counts = _stage_database(old_default, new_data)
            try:
                for suffix in ("-wal", "-shm", "-journal"):
                    default.with_name(default.name + suffix).unlink(missing_ok=True)
                os.replace(temporary, default)
            finally:
                temporary.unlink(missing_ok=True)
            files = _copy_side_files(old_data, old_default, new_data, default)
            old_logs = previous_root / app_paths.LOGS
            if old_logs.is_dir():
                files += _copy_tree(old_logs, new_data.parent / app_paths.LOGS)
    except (OSError, sqlite3.Error) as error:
        log("import", "fail", f"{type(error).__name__} {error}")
        raise OSError(f"이전 업무를 가져오지 못했습니다. 이전 위치를 쓰는 앱을 모두 닫고 다시 실행하세요. 지금 업무 DB는 바뀌지 않았습니다. "
                      f"({previous_root}) {error}") from error
    record_import_decision(default, "imported")
    _write_json(new_data / _POINTER, {"database": str(default)})
    log("import", "ok", f"tasks={counts.get('tasks')} files={files} backup={backup}")
    return (f"이전 업무 {offer['tasks']}건을 가져왔습니다.\n지금까지의 업무 DB는 백업해 두었습니다. {backup}\n"
            f"이전 위치는 그대로 남겨 두었습니다. {previous_root}")
