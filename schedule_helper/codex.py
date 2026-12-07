"""Official Codex subscription diagnostics and restricted registration sessions."""

from dataclasses import dataclass
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from ._claude_process import CliProcess, Deadline, ProcessInterrupted, open_executable
from ._windows_signer import verify_publisher
from .codex_capabilities import (
    CAPABILITY_CHECKS, SUPPORTED_VERSION, CodexCapabilityError, inspect_restricted_session, restricted_session,
)

ISOLATION_MESSAGE = "Codex 자료 분석은 전용 프로필 로그인과 접근 제한 확인이 필요합니다."
_VERSION = re.compile(r"codex-cli ([0-9][a-zA-Z0-9.+-]{0,39})")
_METADATA_MESSAGES = {
    "policy": "관리 설정 또는 임시 진단 프로필의 격리를 확인하지 못했습니다.",
    "failed": "앱 서버 도구 진단을 완료하지 못했습니다. 연결 확인을 다시 실행할 수 있습니다.",
    "cancelled": "앱 서버 도구 진단을 취소했습니다.",
}


_PARSED = re.compile(r"([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})(?:-([0-9A-Za-z]+(?:\.[0-9A-Za-z]+)*))?")


def parse_version(text):
    """A sortable key for a Codex CLI version, or None when the text is not a readable x.y.z[-tag].

    A pre-release tag sorts below the same number's release; unreadable text never compares as supported.
    """
    match = _PARSED.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        return None
    numbers = tuple(int(piece) for piece in match.groups()[:3])
    if match[4] is None:
        return numbers, (1,)
    return numbers, (0, *((0, int(tag), "") if tag.isdigit() else (1, 0, tag) for tag in match[4].split(".")))


def version_supported(version):
    key = parse_version(version)
    return key is not None and key >= parse_version(SUPPORTED_VERSION)


def version_problem(version):
    """Why an installed Codex CLI cannot be used: it must be the verified release or newer. None when it can."""
    if version_supported(version):
        return None
    if not version:
        return f"설치된 버전을 읽지 못함 · {SUPPORTED_VERSION} 이상 필요 · Codex를 업데이트한 뒤 다시 확인하세요."
    if parse_version(version) is None:
        return (f"설치된 버전 형식을 해석하지 못함({str(version)[:40]}) · {SUPPORTED_VERSION} 이상 필요 · "
                "Codex를 업데이트한 뒤 다시 확인하세요.")
    return (f"설치됨 {version} · {SUPPORTED_VERSION} 이상 필요 · Codex를 업데이트하세요"
            "(예: npm install -g @openai/codex@latest, 또는 공식 안내의 설치 방법).")


def unverified_version_note(version, check):
    """Extra explanation when a check fails on a release newer than the one this app was verified with."""
    key = parse_version(version)
    if key is None or key <= parse_version(SUPPORTED_VERSION) or not check:
        return ""
    return (f"설치된 Codex {version}은 아직 앱이 검증하지 않은 방식으로 응답했습니다. 검증된 {SUPPORTED_VERSION}으로 맞추려면 "
            f"Codex를 {SUPPORTED_VERSION}으로 다시 설치하고 자동 업데이트를 끄세요. 실패한 검사 · {check}")


def check_message(version, check):
    """The failed check's description, followed by the unverified-version note when it applies."""
    return " ".join(filter(None, (CAPABILITY_CHECKS.get(check), unverified_version_note(version, check))))


@dataclass(frozen=True)
class CodexStatus:
    installed: bool
    subscription: bool
    version: str | None
    message: str
    analysis_available: bool = False
    metadata_status: str | None = None
    status_code: str | None = None
    integration_subscription: bool = False
    isolation_check: str | None = None


def registration_transport_available() -> bool:
    """Report whether the platform can attempt the official runtime handshake."""
    return sys.platform == "win32"


@contextmanager
def open_registration_session(deadline, *, max_line, base_instructions, required_version=None):
    """Hand off the same signed, authenticated and restricted session that was checked."""
    deadline.check()
    if not registration_transport_available():
        raise CodexCapabilityError("profile")
    from .codex_login import integration_profile

    with TemporaryDirectory(prefix="schedule-codex-registration-") as location:
        work = Path(location)
        with _signed_installation(work, deadline) as path:
            version = _installed_version(path, work, _environment(str(work)), deadline)
            if version_problem(version):
                failure = CodexCapabilityError("version")
                failure.cli_version = version
                raise failure
            if required_version is not None and version != required_version:
                raise ProcessInterrupted("version_changed")
            try:
                profile = integration_profile()
            except OSError:
                raise CodexCapabilityError("profile") from None
            if profile is None or not profile.is_dir():
                raise ProcessInterrupted("auth")
            try:
                with restricted_session(path, profile, work, deadline, require_subscription=True, handoff=True,
                                        base_instructions=base_instructions, max_line=max_line) as (pipe, thread, next_id):
                    pipe.verified_cli_version = version
                    yield pipe, thread, next_id
            except ProcessInterrupted as failure:
                if getattr(failure, "cli_version", None) is None:
                    failure.cli_version = version
                raise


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


