"""Local startup diagnostics and known compatible release download sources."""

from pathlib import Path

from . import app_paths
from .working_database import _MIGRATION_FILE, _PROFILE_FILE, _migration_state, recorded_database_path

RELEASES = "https://github.com/cuuura/schedule-helper/releases"
LAST_LEGACY_RELEASE = RELEASES + "/tag/python-v1.0.0-rc5"
LEGACY_UPGRADE_FIXTURE = RELEASES + "/tag/python-v0.8.5"


def _recorded_path(profile):
    try:
        return recorded_database_path(profile)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return None


def _existing_backups(path):
    if path is None:
        return []
    try:
        migration = sorted(path.parent.glob(f"{path.stem}.pre-python-migration-*.sqlite3"),
                           key=lambda entry: entry.stat().st_mtime, reverse=True)
        daily = sorted(app_paths.backup_directory(path).glob("automatic-*.sqlite3"),
                       reverse=True)
    except OSError:
        return []
    return [files[0] for files in (migration, daily) if files]


def startup_recovery_details(error, default, legacy, *, explicit=None, attempted=None):
    profile = default.parent / _PROFILE_FILE
    legacy_profile = legacy.parent / _PROFILE_FILE
    recorded = _recorded_path(profile)
    old_selected = _recorded_path(legacy_profile)
    try:
        migration = _migration_state(default)
    except ValueError:
        migration = None
    prior = Path(migration["source"]) if migration else old_selected
    actual = attempted or explicit or recorded
    if actual is None and not profile.exists() and not profile.is_symlink():
        actual = prior if migration and migration["state"] != "published" and not default.exists() else default
    attempted_name = str(actual) if actual is not None else "선택 기록에서 경로를 확인할 수 없습니다."
    paths = [f"열려고 한 업무 DB  {attempted_name}", f"기본 업무 DB  {default}"]
    if migration:
        paths.append(f"업데이트 전에 사용한 원본 DB  {migration['source']}")
    if old_selected and (not migration or str(old_selected) != migration["source"]):
        paths.append(f"이전 프로필에서 선택한 업무 DB  {old_selected}")
    paths.append(f"이전 기본 업무 DB  {legacy}")
    paths.append(f"현재 선택 기록  {profile}")
    if (default.parent / _MIGRATION_FILE).exists():
        paths.append(f"이전 작업 기록  {default.parent / _MIGRATION_FILE}")
    candidates = dict.fromkeys(path for base in (actual, default, prior, legacy) for path in _existing_backups(base))
    return "\n\n".join((
        "\n".join(paths),
        "\n".join([f"원인  {error}", *(f"복원에 사용할 수 있는 백업 후보  {path}" for path in candidates)]),
        "앱을 모두 종료하고 표시된 원본·백업을 보존하세요. 업데이트 전 마지막으로 사용한 "
        "Python 포터블 버전을 별도 폴더에 풀어 복원 사본을 --db 옵션으로 여세요. "
        "업데이트 전 파일에는 그 파일을 마지막으로 사용한 버전을 선택하세요.",
        f"Python 배포 목록  {RELEASES}\n이전 1.0 후보 RC5  {LAST_LEGACY_RELEASE}\n"
        f"0.8.5 배포 파일  {LEGACY_UPGRADE_FIXTURE}",
    ))
