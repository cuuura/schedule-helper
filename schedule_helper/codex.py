"""Official Codex CLI: where it is installed, and whether the user is logged in. No source material is sent here."""

from dataclasses import dataclass
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from ._claude_process import CliProcess, Deadline, ProcessInterrupted, open_executable
from ._windows_signer import verify_publisher

_VERSION = re.compile(r"codex-cli ([0-9][a-zA-Z0-9.+-]{0,39})")


@dataclass(frozen=True)
class CodexStatus:
    installed: bool
    subscription: bool
    version: str | None
    message: str
    status_code: str | None = None

    @property
    def analysis_available(self):
        return self.installed and self.subscription


def registration_transport_available() -> bool:
    """Report whether this platform can run the official Windows Codex CLI."""
    return sys.platform == "win32"


def _candidates():
    home = Path.home()
    yield home / ".codex" / "packages" / "standalone" / "current" / "bin" / "codex.exe"
    local = os.environ.get("LOCALAPPDATA")
    if local:
        yield Path(local) / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        location = Path(entry.strip().strip('"'))
        if location.is_absolute():
            for filename in ("codex.exe", "codex-x86_64-pc-windows-msvc.exe", "codex-aarch64-pc-windows-msvc.exe"):
                yield location / filename
            if (location / "codex.cmd").is_file():
                modules = location / "node_modules" / "@openai"
                launcher = modules / "codex"
                for arch, target in (("x64", "x86_64"), ("arm64", "aarch64")):
                    binary = Path("vendor") / f"{target}-pc-windows-msvc" / "bin" / "codex.exe"
                    package = f"codex-win32-{arch}"
                    yield launcher / "node_modules" / "@openai" / package / binary
                    yield modules / package / binary
                    yield launcher / binary


def _launcher(path):
    """The command prefix and executable for a verified installation."""
    return [str(path)], str(path)


def _environment(work):
    """The user's own profile locations (default Codex login) with a private temporary folder."""
    names = ("SystemRoot", "SystemDrive", "WINDIR", "ProgramFiles", "ProgramW6432", "ProgramData",
             "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH", "CODEX_HOME",
             "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE")
    safe = {name: os.environ[name] for name in names if os.environ.get(name)}
    if "SystemRoot" in safe:
        safe["PATH"] = str(Path(safe["SystemRoot"]) / "System32")
    safe.update(TEMP=work, TMP=work)
    return safe


def _run(program, arguments, work, env, deadline):
    command = [str(program), *arguments]
    with CliProcess(command, str(program), work, env, deadline, merge_errors=True) as process:
        process.send(None)
        output, length = [], 0
        while (line := process.read()) is not None:
            length += len(line)
            if length > 32768:
                raise ProcessInterrupted("invalid_response")
            output.append(line)
        return process.wait(), b"".join(output).decode("utf-8", errors="replace").splitlines()


def _verified_publisher(path, work, deadline):
    return verify_publisher(path, "OpenAI OpCo, LLC", work, _environment(work), deadline)


@contextmanager
def _signed_installation(work, deadline):
    found, visited = False, set()
    for candidate in _candidates():
        deadline.check()
        with ExitStack() as lock:
            try:
                path = candidate.resolve(strict=True)
                if path in visited or not path.is_file():
                    continue
                visited.add(path)
                found = True
                lock.enter_context(open_executable(path))
                if not _verified_publisher(path, str(work), deadline):
                    continue
            except OSError:
                continue
            yield path
            return
    raise ProcessInterrupted("unsigned_cli" if found else "unavailable")


def _installed_version(path, work, env, deadline):
    status, lines = _run(path, ["--version"], work, env, deadline)
    versions = [match[1] for line in lines if (match := _VERSION.fullmatch(line.strip()))]
    if status != 0 or len(versions) != 1:
        raise ProcessInterrupted("version_unreadable")
    return versions[0]


def _login_state(path, work, env, deadline):
    """True (logged in with ChatGPT), False (logged out) or None (could not tell)."""
    status, output = _run(path, ["login", "status"], str(work), env, deadline)
    lines = {line.strip() for line in output}
    if status == 0 and "Logged in using ChatGPT" in lines:
        return True
    if status == 1 and "Not logged in" in lines:
        return False
    return None


def check_subscription(*, timeout=45.0, cancel=None):
    """Installed and logged in with the user's default Codex login. Never sends material."""
    if not registration_transport_available():
        return CodexStatus(False, False, None, "이 연결 확인은 Windows 공식 Codex CLI를 지원합니다.",
                           status_code="unsupported_platform")
    deadline = Deadline(timeout, cancel)
    version = None
    try:
        with TemporaryDirectory(prefix="schedule-codex-status-") as work:
            with _signed_installation(work, deadline) as path:
                env = _environment(str(work))
                try:
                    version = _installed_version(path, work, env, deadline)
                except ProcessInterrupted as error:
                    if error.code != "version_unreadable":
                        raise
                state = _login_state(path, work, env, deadline)
    except ProcessInterrupted as error:
        messages = {
            "cancelled": "Codex CLI 확인을 취소했습니다.",
            "unsigned_cli": "공식 OpenAI 서명을 확인한 Codex CLI가 없습니다.",
            "unavailable": "설치된 Codex CLI를 찾지 못했습니다.",
            "timeout": "Codex CLI 확인 시간이 지났습니다.",
        }
        return CodexStatus(error.code == "unsigned_cli", False, version,
                           messages.get(error.code, "Codex CLI 연결 상태를 확인하지 못했습니다."), status_code=error.code)
    except OSError:
        return CodexStatus(True, False, version, "Codex CLI를 실행하지 못했습니다.", status_code="cli_error")
    if state is True:
        return CodexStatus(True, True, version, "ChatGPT 구독 로그인을 확인했습니다.")
    if state is False:
        return CodexStatus(True, False, version, "Codex가 로그아웃 상태입니다. 구독 로그인이 필요합니다.", status_code="auth")
    return CodexStatus(True, False, version, "Codex 로그인 상태를 확인하지 못했습니다.", status_code="login_unverified")