def _environment(work):
    names = ("SystemRoot", "SystemDrive", "WINDIR", "ProgramFiles", "ProgramW6432", "ProgramData",
             "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH")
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


def _integration_status(path, work, profile, deadline):
    version = None
    try:
        version = _installed_version(path, str(work), _environment(str(work)), deadline)
        if version_problem(version):
            raise CodexCapabilityError("version")
        inspect_restricted_session(path, profile, work, deadline, require_subscription=True)
    except (OSError, ProcessInterrupted) as error:
        check = getattr(error, "isolation_check", None)
        code = error.code if isinstance(error, ProcessInterrupted) else "cli_error"
        subscription = getattr(error, "subscription_verified", False) is True
        if code == "auth":
            message = "ScheduleHelper 전용 Codex 프로필에서 ChatGPT 구독 로그인이 필요합니다."
        elif check == "version":
            message = version_problem(version)
        else:
            message = check_message(version, check) or "ScheduleHelper 전용 Codex 세션의 검증을 완료하지 못했습니다."
        if subscription:
            message = f"ScheduleHelper 전용 프로필 로그인 확인 · {message}"
        metadata = "cancelled" if code == "cancelled" else "policy" if check else "failed"
        return CodexStatus(True, subscription, version, message, metadata_status=metadata, status_code=code,
                           integration_subscription=subscription, isolation_check=check)
    return CodexStatus(True, True, version, "전용 Codex 프로필 로그인과 자료 없는 세션 격리 확인을 마쳤습니다.",
                       analysis_available=True, metadata_status="restricted", integration_subscription=True)


def _read_status(path, work, deadline):
    """Inspect the default login and measure restrictions in a credential-free profile."""
    env = _environment(str(work))
    try:
        version = _installed_version(path, str(work), env, deadline)
    except ProcessInterrupted as error:
        return CodexStatus(True, False, None, "Codex CLI 버전을 확인하지 못했습니다.", status_code=error.code)

    status, output = _run(path, ["login", "status"], str(work), env, deadline)
    lines = {line.strip() for line in output}
    signed_in = status == 0 and "Logged in using ChatGPT" in lines
    signed_out = status == 1 and "Not logged in" in lines
    if signed_in:
        login = "기본 Codex CLI의 ChatGPT 로그인을 확인했습니다."
    elif signed_out:
        login = "기본 Codex CLI는 로그아웃 상태입니다."
    else:
        login = "기본 Codex CLI의 ChatGPT 로그인 상태를 확인하지 못했습니다."
    if problem := version_problem(version):
        return CodexStatus(True, signed_in, version, f"{login} {problem}",
                           metadata_status="unverified", status_code="unsupported_cli", isolation_check="version")

    profile = Path(work) / "empty-auth-profile"
    profile.mkdir()
    try:
        inspect_restricted_session(path, profile, work, deadline)
    except (OSError, ProcessInterrupted) as error:
        check = getattr(error, "isolation_check", None)
        code = error.code if isinstance(error, ProcessInterrupted) else "cli_error"
        result = "cancelled" if code == "cancelled" else "policy" if code == "isolation" else "failed"
        return CodexStatus(True, signed_in, version, f"{login} {check_message(version, check) or _METADATA_MESSAGES[result]}",
                           metadata_status=result, status_code=code, isolation_check=check)
    return CodexStatus(True, signed_in, version,
                       f"{login} 이 앱에서 분석하려면 ScheduleHelper 전용 Codex 프로필에 로그인하세요.",
                       metadata_status="restricted", status_code="auth" if signed_in or signed_out else "login_unverified")


def check_subscription(*, timeout=45.0, cancel=None):
    """Verify the Windows CLI and its source-free restricted session."""
    if not registration_transport_available():
        return CodexStatus(False, False, None, "이 연결 확인은 Windows 공식 Codex CLI를 지원합니다.",
                           status_code="unsupported_platform")
    from .codex_login import integration_profile

    deadline = Deadline(timeout, cancel)
    try:
        with TemporaryDirectory(prefix="schedule-codex-status-") as work:
            with _signed_installation(work, deadline) as path:
                try:
                    profile = integration_profile()
                except OSError:
                    profile = None
                if profile is not None and profile.is_dir():
                    return _integration_status(path, Path(work), profile, deadline)
                return _read_status(path, work, deadline)
    except ProcessInterrupted as error:
        messages = {
            "cancelled": "Codex CLI 확인을 취소했습니다.",
            "unsigned_cli": "공식 OpenAI 서명을 확인한 Codex CLI가 없습니다.",
            "unavailable": "설치된 Codex CLI를 찾지 못했습니다.",
        }
        return CodexStatus(error.code == "unsigned_cli", False, None,
                           messages.get(error.code, "Codex CLI 연결 상태를 확인하지 못했습니다."),
                           status_code=error.code)
