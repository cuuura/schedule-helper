"""Official Codex subscription diagnostics. Source analysis stays disabled."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from ._claude_process import CliProcess, Deadline, ProcessInterrupted, open_executable

ISOLATION_MESSAGE = "Codex에서 전체 도구와 설정이 격리된 분석 세션을 확인하지 못했습니다."
_VERSION = re.compile(r"codex-cli ([0-9][a-zA-Z0-9.+-]{0,39})")
_SIGNATURE_SCRIPT = """
$ErrorActionPreference='Stop'
$sig = Get-AuthenticodeSignature -LiteralPath $env:SCHEDULE_CODEX_STATUS_EXE
if($sig.Status -eq 'Valid' -and $sig.SignerCertificate -and
   $sig.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName,$false) -ceq 'OpenAI OpCo, LLC') {
    Write-Output 'VERIFIED'
} else { exit 3 }
"""


@dataclass(frozen=True)
class CodexStatus:
    installed: bool
    subscription: bool
    version: str | None
    message: str
    analysis_available: bool = False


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
    env = _environment(work)
    root = env.get("SystemRoot")
    if not root:
        return False
    shell = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    env["SCHEDULE_CODEX_STATUS_EXE"] = str(path)
    status, lines = _run(shell, ["-NoProfile", "-NonInteractive", "-Command", _SIGNATURE_SCRIPT], work, env, deadline)
    return status == 0 and [line.strip() for line in lines if line.strip()] == ["VERIFIED"]


def _read_status(path, work, deadline):
    env = _environment(work)
    status, version = _run(path, ["--version"], work, env, deadline)
    versions = [match[1] for line in version if (match := _VERSION.fullmatch(line.strip()))]
    if status != 0 or len(versions) != 1:
        return CodexStatus(True, False, None, "Codex CLI 버전을 확인하지 못했습니다.")
    version = versions[0]
    status, output = _run(path, ["login", "status"], work, env, deadline)
    lines = {line.strip() for line in output}
    if status == 0 and "Logged in using ChatGPT" in lines:
        return CodexStatus(True, True, version, "Codex CLI에서 ChatGPT 로그인을 확인했습니다. " + ISOLATION_MESSAGE)
    problem = ("Codex CLI에서 로그아웃 상태입니다. ChatGPT 구독으로 로그인하세요." if
               status == 1 and "Not logged in" in lines else "Codex CLI에서 ChatGPT 구독 로그인 상태를 확인하지 못했습니다.")
    return CodexStatus(True, False, version, problem)


def check_subscription(*, timeout=20.0, cancel=None):
    """Probe version and ChatGPT login only, after verifying the native Windows signer."""
    if sys.platform != "win32":
        return CodexStatus(False, False, None, "이 연결 확인은 Windows 공식 Codex CLI를 지원합니다.")
    deadline = Deadline(timeout, cancel)
    try:
        found = False
        visited = set()
        with TemporaryDirectory(prefix="schedule-codex-status-") as work:
            for candidate in _candidates():
                deadline.check()
                try:
                    path = candidate.resolve(strict=True)
                    if path in visited or not path.is_file():
                        continue
                    visited.add(path)
                    found = True
                    with open_executable(path):
                        if _verified_publisher(path, work, deadline):
                            return _read_status(path, work, deadline)
                except OSError:
                    continue
        status = ("공식 OpenAI 서명을 확인한 Codex CLI가 없습니다." if found else
                  "설치된 Codex CLI를 찾지 못했습니다.")
        return CodexStatus(found, False, None, status)
    except ProcessInterrupted as error:
        text = ("Codex CLI 확인을 취소했습니다." if error.code == "cancelled" else
                "Codex CLI 버전 또는 로그인 상태를 확인하지 못했습니다.")
        return CodexStatus(False, False, None, text)
