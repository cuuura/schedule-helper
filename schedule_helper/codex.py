"""Official Codex subscription diagnostics. Source analysis stays disabled."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from ._claude_process import CliProcess, Deadline, ProcessInterrupted, open_executable
from ._windows_signer import verify_publisher
from .claude import _read_object

ISOLATION_MESSAGE = "모든 도구와 설정의 격리를 확인할 수 없어 Codex 자료 분석을 보류합니다."
_VERSION = re.compile(r"codex-cli ([0-9][a-zA-Z0-9.+-]{0,39})")
_METADATA_VERSIONS = {"0.174.0", "0.176.0-alpha.18", "0.176.0-alpha.24"}
_METADATA_FEATURES = {"shell_tool": False, "apps": False, "plugins": False, "hooks": False}
_METADATA_MESSAGES = {
    "unsupported": "공식 앱 서버가 임시 진단 세션의 전체 도구 목록 조회를 지원하지 않습니다.",
    "unverified": "이 버전에서 전체 도구 차단과 격리를 검증하지 못했습니다.",
    "policy": "관리 설정 또는 임시 진단 프로필의 격리를 확인하지 못했습니다.",
    "failed": "앱 서버 도구 진단을 완료하지 못했습니다. 연결 확인을 다시 실행할 수 있습니다.",
    "cancelled": "앱 서버 도구 진단을 취소했습니다.",
}


@dataclass(frozen=True)
class CodexStatus:
    installed: bool
    subscription: bool
    version: str | None
    message: str
    analysis_available: bool = False
    metadata_status: str | None = None
    status_code: str | None = None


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


def _private_layers(layers, settings):
    if not isinstance(layers, list):
        return False
    private_user_layer = False
    for layer in layers:
        if not isinstance(layer, dict) or not isinstance(layer.get("name"), dict):
            return False
        name, config = layer["name"], layer.get("config")
        if name.get("type") == "system" and config == {}:
            continue
        if (name.get("type") == "user" and isinstance(name.get("file"), str) and Path(name["file"]) == settings
                and isinstance(config, dict) and config.get("features") == _METADATA_FEATURES):
            private_user_layer = True
            continue
        return False
    return private_user_layer


def _dry_metadata(path, work, env, deadline):
    profile = Path(work) / "codex-profile"
    local = profile / "Local"
    roaming = profile / "Roaming"
    project = Path(work) / "empty-project"
    for directory in (local, roaming, project):
        directory.mkdir(parents=True)
    settings = profile / "config.toml"
    features = "\n".join(f"{name} = false" for name in _METADATA_FEATURES)
    settings.write_text('web_search = "disabled"\nproject_doc_max_bytes = 0\n'
                        f'[analytics]\nenabled = false\n[features]\n{features}\n', encoding="utf-8")
    dry_env = {name: value for name, value in env.items() if name not in ("HOMEDRIVE", "HOMEPATH")}
    dry_env.update(CODEX_HOME=str(profile), USERPROFILE=str(profile), HOME=str(profile), APPDATA=str(roaming),
                   LOCALAPPDATA=str(local), CODEX_TELEMETRY_DISABLED="1", DO_NOT_TRACK="1")
    launch = [str(path), "app-server", "--listen", "stdio://", "--strict-config"]
    with CliProcess(launch, str(path), str(project), dry_env, deadline) as session:
        serial = 0

        def send(message):
            session.send((json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8"))

        def notification(reply):
            method = reply.get("method")
            return "id" not in reply and isinstance(method, str) and not method.startswith(("turn/", "item/"))

        def request(method, params=None, *, allow_error=False):
            nonlocal serial
            serial += 1
            message = {"id": serial, "method": method}
            if params is not None:
                message["params"] = params
            send(message)
            for _ in range(32):
                reply = _read_object(session.read())
                if notification(reply):
                    continue
                if type(reply.get("id")) is not int or reply["id"] != serial:
                    break
                if "result" not in reply and allow_error and isinstance(reply.get("error"), dict):
                    return reply["error"]
                if "error" not in reply and isinstance(reply.get("result"), dict):
                    return None if allow_error else reply["result"]
                break
            raise ValueError("Unexpected Codex metadata reply.")

        initial = request("initialize", {"clientInfo": {"name": "schedule_helper_diagnostics", "version": "1.0.0"},
                                         "capabilities": {"experimentalApi": True}})
        if not isinstance(initial.get("codexHome"), str) or Path(initial["codexHome"]) != profile:
            return "policy"
        send({"method": "initialized"})
        account = request("account/read", {"refreshToken": False})
        requirements = request("configRequirements/read")
        configuration = request("config/read", {"cwd": str(project), "includeLayers": True})
        if (account.get("account", False) is not None or requirements.get("requirements", False) is not None
                or not _private_layers(configuration.get("layers"), settings)):
            return "policy"
        thread = request("thread/start", {"cwd": str(project), "ephemeral": True, "sandbox": "read-only",
                                          "approvalPolicy": "never", "dynamicTools": []})
        record = thread.get("thread")
        if (not isinstance(record, dict) or not isinstance(record.get("id"), str) or not record["id"]
                or thread.get("instructionSources") != [] or thread.get("approvalPolicy") != "never"
                or thread.get("modelProvider") != "openai" or not isinstance(thread.get("cwd"), str)
                or Path(thread["cwd"]) != project):
            return "policy"
        error = request("tools/list", {"threadId": record["id"]}, allow_error=True)
        session.send(None)
        for _ in range(32):
            line = session.read()
            if line is None and session.wait() == 0:
                break
            if line is None or not notification(_read_object(line)):
                raise ValueError("Unexpected Codex metadata shutdown.")
        else:
            raise ValueError("Codex metadata shutdown exceeded the notification budget.")
        if error is None:
            return "unverified"
        message = error.get("message")
        if (error.get("code") == -32601 or (error.get("code") == -32600 and isinstance(message, str)
            and message.startswith("Invalid request: unknown variant `tools/list`"))):
            return "unsupported"
        return "failed"


def _read_status(path, work, deadline):
    env = _environment(work)
    status, version = _run(path, ["--version"], work, env, deadline)
    versions = [match[1] for line in version if (match := _VERSION.fullmatch(line.strip()))]
    if status != 0 or len(versions) != 1:
        return CodexStatus(True, False, None, "Codex CLI 버전을 확인하지 못했습니다.", status_code="version_unreadable")
    version = versions[0]
    status, output = _run(path, ["login", "status"], work, env, deadline)
    lines = {line.strip() for line in output}
    if status == 0 and "Logged in using ChatGPT" in lines:
        metadata = "unverified"
        if version in _METADATA_VERSIONS:
            try:
                metadata = _dry_metadata(path, work, env, deadline)
            except ProcessInterrupted as error:
                metadata = "cancelled" if error.code == "cancelled" else "failed"
            except (OSError, ValueError):
                metadata = "failed"
        message = f"Codex CLI에서 ChatGPT 로그인을 확인했습니다. {_METADATA_MESSAGES[metadata]} 자료 분석은 보류합니다."
        return CodexStatus(True, True, version, message, metadata_status=metadata)
    signed_out = status == 1 and "Not logged in" in lines
    problem = ("Codex CLI에서 로그아웃 상태입니다. ChatGPT 구독으로 로그인하세요." if
               signed_out else "Codex CLI에서 ChatGPT 구독 로그인 상태를 확인하지 못했습니다.")
    return CodexStatus(True, False, version, problem, status_code="auth" if signed_out else "login_unverified")


def check_subscription(*, timeout=45.0, cancel=None):
    """Verify the Windows CLI and inspect its source-free metadata when possible."""
    if sys.platform != "win32":
        return CodexStatus(False, False, None, "이 연결 확인은 Windows 공식 Codex CLI를 지원합니다.", status_code="unsupported_platform")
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
        return CodexStatus(found, False, None, status, status_code="unsigned_cli" if found else "unavailable")
    except ProcessInterrupted as error:
        text = ("Codex CLI 확인을 취소했습니다." if error.code == "cancelled" else
                "Codex CLI 버전 또는 로그인 상태를 확인하지 못했습니다.")
        return CodexStatus(False, False, None, text, status_code=error.code)
