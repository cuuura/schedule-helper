"""Explicit official Codex login for the app's dedicated integration profile."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from . import codex
from ._claude_process import Deadline, ProcessInterrupted

PROFILE_AUTH_STORE = ("-c", 'cli_auth_credentials_store="keyring"')
_LOGIN_TIMEOUT = 300.0


def integration_profile() -> Path:
    """Resolve the fixed per-user profile without creating or reading credentials."""
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute():
        raise OSError("Codex 전용 프로필의 사용자 폴더를 확인할 수 없습니다.")
    profile = local.resolve() / "ScheduleHelper" / "CodexProfile"
    if profile.resolve() != profile or (profile.exists() and not profile.is_dir()):
        raise OSError("Codex 전용 프로필 경로를 확인할 수 없습니다.")
    return profile


def profile_environment(work, profile):
    """Limit the process to the named profile and fresh runtime directories."""
    home = Path(work) / "codex-home"
    local, roaming = home / "Local", home / "Roaming"
    local.mkdir(parents=True, exist_ok=True)
    roaming.mkdir(exist_ok=True)
    env = codex._environment(str(work))
    env.update(CODEX_HOME=str(profile), HOME=str(home), USERPROFILE=str(home),
               APPDATA=str(roaming), LOCALAPPDATA=str(local))
    env.pop("HOMEDRIVE", None)
    env.pop("HOMEPATH", None)
    return env


def _wait_for_login(child, deadline):
    try:
        while True:
            try:
                return child.wait(timeout=deadline.check())
            except subprocess.TimeoutExpired:
                continue
    except ProcessInterrupted:
        try:
            child.terminate()
        except ProcessLookupError:
            pass
        try:
            child.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=1.0)
        raise


def _login(program, work, deadline):
    profile = integration_profile()
    env = profile_environment(work, profile)
    version = codex._installed_version(program, work, env, deadline)
    profile.mkdir(parents=True, exist_ok=True)
    if integration_profile() != profile:
        raise OSError("Codex 전용 프로필 경로가 변경되었습니다.")
    deadline.check()
    command = [str(program), *PROFILE_AUTH_STORE, "login"]
    child = subprocess.Popen(command, executable=str(program), cwd=work, env=env,
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
    if _wait_for_login(child, Deadline(_LOGIN_TIMEOUT, deadline.cancel)) != 0:
        return codex.CodexStatus(True, False, version, "Codex 전용 구독 로그인을 완료하지 않았습니다.",
                                 status_code="login_closed")
    code, output = codex._run(program, [*PROFILE_AUTH_STORE, "login", "status"], work, env, Deadline(45.0, deadline.cancel))
    if code == 0 and "Logged in using ChatGPT" in {line.strip() for line in output}:
        return codex.CodexStatus(True, True, version, "Codex 전용 프로필의 ChatGPT 구독 로그인을 확인했습니다.",
                                 integration_subscription=True)
    return codex.CodexStatus(True, False, version, "Codex 전용 프로필의 ChatGPT 구독 로그인을 확인하지 못했습니다.",
                             status_code="login_unverified")


def login_subscription(*, cancel=None):
    """Open one user-controlled Windows console and verify only its profile afterwards."""
    if sys.platform != "win32":
        return codex.CodexStatus(False, False, None, "공식 Windows Codex CLI에서 전용 구독 로그인을 할 수 있습니다.",
                                 status_code="unsupported_platform")
    deadline = Deadline(45.0, cancel)
    try:
        with TemporaryDirectory(prefix="schedule-codex-login-") as work:
            with codex._signed_installation(work, deadline) as program:
                return _login(program, work, deadline)
    except ProcessInterrupted as failure:
        message = {
            "unsigned_cli": "공식 OpenAI 서명을 확인한 Codex CLI가 없습니다.",
            "unavailable": "설치된 Codex CLI를 찾지 못했습니다.",
            "version_unreadable": "Codex CLI 버전을 확인하지 못했습니다.",
            "cancelled": "Codex 전용 구독 로그인을 중단했습니다.",
            "timeout": "Codex 전용 구독 로그인 확인 시간이 초과됐습니다.",
        }.get(failure.code, "Codex 전용 구독 로그인 상태 확인을 완료하지 못했습니다.")
        return codex.CodexStatus(failure.code != "unavailable", False, None, message, status_code=failure.code)
    except OSError:
        return codex.CodexStatus(False, False, None, "Codex 전용 로그인 창 또는 프로필을 준비하지 못했습니다.",
                                 status_code="cli_error")
