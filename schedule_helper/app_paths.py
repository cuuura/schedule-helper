r"""Where the app keeps its data, backups and logs (Qt-free; the GUI and ``--mcp`` must resolve the same root).

Packaged app (frozen)::

    <exe folder>\data\      schedule.db, working-database.json, attachment objects, restore copies
    <exe folder>\backups\   automatic backups of the default workspace
    <exe folder>\logs\      errors.log, qt.log, crash-native.log, session.json, agent_setup.log, mcp-*.log

Order of precedence: ``SCHEDULEHELPER_HOME`` (any run) -> exe folder (frozen and writable) ->
``%LOCALAPPDATA%\ScheduleHelper`` (development runs, and the fallback when the exe folder is not writable).
The ``%LOCALAPPDATA%`` layout keeps the backup folder beside the database (``data\schedule-automatic-backups``).
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import sys
import tempfile

ENV_HOME = "SCHEDULEHELPER_HOME"
DATA, LOGS, BACKUPS = "data", "logs", "backups"
DEFAULT_DB_NAME = "schedule.db"
MOVED_MARKER = "moved-to-new-location.txt"
_writable_cache: dict[str, bool] = {}


@dataclass(frozen=True)
class Layout:
    root: Path
    data: Path
    logs: Path
    backups: Path | None   # None: backups stay beside the database (the %LOCALAPPDATA% layout)
    mode: str              # "env" | "exe" | "fallback" | "dev"
    reason: str            # a user-facing sentence for fallback / env overrides, else ""
    previous_root: Path | None  # the old %LOCALAPPDATA%\ScheduleHelper to move data from (exe mode only)


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def executable_folder() -> Path:
    return Path(sys.executable).resolve().parent


def local_root() -> Path:
    """The pre-1.0rc67 location (also the development and fallback location)."""
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ScheduleHelper"


def _legacy_logs() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path(os.environ.get("USERPROFILE") or Path.home()) / "AppData" / "Local")
    return Path(base) / "ScheduleHelper" / LOGS


def is_writable_folder(folder: Path) -> bool:
    key = str(folder).casefold()
    if key not in _writable_cache:
        try:
            with tempfile.NamedTemporaryFile(dir=folder, prefix=".write-test-"):
                pass
            _writable_cache[key] = True
        except OSError:
            _writable_cache[key] = False
    return _writable_cache[key]


def layout() -> Layout:
    override = os.environ.get(ENV_HOME)
    if override:
        root = Path(override).expanduser()
        return Layout(root, root / DATA, root / LOGS, root / BACKUPS, "env",
                      f"환경 변수 {ENV_HOME}로 지정한 폴더입니다.", None)
    if not frozen():
        legacy = local_root()
        return Layout(legacy, legacy / DATA, _legacy_logs(), None, "dev", "", None)
    folder = executable_folder()
    if is_writable_folder(folder):
        previous = local_root()
        return Layout(folder, folder / DATA, folder / LOGS, folder / BACKUPS, "exe", "",
                      previous if previous != folder else None)
    legacy = local_root()
    return Layout(legacy, legacy / DATA, _legacy_logs(), None, "fallback",
                  f"앱 폴더({folder})에 쓸 수 없어(예: Program Files 설치) 사용자 폴더에 저장합니다.", None)


def default_database_path() -> Path:
    return layout().data / DEFAULT_DB_NAME


def logs_dir() -> Path:
    return layout().logs


def backup_directory(database: Path) -> Path:
    """Automatic-backup folder of ``database``: ``<root>\\backups`` for the default workspace, else beside the file."""
    database = Path(database)
    found = layout()
    if found.backups is not None:
        try:
            if database.resolve() == (found.data / DEFAULT_DB_NAME).resolve():
                return found.backups
        except OSError:
            pass
    return database.parent / (database.stem + "-automatic-backups")


def describe() -> list[str]:
    """Lines for 설정 › 문제 해결 › 버전·저장소 진단."""
    found = layout()
    where = {"exe": "실행 파일 폴더", "env": f"환경 변수 {ENV_HOME}", "fallback": "사용자 폴더(대체 위치)",
             "dev": "사용자 폴더(개발 실행)"}[found.mode]
    backups = found.backups if found.backups is not None else found.data / "schedule-automatic-backups"
    lines = [f"데이터 위치  {where}\n저장소 폴더(data)  {found.data}\n백업 폴더  {backups}\n기록 폴더(logs)  {found.logs}"]
    if found.reason:
        lines.append(found.reason)
    if found.mode == "exe":
        lines.append("포터블은 폴더째 옮기면 업무 데이터도 함께 옮겨집니다. 업무 데이터와 기록은 앱 삭제 때 지워지지 않습니다.")
    return lines
