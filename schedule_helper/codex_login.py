"""Explicit official Codex login in the user's default Codex profile."""

import subprocess
import sys
from tempfile import TemporaryDirectory

from . import codex
from ._claude_process import Deadline, ProcessInterrupted

_LOGIN_TIMEOUT = 300.0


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
    env = codex._environment(str(work))
    version = codex._installed_version(program, work, env, deadline)
    deadline.check()
    child = subprocess.Popen([str(program), "login"], executable=str(program), cwd=work, env=env,
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
    if _wait_for_login(child, Deadline(_LOGIN_TIMEOUT, deadline.cancel)) != 0:
        return codex.CodexStatus(True, False, version, "Codex 구독 로그인을 완료하지 않았습니다.", status_code="login_closed")
    state = codex._login_state(program, work, env, Deadline(45.0, deadline.cancel))
    if state is True:
        return codex.CodexStatus(True, True, version, "ChatGPT 구독 로그인을 확인했습니다.")
    return codex.CodexStatus(True, False, version, "Codex 구독 로그인을 확인하지 못했습니다.", status_code="login_unverified")


def login_subscription(*, cancel=None):
    """Open one user-controlled Windows console and verify the login afterwards."""
    if sys.platform != "win32":
        return codex.CodexStatus(False, False, None, "공식 Windows Codex CLI에서 구독 로그인을 할 수 있습니다.",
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
            "cancelled": "Codex 구독 로그인을 중단했습니다.",
            "timeout": "Codex 구독 로그인 확인 시간이 초과됐습니다.",
        }.get(failure.code, "Codex 구독 로그인 상태 확인을 완료하지 못했습니다.")
        return codex.CodexStatus(failure.code != "unavailable", False, None, message, status_code=failure.code)
    except OSError:
        return codex.CodexStatus(False, False, None, "Codex 로그인 창을 준비하지 못했습니다.", status_code="cli_error")
