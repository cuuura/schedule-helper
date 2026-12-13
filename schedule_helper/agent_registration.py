"""Detection, registration, repair and removal of ScheduleHelper's local MCP server in AI apps.

Design: docs/design/AGENT-MCP.md section 4 (M2).  Standard library only, no Qt, so ``--mcp-unregister`` can run
from the uninstaller without loading a GUI.  Nothing here shows UI; the caller (the M3 wizard) decides when to ask
the user and which fallback to try next.

Hard rules kept by every writer in this module:
* parse the existing file first; an unparseable file is never overwritten (the caller moves to the next fallback);
* every other key, table and server entry stays untouched;
* a timestamped backup is made before the file is replaced, the replacement is atomic (temp file + ``os.replace``);
* nothing here kills or starts an AI app unless the dedicated helper is called.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from . import __version__

SERVER_NAME = "schedule-helper"
DISPLAY_NAME = "업무 비서"
CODEX_PACKAGE_NAME = "OpenAI.Codex"
CODEX_FAMILY = "OpenAI.Codex_2p2nqsd0c76g0"
# The older ChatGPT desktop app ("ChatGPT Classic", package OpenAI.ChatGPT-Desktop) has no Codex and reads no config.toml.
CHATGPT_CLASSIC_PREFIX = "OpenAI.ChatGPT"
CODEX_APP_ID = CODEX_FAMILY + "!App"
CODEX_NEW_THREAD_URL = "codex://new"  # + ?prompt=<urlencoded text>: a new Codex thread (the app's URL handler: host "new", search only "prompt")
CODEX_SETTINGS_URL = "codex://settings/connections"  # a known settings section of the app; whether it shows MCP servers is not verified
CLAUDE_STORE_ID = "9P6K58THS811"
CODEX_STORE_ID = "9PLM9XGG6VKS"
CLAUDE_DOWNLOAD = "https://claude.ai/api/desktop/win32/{arch}/setup/latest/redirect"
APPROVAL_KEY = "default_tools_approval_mode"
APPROVAL_MODES = ("approve", "prompt")
BACKUPS_KEPT = 5
LOG_NAME = "agent_setup.log"
LOG_MAX_BYTES = 512 * 1024
TARGETS = ("claude_desktop", "codex", "claude_code")
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# Tools of the MCP server (design section 3); listed in the .mcpb manifest.
MCP_TOOLS = (
    ("today_briefing", "오늘 날짜와 오늘·지난 마감, 이번 주 업무를 알려 줍니다."),
    ("list_tasks", "업무 목록을 조회합니다."),
    ("get_task", "업무 상세와 연결된 원문을 봅니다."),
    ("add_task", "업무를 한 건 등록합니다."),
    ("add_tasks", "업무를 여러 건 한 번에 등록합니다."),
    ("update_task", "업무의 제목·마감·시각·분류·메모를 바꿉니다."),
    ("set_status", "업무 상태를 바꿉니다."),
    ("list_categories", "업무 구분 목록과 구분별 업무 수를 봅니다."),
    ("set_categories", "업무 구분 목록을 바꿉니다(이름 변경·합치기 포함)."),
    ("list_habits", "업무 습관(자동 채움 규칙) 목록을 봅니다."),
    ("set_habits", "업무 습관을 만들고 고치고 중지합니다."),
    ("undo_last", "AI가 한 마지막 변경을 되돌립니다."),
    ("list_inbox", "입력함에 쌓인 원문 목록을 봅니다."),
    ("read_inbox_item", "입력함 원문을 읽습니다."),
    ("file_inbox_item", "입력함 원문을 업무로 정리합니다."),
    ("list_academic_events", "학사 일정(방학·개강·수강신청·시험 등)을 봅니다."),
    ("add_academic_events", "학사 일정을 한 번에 등록합니다."),
    ("update_academic_event", "학사 일정 한 건을 고칩니다."),
    ("delete_academic_events", "학사 일정을 삭제합니다."),
    ("add_annual_observations", "지난 업무일지의 업무와 날짜를 연간 업무 관측 자료로 등록합니다."),
)


# ---------------------------------------------------------------------------------------------------------------
# result types
# ---------------------------------------------------------------------------------------------------------------
@dataclass
class RegResult:
    """Outcome of one registration attempt.  ``detail`` is for the log, ``message_ko`` for the user."""
    ok: bool
    method: str
    message_ko: str
    backup_path: str | None = None
    detail: str = ""
    changed: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class RunResult:
    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    error: str = ""
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.cancelled


@dataclass
class PolicyStatus:
    local_dev_mcp_enabled: bool | None = None
    desktop_extension_enabled: bool | None = None

    @property
    def json_blocked(self) -> bool:
        return self.local_dev_mcp_enabled is False

    @property
    def mcpb_blocked(self) -> bool:
        return self.desktop_extension_enabled is False

    @property
    def blocked(self) -> bool:
        """Claude Desktop is unusable only when both the config-file route and the extension route are forbidden."""
        return self.json_blocked and self.mcpb_blocked


@dataclass
class TargetStatus:
    key: str
    installed: bool = False
    running: bool = False
    config_path: str = ""
    registered: bool = False
    stale: bool = False  # registered, but pointing at another exe than the current one
    missing: bool = False  # registered, and the exe it points at no longer exists (e.g. a deleted portable folder)
    blocked: bool = False
    logged_in: bool | None = None  # a hint only
    classic: bool = False  # Codex only: just the older ChatGPT app (ChatGPT Classic) is installed, which cannot connect
    exe_path: str = ""
    detail: str = ""


@dataclass
class Detection:
    claude_desktop: TargetStatus
    codex: TargetStatus
    claude_code: TargetStatus
    policy: PolicyStatus
    winget: bool
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        def row(status: TargetStatus) -> str:
            bits = [f"installed={status.installed}", f"running={status.running}", f"registered={status.registered}",
                    f"stale={status.stale}", f"blocked={status.blocked}", f"logged_in={status.logged_in}"]
            if status.classic:
                bits.append("classic=True")
            return f"{status.key}: " + " ".join(bits) + (f" ({status.detail})" if status.detail else "")
        lines = [row(self.claude_desktop), row(self.codex), row(self.claude_code),
                 f"policy: local_dev_mcp={self.policy.local_dev_mcp_enabled} desktop_extension={self.policy.desktop_extension_enabled}",
                 f"winget: {self.winget}"]
        lines.extend(f"note: {note}" for note in self.notes)
        return "\n".join(lines)


@dataclass
class InstallResult:
    ok: bool
    exit_code: int | None
    tail: str
    timed_out: bool = False
    message_ko: str = ""
    cancelled: bool = False


@dataclass
class ManualGuide:
    text: str
    folder: str
    message_ko: str
    values: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------------------------------------------
# environment helpers
# ---------------------------------------------------------------------------------------------------------------
def _home() -> Path:
    return Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.home())


def _local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or (_home() / "AppData" / "Local"))


def _appdata() -> Path:
    return Path(os.environ.get("APPDATA") or (_home() / "AppData" / "Roaming"))


def claude_desktop_config_path() -> Path:
    return _appdata() / "Claude" / "claude_desktop_config.json"


def codex_config_path() -> Path:
    home = os.environ.get("CODEX_HOME")
    return (Path(home) if home else _home() / ".codex") / "config.toml"


def codex_auth_path() -> Path:
    return codex_config_path().parent / "auth.json"


def log_path() -> Path:
    from . import app_paths

    if os.environ.get(app_paths.ENV_HOME) or getattr(sys, "frozen", False):
        return app_paths.logs_dir() / LOG_NAME
    return _local_appdata() / "ScheduleHelper" / "logs" / LOG_NAME


def _norm(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def explicit_db_from_argv(argv: Sequence[str] | None = None) -> str | None:
    """The ``--db`` value the app was started with, if any."""
    args = list(sys.argv[1:] if argv is None else argv)
    for index, arg in enumerate(args):
        if arg == "--db" and index + 1 < len(args):
            return args[index + 1]
        if arg.startswith("--db="):
            return arg[5:]
    return None


def server_entry(db_path: str | os.PathLike | None = None) -> tuple[str, list[str]]:
    """(command, args) to register: the installed exe, or python + the entry script in development."""
    if getattr(sys, "frozen", False):
        command, args = sys.executable, ["--mcp"]
    else:
        script = Path(__file__).resolve().parent.parent / "schedule_helper_app.py"
        command, args = sys.executable, [str(script), "--mcp"]
    if db_path:
        args += ["--db", str(db_path)]
    return command, args


def _entry_dict(command: str, args: Sequence[str]) -> dict[str, Any]:
    return {"command": command, "args": list(args)}


def _same_server(command: str, args: Sequence[str], want_command: str, want_args: Sequence[str]) -> bool:
    """Same exe (and same entry script in development); ``--db`` and ``--mcp`` do not matter for staleness."""
    if _norm(command) != _norm(want_command):
        return False
    script = [a for a in want_args if a.lower().endswith(".py")]
    if not script:
        return True
    return _norm(script[0]) in {_norm(a) for a in args}


def _command_missing(command: str | None) -> bool:
    """An absolute registered command whose file is gone.  A bare name (resolved through PATH) is never called missing."""
    return bool(command) and os.path.isabs(str(command)) and not Path(str(command)).exists()


def _db_in_args(args: Sequence[str]) -> list[str]:
    for index, arg in enumerate(args):
        if arg == "--db" and index + 1 < len(args):
            return ["--db", args[index + 1]]
    return []


# ---------------------------------------------------------------------------------------------------------------
# logging
# ---------------------------------------------------------------------------------------------------------------
def _log(event: str, ok: bool | None, detail: str = "") -> None:
    """One line per attempt.  Never raises; never writes file contents, only our own entry and outcomes."""
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
            old = path.with_suffix(".log.1")
            os.replace(path, old)
        line = f"{datetime.now().isoformat(timespec='seconds')}\t{event}\t{'ok' if ok else 'fail' if ok is False else '-'}\t{' '.join(detail.split())[:600]}\n"
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass


def _done(result: RegResult, event: str) -> RegResult:
    _log(f"{event}:{result.method}", result.ok, result.detail or result.message_ko)
    return result


# ---------------------------------------------------------------------------------------------------------------
# subprocess with a hard timeout
# ---------------------------------------------------------------------------------------------------------------
def _run(cmd: Sequence[str], timeout: float = 30, env: dict[str, str] | None = None, cancel: Any = None) -> RunResult:
    """Run a command; never raises and never hangs past ``timeout`` (the whole process tree is killed).

    ``cancel`` is an optional ``threading.Event``: when set, the process tree is killed and ``cancelled`` is reported.
    """
    try:
        proc = subprocess.Popen(list(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=env, creationflags=_NO_WINDOW)
    except (OSError, ValueError) as error:
        return RunResult(None, error=f"{type(error).__name__}: {error}")
    deadline = time.monotonic() + timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            if cancel is not None and cancel.is_set():
                _kill_tree(proc)
                try:
                    out, err = proc.communicate(timeout=3)
                except Exception:  # noqa: BLE001
                    out = err = b""
                return RunResult(None, _decode(out), _decode(err), error="취소했습니다", cancelled=True)
            if remaining <= 0:
                raise subprocess.TimeoutExpired(list(cmd), timeout)
            try:
                out, err = proc.communicate(timeout=min(0.3, remaining) if cancel is not None else remaining)
                break
            except subprocess.TimeoutExpired:
                if cancel is None:
                    raise
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=3)
        except Exception:  # noqa: BLE001 - a stuck pipe must not block the caller
            out = err = b""
        return RunResult(None, _decode(out), _decode(err), timed_out=True, error=f"{timeout}초 안에 끝나지 않음")
    return RunResult(proc.returncode, _decode(out), _decode(err))


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                           creationflags=_NO_WINDOW)
        proc.kill()
    except Exception:  # noqa: BLE001
        pass


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for encoding in ("utf-8", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _powershell_exe() -> str:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(candidate) if candidate.exists() else "powershell"


def _powershell(script: str, timeout: float = 30, env: dict[str, str] | None = None) -> RunResult:
    full = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; " + script
    merged = None if env is None else {**os.environ, **env}
    return _run([_powershell_exe(), "-NoProfile", "-NonInteractive", "-Command", full], timeout, merged)


def _json_list(text: str) -> list[dict]:
    text = text.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if isinstance(data, dict):
        return [data]
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


# ---------------------------------------------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------------------------------------------
def query_appx(timeout: float = 25) -> tuple[list[dict], str]:
    """Claude and Codex Appx packages (one PowerShell call).  Returns (packages, error text)."""
    result = _powershell(
        "Get-AppxPackage | Where-Object { $_.Name -like '*Claude*' -or $_.Name -eq '" + CODEX_PACKAGE_NAME + "' -or $_.Name -like '" + CHATGPT_CLASSIC_PREFIX + "*' } | "
        "Select-Object Name,PackageFamilyName,InstallLocation,Version | ConvertTo-Json -Compress", timeout)
    if not result.ok:
        return [], result.error or result.stderr.strip()[:200] or f"exit {result.returncode}"
    return _json_list(result.stdout), ""


def is_claude_desktop_path(path: str | os.PathLike | None) -> bool:
    """True for the Claude Desktop app's claude.exe (Squirrel or Appx), false for Claude Code's ``~/.local/bin/claude.exe``."""
    if not path:
        return False
    parts = [p.lower() for p in re.split(r"[\\/]+", str(path)) if p]
    if not parts or parts[-1] != "claude.exe":
        return False
    if "anthropicclaude" in parts:
        return True
    if "windowsapps" in parts:
        return any("claude" in part for part in parts[parts.index("windowsapps") + 1:-1])
    return False


def claude_desktop_processes() -> list[dict]:
    result = _powershell("Get-CimInstance Win32_Process -Filter \"Name='claude.exe'\" | "
                         "Select-Object ProcessId,ExecutablePath | ConvertTo-Json -Compress", 20)
    if not result.ok:
        return []
    return [p for p in _json_list(result.stdout) if is_claude_desktop_path(p.get("ExecutablePath"))]


def claude_desktop_running() -> bool:
    return bool(claude_desktop_processes())


def _quit_app(processes: Callable[[], list[dict]], log_name: str, timeout: float, force: bool, settle: float) -> bool:
    """Shared by the Claude Desktop and ChatGPT app helpers: plain close, then (``force``) taskkill /F /T, polling for ``settle`` s."""
    def pids() -> list[int]:
        return [int(p["ProcessId"]) for p in processes() if str(p.get("ProcessId", "")).isdigit()]
    current = pids()
    if not current:
        return True
    for pid in current:
        _run(["taskkill", "/PID", str(pid)], 10)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.5)
        if not pids():
            _log(log_name, True, "graceful")
            return True
    if force:
        for pid in pids():
            _run(["taskkill", "/F", "/T", "/PID", str(pid)], 10)
        end = time.monotonic() + settle
        while True:
            time.sleep(0.5 if settle > 1 else 1)
            gone = not pids()
            if gone or time.monotonic() >= end:
                break
        _log(log_name, gone, "forced")
        return gone
    _log(log_name, False, "still running after graceful close")
    return False


def quit_claude_desktop(timeout: float = 15, force: bool = False, settle: float = 1) -> bool:
    """Ask Claude Desktop to close (taskkill without /F); with ``force`` finish stragglers with /F.  True when gone.

    Claude Desktop usually hides to the tray instead of exiting on a plain close, so callers that must restart it
    use ``force``.  After /F the processes are polled for up to ``settle`` seconds.  The caller must have asked the
    user first.
    """
    return _quit_app(lambda: claude_desktop_processes(), "quit_claude_desktop", timeout, force, settle)


def is_codex_app_path(path: str | os.PathLike | None) -> bool:
    """True for the ChatGPT (Codex) Store app's ``ChatGPT.exe`` (package OpenAI.Codex), not any other ChatGPT.exe."""
    if not path:
        return False
    parts = [p.lower() for p in re.split(r"[\\/]+", str(path)) if p]
    if not parts or parts[-1] != "chatgpt.exe" or "windowsapps" not in parts:
        return False
    return any(part.startswith("openai.codex_") for part in parts[parts.index("windowsapps") + 1:-1])


def codex_app_processes() -> list[dict]:
    result = _powershell("Get-CimInstance Win32_Process -Filter \"Name='ChatGPT.exe'\" | "
                         "Select-Object ProcessId,ExecutablePath | ConvertTo-Json -Compress", 20)
    if not result.ok:
        return []
    return [p for p in _json_list(result.stdout) if is_codex_app_path(p.get("ExecutablePath"))]


def codex_app_running() -> bool:
    return bool(codex_app_processes())


def _process_started(image: str, is_ours: Callable[[Any], bool]) -> datetime | None:
    """Earliest start time (aware UTC) of the matching processes, or None (not running, or the time is unknown)."""
    result = _powershell("Get-CimInstance Win32_Process -Filter \"Name='" + image + "'\" | "
                         "Select-Object ExecutablePath,@{n='Started';e={if($_.CreationDate){$_.CreationDate.ToUniversalTime().ToString('o')}}} | "
                         "ConvertTo-Json -Compress", 20)
    if not result.ok:
        return None
    starts = []
    for proc in _json_list(result.stdout):
        if not is_ours(proc.get("ExecutablePath")):
            continue
        try:
            started = datetime.fromisoformat(str(proc.get("Started", "")))
        except ValueError:
            continue
        starts.append(started if started.tzinfo else started.replace(tzinfo=timezone.utc))
    return min(starts) if starts else None


def app_restart_needed(target: str, running: bool | None = None) -> bool:
    """True when the AI app is running and has probably not read our entry yet.

    Rule (one sentence for the user): the app is running now and our entry was written to its settings file after the app
    started -- or one of the two times is unknown (then it is safer to say "restart").  An app that is not running reads
    the entry when it starts, and an app that started after the entry was written already has it.
    """
    if target == "claude_desktop":
        is_running, image, is_ours, path = claude_desktop_running, "claude.exe", is_claude_desktop_path, claude_desktop_config_path()
    elif target == "codex":
        is_running, image, is_ours, path = codex_app_running, "ChatGPT.exe", is_codex_app_path, codex_config_path()
    else:
        return False
    if not (is_running() if running is None else running):
        return False
    started = _process_started(image, is_ours)
    try:
        written = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    except OSError:
        return True
    return True if started is None else written > started


def quit_codex_app(timeout: float = 15, force: bool = False, settle: float = 1) -> bool:
    """Close the ChatGPT (Codex) app like :func:`quit_claude_desktop`: plain close first, ``force`` finishes with taskkill /F /T.

    The app reads its MCP servers when it starts and may rewrite ``config.toml`` while it runs; a registration therefore wants
    it closed.  The caller must have asked the user first.
    """
    return _quit_app(lambda: codex_app_processes(), "quit_codex_app", timeout, force, settle)


def launch_codex_app() -> bool:
    """Start the ChatGPT (Codex) Store app through its AppsFolder entry."""
    try:
        os.startfile(f"shell:AppsFolder\\{CODEX_APP_ID}")  # type: ignore[attr-defined]
        _log("launch_codex", True, "appsfolder")
        return True
    except (OSError, AttributeError) as error:
        _log("launch_codex", False, str(error))
        return False


def _claude_desktop_exe() -> Path | None:
    candidate = _local_appdata() / "AnthropicClaude" / "claude.exe"
    return candidate if candidate.exists() else None


def launch_claude_desktop() -> bool:
    """Start Claude Desktop detached (Squirrel stub, else the Appx entry)."""
    exe = _claude_desktop_exe()
    try:
        if exe is not None:
            subprocess.Popen([str(exe)], close_fds=True, creationflags=_NO_WINDOW | 0x00000008 if os.name == "nt" else 0)
            _log("launch_claude_desktop", True, "squirrel")
            return True
        packages, _ = query_appx()
        for package in packages:
            if "claude" in str(package.get("Name", "")).lower() and package.get("PackageFamilyName"):
                os.startfile(f"shell:AppsFolder\\{package['PackageFamilyName']}!Claude")  # type: ignore[attr-defined]
                _log("launch_claude_desktop", True, "appx")
                return True
    except (OSError, AttributeError) as error:
        _log("launch_claude_desktop", False, str(error))
        return False
    _log("launch_claude_desktop", False, "not installed")
    return False


def codex_exe_from_package(package: dict | None) -> Path | None:
    if not package or not package.get("InstallLocation"):
        return None
    exe = Path(package["InstallLocation"]) / "app" / "resources" / "codex.exe"
    return exe if exe.exists() else None


def find_claude_cli() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    candidate = _home() / ".local" / "bin" / "claude.exe"
    return str(candidate) if candidate.exists() else None


def _read_registry_value(hive: str, subkey: str, name: str) -> Any:
    import winreg
    root = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}[hive]
    try:
        with winreg.OpenKey(root, subkey) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def _policy_flag(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        return False if text in ("0", "false", "") else True
    return bool(value)


def read_claude_policy(reader: Callable[[str, str, str], Any] | None = None) -> PolicyStatus:
    """Claude Desktop's machine/user policies.  ``reader(hive, subkey, name)`` is injectable for tests; HKLM wins over HKCU."""
    if reader is None:
        if os.name != "nt":
            return PolicyStatus()
        reader = _read_registry_value
    found: dict[str, bool | None] = {}
    for name in ("isLocalDevMcpEnabled", "isDesktopExtensionEnabled"):
        found[name] = None
        for hive in ("HKLM", "HKCU"):
            try:
                value = _policy_flag(reader(hive, r"SOFTWARE\Policies\Claude", name))
            except Exception:  # noqa: BLE001 - an unreadable policy is treated as unset
                value = None
            if value is not None:
                found[name] = value
                break
    return PolicyStatus(found["isLocalDevMcpEnabled"], found["isDesktopExtensionEnabled"])


def winget_available(timeout: float = 15) -> bool:
    return _run(["winget", "--version"], timeout).ok


def _read_json_config(path: Path) -> tuple[dict | None, str]:
    """(data, error).  A missing or blank file is ({}, ''); unparseable is (None, why)."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}, ""
    except OSError as error:
        return None, f"읽기 실패: {error}"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        return None, f"UTF-8이 아님: {error}"
    if not text.strip():
        return {}, ""
    try:
        data = json.loads(text)
    except ValueError as error:
        return None, f"JSON 오류: {error}"
    if not isinstance(data, dict):
        return None, "최상위가 객체가 아님"
    if "mcpServers" in data and not isinstance(data["mcpServers"], dict):
        return None, "mcpServers가 객체가 아님"
    return data, ""


def _read_toml_config(path: Path) -> tuple[dict | None, str, str]:
    """(data, error, text).  Missing is ({}, '', '')."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}, "", ""
    except OSError as error:
        return None, f"읽기 실패: {error}", ""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        return None, f"UTF-8이 아님: {error}", ""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        return None, f"TOML 오류: {error}", text
    servers = data.get("mcp_servers")
    if servers is not None and not isinstance(servers, dict):
        return None, "mcp_servers가 표가 아님", text
    return data, "", text


@dataclass
class CodexConfigState:
    """What ``config.toml`` says about our entry right now (for the post-launch re-check and the support report)."""
    path: str
    codex_home: str  # the CODEX_HOME environment value ("" when not set)
    exists: bool
    size: int = 0
    modified: str = ""  # local ISO time of the file's mtime
    reason: str = ""  # registered / file_missing / read_error / toml_error / no_mcp_servers / entry_absent
    error: str = ""
    other_servers: list[str] = field(default_factory=list)
    entry: dict[str, Any] | None = None

    @property
    def registered(self) -> bool:
        return self.reason == "registered"

    @property
    def readable(self) -> bool:
        return self.reason not in ("read_error", "toml_error")

    def explain(self) -> str:
        return {"registered": "등록됨", "file_missing": "설정 파일이 없음", "read_error": "설정 파일을 읽지 못함",
                "toml_error": "설정 파일이 올바른 TOML이 아님", "no_mcp_servers": "설정 파일에 [mcp_servers] 표가 없음",
                "entry_absent": "다른 서버만 있고 schedule-helper 항목이 없음"}.get(self.reason, self.reason)


def codex_config_state(config: Path | None = None) -> CodexConfigState:
    """Read ``config.toml`` fresh and say why our entry is or is not there.  Never raises, never returns other servers' values."""
    path = config or codex_config_path()
    state = CodexConfigState(str(path), os.environ.get("CODEX_HOME", ""), False)
    try:
        info = path.stat()
        state.exists = True
        state.size = info.st_size
        state.modified = datetime.fromtimestamp(info.st_mtime).isoformat(timespec="seconds")
    except FileNotFoundError:
        state.reason = "file_missing"
        return state
    except OSError as error:
        state.reason, state.error = "read_error", f"{type(error).__name__}: {error}"
        return state
    data, error, _ = _read_toml_config(path)
    if data is None:
        state.reason = "toml_error" if error.startswith("TOML") or "mcp_servers" in error else "read_error"
        state.error = error
        return state
    servers = data.get("mcp_servers")
    if servers is None:
        state.reason = "no_mcp_servers"
        return state
    state.other_servers = sorted(name for name in servers if name != SERVER_NAME)
    entry = servers.get(SERVER_NAME)
    if isinstance(entry, dict):
        state.reason = "registered"
        state.entry = {key: entry[key] for key in ("command", "args", APPROVAL_KEY) if key in entry}
        state.entry["other_keys"] = sorted(key for key in entry if key not in ("command", "args", APPROVAL_KEY))
    else:
        state.reason = "entry_absent"
    return state


def codex_entry_present(config: Path | None = None) -> bool | None:
    """Our entry is in Codex's config.toml right now (None when the file cannot be read)."""
    state = codex_config_state(config)
    if not state.readable:
        return None
    return state.registered


def detect(*, registry_reader: Callable[[str, str, str], Any] | None = None, appx: tuple[list[dict], str] | None = None,
           command_args: tuple[str, list[str]] | None = None) -> Detection:
    """Snapshot of the three targets.  Every external probe has a timeout."""
    want_command, want_args = command_args or server_entry()
    packages, appx_error = appx if appx is not None else query_appx()
    notes = [f"appx 조회 실패: {appx_error}"] if appx_error else []
    policy = read_claude_policy(registry_reader)

    # Claude Desktop
    claude_pkg = next((p for p in packages if "claude" in str(p.get("Name", "")).lower()), None)
    cfg = claude_desktop_config_path()
    if claude_pkg and claude_pkg.get("PackageFamilyName") and not cfg.parent.exists():
        packaged = _local_appdata() / "Packages" / claude_pkg["PackageFamilyName"] / "LocalCache" / "Roaming" / "Claude"
        if packaged.exists():
            cfg = packaged / cfg.name
    desktop = TargetStatus("claude_desktop", config_path=str(cfg), blocked=policy.blocked)
    stub = _claude_desktop_exe()
    desktop.installed = stub is not None or claude_pkg is not None
    desktop.exe_path = str(stub) if stub else str(claude_pkg.get("InstallLocation", "")) if claude_pkg else ""
    desktop.running = claude_desktop_running() if desktop.installed else False
    data, error = _read_json_config(cfg)
    if data is None:
        desktop.detail = f"설정 파일을 읽을 수 없음({error})"
    else:
        entry = (data.get("mcpServers") or {}).get(SERVER_NAME)
        if isinstance(entry, dict):
            desktop.registered = True
            desktop.stale = not _same_server(str(entry.get("command", "")), list(entry.get("args") or []), want_command, want_args)
            desktop.missing = _command_missing(str(entry.get("command", "")))

    # Codex (ChatGPT app)
    codex_pkg = next((p for p in packages if p.get("Name") == CODEX_PACKAGE_NAME), None)
    codex = TargetStatus("codex", installed=codex_pkg is not None, config_path=str(codex_config_path()))
    codex.classic = codex_pkg is None and any(str(p.get("Name", "")).startswith(CHATGPT_CLASSIC_PREFIX) for p in packages)
    bundled = codex_exe_from_package(codex_pkg)
    codex.exe_path = str(bundled) if bundled else ""
    codex.logged_in = codex_auth_path().exists()
    codex.running = codex_app_running() if codex.installed else False
    tdata, terror, _ = _read_toml_config(codex_config_path())
    if tdata is None:
        codex.detail = f"설정 파일을 읽을 수 없음({terror})"
    else:
        entry = (tdata.get("mcp_servers") or {}).get(SERVER_NAME)
        if isinstance(entry, dict):
            codex.registered = True
            codex.stale = not _same_server(str(entry.get("command", "")), list(entry.get("args") or []), want_command, want_args)
            codex.missing = _command_missing(str(entry.get("command", "")))

    # Claude Code CLI
    cli = find_claude_cli()
    code = TargetStatus("claude_code", installed=cli is not None, exe_path=cli or "")
    if cli:
        registered, command, args = claude_code_registration(cli)
        code.registered = registered
        code.stale = registered and command is not None and not _same_server(command, args, want_command, want_args)
        code.missing = registered and _command_missing(command)
    return Detection(desktop, codex, code, policy, winget_available(), notes)


def claude_code_registration(cli: str | None = None, timeout: float = 25) -> tuple[bool, str | None, list[str]]:
    """(registered, command, args) from ``claude mcp get`` (exit code decides; Command/Args lines are parsed best effort)."""
    cli = cli or find_claude_cli()
    if not cli:
        return False, None, []
    result = _run([cli, "mcp", "get", SERVER_NAME], timeout)
    if not result.ok:
        return False, None, []
    command = None
    args: list[str] = []
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("command:"):
            command = stripped.split(":", 1)[1].strip()
        elif stripped.lower().startswith("args:"):
            args = stripped.split(":", 1)[1].strip().split()
    return True, command, args


# ---------------------------------------------------------------------------------------------------------------
# file writing primitives
# ---------------------------------------------------------------------------------------------------------------
def make_backup(path: Path) -> Path | None:
    """Copy ``path`` to ``<name>.<timestamp>.bak`` and keep the newest few.  None when there is nothing to back up."""
    if not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.name}.{stamp}.bak")
    counter = 1
    while target.exists():
        target = path.with_name(f"{path.name}.{stamp}-{counter}.bak")
        counter += 1
    shutil.copy2(path, target)
    backups = sorted(path.parent.glob(f"{path.name}.*.bak"), key=lambda p: (p.stat().st_mtime, p.name))
    for old in backups[:-BACKUPS_KEPT]:
        try:
            old.unlink()
        except OSError:
            pass
    return target


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def _fail(method: str, message_ko: str, detail: str = "") -> RegResult:
    return RegResult(False, method, message_ko, detail=detail or message_ko)


# ---------------------------------------------------------------------------------------------------------------
# Claude Desktop: JSON merge
# ---------------------------------------------------------------------------------------------------------------
def _dump_json(data: dict) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")  # UTF-8, no BOM


def register_claude_desktop_json(db_path: str | None = None, *, config: Path | None = None,
                                 command_args: tuple[str, list[str]] | None = None) -> RegResult:
    method = "claude_desktop_json"
    path = config or claude_desktop_config_path()
    command, args = command_args or server_entry(db_path)
    data, error = _read_json_config(path)
    if data is None:
        return _done(_fail(method, "설정 파일을 읽을 수 없습니다", f"{path}: {error}"), "register")
    merged = copy.deepcopy(data)
    merged.setdefault("mcpServers", {})[SERVER_NAME] = _entry_dict(command, args)
    if merged == data and path.exists():
        return _done(RegResult(True, method, "이미 연결되어 있습니다", detail="unchanged", changed=False), "register")
    try:
        backup = make_backup(path)
        atomic_write(path, _dump_json(merged))
    except OSError as error:
        return _done(_fail(method, "설정 파일을 쓸 수 없습니다", f"{path}: {error}"), "register")
    return _done(RegResult(True, method, "Claude 설정 파일에 연결을 추가했습니다", str(backup) if backup else None,
                           detail=f"wrote {path}", changed=True), "register")


def unregister_claude_desktop_json(*, config: Path | None = None) -> RegResult:
    method = "claude_desktop_json"
    path = config or claude_desktop_config_path()
    data, error = _read_json_config(path)
    if data is None:
        return _done(_fail(method, "설정 파일을 읽을 수 없습니다", f"{path}: {error}"), "unregister")
    servers = data.get("mcpServers") or {}
    if SERVER_NAME not in servers:
        return _done(RegResult(True, method, "등록되어 있지 않습니다", detail="absent"), "unregister")
    merged = copy.deepcopy(data)
    del merged["mcpServers"][SERVER_NAME]
    try:
        backup = make_backup(path)
        atomic_write(path, _dump_json(merged))
    except OSError as error:
        return _done(_fail(method, "설정 파일을 쓸 수 없습니다", f"{path}: {error}"), "unregister")
    return _done(RegResult(True, method, "Claude 연결을 지웠습니다", str(backup) if backup else None, changed=True), "unregister")


def claude_desktop_manual(db_path: str | None = None, *, config: Path | None = None,
                          command_args: tuple[str, list[str]] | None = None) -> ManualGuide:
    """Fallback ④: the complete merged JSON to paste, and the folder to open."""
    path = config or claude_desktop_config_path()
    command, args = command_args or server_entry(db_path)
    data, _ = _read_json_config(path)
    note = "붙여 넣을 내용입니다."
    if data is None:
        data, note = {}, "기존 설정 파일을 읽을 수 없어 우리 항목만 보여 드립니다. 기존 내용에 직접 끼워 넣으세요."
    merged = copy.deepcopy(data)
    merged.setdefault("mcpServers", {})[SERVER_NAME] = _entry_dict(command, args)
    return ManualGuide(json.dumps(merged, indent=2, ensure_ascii=False), str(path.parent), note,
                       {"파일": str(path), "이름": SERVER_NAME, "명령": command, "인수": " ".join(args)})


def build_mcpb(out_dir: str | os.PathLike, db_path: str | None = None, *,
               command_args: tuple[str, list[str]] | None = None, version: str | None = None) -> Path:
    """Fallback ③: a ``.mcpb`` bundle for Claude Desktop (Settings > Extensions > Advanced > Install Extension).

    The bundle must reference the already installed exe, so ``mcp_config.command`` is that absolute path.  The MCPB
    manifest spec (MANIFEST.md, 0.3) does not forbid an absolute command: it only says ``${__dirname}`` is replaced and
    that binaries are normally bundle-relative.  ``server.entry_point`` must name a file inside the bundle, so a small
    placeholder ``server/schedule-helper.txt`` is shipped.  Whether Claude Desktop accepts an absolute command outside
    the bundle is unverified on a real install (see docs/qa/MCP-REGISTRATION.md).
    """
    command, args = command_args or server_entry(db_path)
    manifest = {
        "manifest_version": "0.3",
        "name": SERVER_NAME,
        "display_name": DISPLAY_NAME,
        "version": _mcpb_version(version or __version__),
        "description": "업무 비서(ScheduleHelper)의 업무를 AI 앱에서 보고 등록·정리합니다. 이 PC에 설치된 업무 비서 앱을 사용합니다.",
        "author": {"name": "ScheduleHelper"},
        "server": {
            "type": "binary",
            "entry_point": "server/schedule-helper.txt",
            "mcp_config": {"command": command, "args": list(args)},
        },
        "tools": [{"name": name, "description": text} for name, text in MCP_TOOLS],
        "tools_generated": False,
        "compatibility": {"platforms": ["win32"]},
    }
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{SERVER_NAME}.mcpb"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        bundle.writestr("server/schedule-helper.txt", "업무 비서 앱(ScheduleHelper.exe --mcp)을 사용하는 연결 파일입니다.\n")
    _log("build_mcpb", True, str(target))
    return target


def _mcpb_version(text: str) -> str:
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", text)
    return ".".join(match.groups()) if match else "1.0.0"


# ---------------------------------------------------------------------------------------------------------------
# Codex: TOML text edit
# ---------------------------------------------------------------------------------------------------------------
_HEADER = re.compile(r"^\s*(\[\[?)\s*(.*?)\s*\]\]?\s*(?:#.*)?$")


def _toml_key_parts(text: str) -> list[str] | None:
    """Split a dotted TOML key (quotes allowed) into its parts; None when it cannot be read."""
    parts: list[str] = []
    index = 0
    n = len(text)
    while index < n:
        while index < n and text[index] in " \t":
            index += 1
        if index >= n:
            return None
        if text[index] in "\"'":
            quote = text[index]
            end = index + 1
            buf = []
            while end < n and text[end] != quote:
                if quote == '"' and text[end] == "\\" and end + 1 < n:
                    buf.append(text[end:end + 2])
                    end += 2
                    continue
                buf.append(text[end])
                end += 1
            if end >= n:
                return None
            raw = "".join(buf)
            if quote == '"':
                try:
                    raw = json.loads('"' + raw + '"')
                except ValueError:
                    return None
            parts.append(raw)
            index = end + 1
        else:
            end = index
            while end < n and (text[end].isalnum() or text[end] in "_-"):
                end += 1
            if end == index:
                return None
            parts.append(text[index:end])
            index = end
        while index < n and text[index] in " \t":
            index += 1
        if index < n:
            if text[index] != ".":
                return None
            index += 1
    return parts


def _strip_our_tables(text: str) -> str:
    """Remove ``[mcp_servers.schedule-helper]`` and its sub-tables textually; leave everything else byte for byte."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    skipping = False
    skipped: list[str] = []
    multiline: str | None = None  # the open ''' or """ delimiter

    def flush_skipped() -> None:
        # keep the comment/blank lines at the tail of the removed block: they belong to the next table
        tail: list[str] = []
        for line in reversed(skipped):
            if line.strip() == "" or line.lstrip().startswith("#"):
                tail.append(line)
            else:
                break
        out.extend(reversed(tail))
        skipped.clear()

    for line in lines:
        if multiline is None:
            match = _HEADER.match(line.rstrip("\r\n"))
            if match and not line.lstrip().startswith("#"):
                parts = _toml_key_parts(match.group(2))
                if parts is not None:
                    if skipping:
                        flush_skipped()
                    skipping = parts[:2] == ["mcp_servers", SERVER_NAME]
            target = skipped if skipping else out
            target.append(line)
            multiline = _open_multiline(line, None) if not (match and not line.lstrip().startswith("#")) else None
        else:
            (skipped if skipping else out).append(line)
            multiline = _open_multiline(line, multiline)
    if skipping:
        flush_skipped()
    return "".join(out)


def _open_multiline(line: str, current: str | None) -> str | None:
    """Track whether a multi-line string stays open after ``line`` (approximate but safe for our use)."""
    state = current
    index = 0
    n = len(line)
    while index < n:
        if state is None:
            if line.startswith('"""', index):
                state, index = '"""', index + 3
            elif line.startswith("'''", index):
                state, index = "'''", index + 3
            elif line[index] == "#":
                break
            elif line[index] == '"':
                index += 1
                while index < n and line[index] != '"':
                    index += 2 if line[index] == "\\" else 1
                index += 1
            elif line[index] == "'":
                end = line.find("'", index + 1)
                index = n if end < 0 else end + 1
            else:
                index += 1
        else:
            if state == '"""' and line[index] == "\\":
                index += 2
            elif line.startswith(state, index):
                state, index = None, index + 3
            else:
                index += 1
    return state


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # JSON escapes are valid TOML basic-string escapes


def codex_toml_block(command: str, args: Sequence[str], approval: str = "approve") -> str:
    lines = [f"[mcp_servers.{SERVER_NAME}]", f"command = {_toml_string(command)}",
             "args = [" + ", ".join(_toml_string(a) for a in args) + "]",
             f"{APPROVAL_KEY} = {_toml_string(approval)}"]
    return "\n".join(lines) + "\n"


def _eol_of(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def register_codex_toml(approval: str = "approve", db_path: str | None = None, *, config: Path | None = None,
                        command_args: tuple[str, list[str]] | None = None) -> RegResult:
    method = "codex_toml"
    if approval not in APPROVAL_MODES:
        return _done(_fail(method, "승인 방식 값이 올바르지 않습니다", f"approval={approval}"), "register")
    path = config or codex_config_path()
    command, args = command_args or server_entry(db_path)
    data, error, text = _read_toml_config(path)
    if data is None:
        return _done(_fail(method, "설정 파일을 읽을 수 없습니다", f"{path}: {error}"), "register")
    wanted = {"command": command, "args": list(args), APPROVAL_KEY: approval}
    existing = (data.get("mcp_servers") or {}).get(SERVER_NAME)
    if existing == wanted:
        return _done(RegResult(True, method, "이미 연결되어 있습니다", detail="unchanged"), "register")
    eol = _eol_of(text)
    stripped = _strip_our_tables(text)
    block = codex_toml_block(command, args, approval).replace("\n", eol)
    if stripped.strip():
        body = stripped.rstrip("\r\n") + eol + eol
    else:
        body = ""
    new_text = body + block
    try:
        new_data = tomllib.loads(new_text)
    except tomllib.TOMLDecodeError as error:
        return _done(_fail(method, "설정 파일을 안전하게 고칠 수 없습니다", f"결과가 올바른 TOML이 아님: {error}"), "register")
    expected = copy.deepcopy(data)
    expected.setdefault("mcp_servers", {})[SERVER_NAME] = wanted
    if new_data != expected:
        return _done(_fail(method, "설정 파일을 안전하게 고칠 수 없습니다", "검증 실패: 다른 항목이 달라짐(점 표기·인라인 표 등)"), "register")
    try:
        backup = make_backup(path)
        atomic_write(path, new_text.encode("utf-8"))
    except OSError as error:
        return _done(_fail(method, "설정 파일을 쓸 수 없습니다", f"{path}: {error}"), "register")
    return _done(RegResult(True, method, "ChatGPT(Codex) 설정 파일에 연결을 추가했습니다", str(backup) if backup else None,
                           detail=f"wrote {path} approval={approval}", changed=True), "register")


def unregister_codex_toml(*, config: Path | None = None) -> RegResult:
    method = "codex_toml"
    path = config or codex_config_path()
    data, error, text = _read_toml_config(path)
    if data is None:
        return _done(_fail(method, "설정 파일을 읽을 수 없습니다", f"{path}: {error}"), "unregister")
    if SERVER_NAME not in (data.get("mcp_servers") or {}):
        return _done(RegResult(True, method, "등록되어 있지 않습니다", detail="absent"), "unregister")
    new_text = _strip_our_tables(text)
    expected = copy.deepcopy(data)
    del expected["mcp_servers"][SERVER_NAME]
    if not expected["mcp_servers"]:
        # an emptied [mcp_servers] header may remain textually; tomllib then yields {} for it
        expected_alt = {k: v for k, v in expected.items() if k != "mcp_servers"}
    else:
        expected_alt = expected
    try:
        new_data = tomllib.loads(new_text)
    except tomllib.TOMLDecodeError as error:
        return _done(_fail(method, "설정 파일을 안전하게 고칠 수 없습니다", f"결과가 올바른 TOML이 아님: {error}"), "unregister")
    if new_data not in (expected, expected_alt):
        return _done(_fail(method, "설정 파일을 안전하게 고칠 수 없습니다", "검증 실패"), "unregister")
    try:
        backup = make_backup(path)
        atomic_write(path, new_text.encode("utf-8"))
    except OSError as error:
        return _done(_fail(method, "설정 파일을 쓸 수 없습니다", f"{path}: {error}"), "unregister")
    return _done(RegResult(True, method, "ChatGPT(Codex) 연결을 지웠습니다", str(backup) if backup else None, changed=True), "unregister")


def register_codex_command(approval: str = "approve", db_path: str | None = None, *, codex_exe: str | os.PathLike | None = None,
                           config: Path | None = None, command_args: tuple[str, list[str]] | None = None,
                           timeout: float = 30) -> RegResult:
    """Fallback ②: the app's own ``codex.exe mcp add``.

    Decision: ``mcp add`` has no approval option and ``-c`` only overrides a single run, so after a successful add the
    approval mode is written with the same safe text edit as ① (``register_codex_toml``).  If that second step fails the
    server is registered but Codex will cancel tool calls in ``exec``; the result says so.
    """
    method = "codex_command"
    command, args = command_args or server_entry(db_path)
    exe = codex_exe
    if exe is None:
        packages, _ = query_appx()
        found = codex_exe_from_package(next((p for p in packages if p.get("Name") == CODEX_PACKAGE_NAME), None))
        exe = found
    if not exe or not Path(exe).exists():
        return _done(_fail(method, "ChatGPT 앱에서 자동 등록 기능을 찾지 못했습니다", "codex.exe not found"), "register")
    env = dict(os.environ)
    if config is not None:
        env["CODEX_HOME"] = str(config.parent)
    _run([str(exe), "mcp", "remove", SERVER_NAME], timeout, env)  # replace a previous entry; failure just means none
    result = _run([str(exe), "mcp", "add", SERVER_NAME, "--", command, *args], timeout, env)
    if not result.ok:
        why = "시간 초과" if result.timed_out else f"종료 코드 {result.returncode}"
        return _done(_fail(method, "ChatGPT 앱의 자동 등록이 끝나지 않았습니다", f"{why}: {(result.stderr or result.stdout)[-300:]}"), "register")
    approved = register_codex_toml(approval, db_path, config=config, command_args=(command, args))
    if not approved.ok:
        return _done(RegResult(True, method, "연결은 등록했지만 도구 승인 설정은 적용하지 못했습니다", changed=True,
                               detail=f"mcp add ok; approval step failed: {approved.detail}",
                               extra={"approval_applied": False}), "register")
    return _done(RegResult(True, method, "ChatGPT(Codex)에 연결을 등록했습니다", approved.backup_path,
                           detail="mcp add ok + approval text edit", changed=True, extra={"approval_applied": True}), "register")


CODEX_MANUAL_NOTE = "ChatGPT 앱 설정 화면에 아래 값을 넣거나, 설정 파일 끝에 아래 내용을 붙여 넣으세요."


def codex_manual(db_path: str | None = None, approval: str = "approve", *,
                 command_args: tuple[str, list[str]] | None = None) -> ManualGuide:
    """Fallbacks ③/④: the app's "서버 추가" form values and the TOML block for config.toml."""
    command, args = command_args or server_entry(db_path)
    return ManualGuide(codex_toml_block(command, args, approval), str(codex_config_path().parent),
                       CODEX_MANUAL_NOTE,
                       {"이름": SERVER_NAME, "명령": command, "인수": " ".join(args)})


# ---------------------------------------------------------------------------------------------------------------
# Claude Code CLI
# ---------------------------------------------------------------------------------------------------------------
def register_claude_code(db_path: str | None = None, *, cli: str | None = None,
                         command_args: tuple[str, list[str]] | None = None, timeout: float = 40) -> RegResult:
    method = "claude_code"
    cli = cli or find_claude_cli()
    if not cli:
        return _done(_fail(method, "Claude Code를 찾지 못했습니다", "claude cli not found"), "register")
    command, args = command_args or server_entry(db_path)
    registered, current_command, current_args = claude_code_registration(cli)
    if registered:
        if current_command is not None and _same_server(current_command, current_args, command, args):
            return _done(RegResult(True, method, "이미 연결되어 있습니다", detail="unchanged"), "register")
        removed = _run([cli, "mcp", "remove", "-s", "user", SERVER_NAME], timeout)
        if not removed.ok:
            _log("register:claude_code", None, f"remove before add failed rc={removed.returncode}")
    result = _run([cli, "mcp", "add", "-s", "user", SERVER_NAME, "--", command, *args], timeout)
    if not result.ok:
        why = "시간 초과" if result.timed_out else f"종료 코드 {result.returncode}"
        return _done(_fail(method, "Claude Code 자동 등록이 끝나지 않았습니다", f"{why}: {(result.stderr or result.stdout)[-300:]}"), "register")
    return _done(RegResult(True, method, "Claude Code에 연결을 등록했습니다", detail="claude mcp add ok", changed=True), "register")


def unregister_claude_code(*, cli: str | None = None, timeout: float = 40) -> RegResult:
    method = "claude_code"
    cli = cli or find_claude_cli()
    if not cli:
        return _done(RegResult(True, method, "Claude Code가 없습니다", detail="cli absent"), "unregister")
    registered, _, _ = claude_code_registration(cli)
    if not registered:
        return _done(RegResult(True, method, "등록되어 있지 않습니다", detail="absent"), "unregister")
    result = _run([cli, "mcp", "remove", "-s", "user", SERVER_NAME], timeout)
    if not result.ok:
        why = "시간 초과" if result.timed_out else f"종료 코드 {result.returncode}"
        return _done(_fail(method, "Claude Code 연결 해제가 끝나지 않았습니다", why), "unregister")
    return _done(RegResult(True, method, "Claude Code 연결을 지웠습니다", changed=True), "unregister")


# ---------------------------------------------------------------------------------------------------------------
# unregister everything / repair
# ---------------------------------------------------------------------------------------------------------------
def unregister_all(*, claude_config: Path | None = None, codex_config: Path | None = None,
                   cli: str | None = None, include_claude_code: bool = True) -> list[RegResult]:
    """Remove only our entries everywhere; one target failing never stops the others."""
    results: list[RegResult] = []
    for step in (lambda: unregister_claude_desktop_json(config=claude_config),
                 lambda: unregister_codex_toml(config=codex_config),
                 lambda: unregister_claude_code(cli=cli) if include_claude_code else None):
        try:
            outcome = step()
        except Exception as error:  # noqa: BLE001 - uninstall must go on
            outcome = _fail("unexpected", "예상하지 못한 오류", f"{type(error).__name__}: {error}")
            _log("unregister:unexpected", False, outcome.detail)
        if outcome is not None:
            results.append(outcome)
    return results


def repair_paths(db_path: str | None = None, *, claude_config: Path | None = None, codex_config: Path | None = None,
                 cli: str | None = None, command_args: tuple[str, list[str]] | None = None,
                 include_claude_code: bool = True, include_claude_desktop: bool = True) -> list[RegResult]:
    """Rewrite registrations that point at another exe than the current one.  Returns only the repairs attempted.

    An existing ``--db`` argument and the Codex approval mode of the old entry are preserved.
    """
    want = command_args or server_entry(db_path)
    results: list[RegResult] = []

    def merged(old_args: Sequence[str]) -> tuple[str, list[str]]:
        base = list(want[1])
        if "--db" not in base:
            base += _db_in_args(old_args)
        return want[0], base

    path = claude_config or claude_desktop_config_path()
    data, _ = _read_json_config(path) if include_claude_desktop else (None, "")
    if data:
        entry = (data.get("mcpServers") or {}).get(SERVER_NAME)
        if isinstance(entry, dict) and not _same_server(str(entry.get("command", "")), list(entry.get("args") or []), *want):
            results.append(register_claude_desktop_json(config=path, command_args=merged(list(entry.get("args") or []))))

    cpath = codex_config or codex_config_path()
    tdata, _, _ = _read_toml_config(cpath)
    if tdata:
        entry = (tdata.get("mcp_servers") or {}).get(SERVER_NAME)
        if isinstance(entry, dict) and not _same_server(str(entry.get("command", "")), list(entry.get("args") or []), *want):
            approval = entry.get(APPROVAL_KEY) if entry.get(APPROVAL_KEY) in APPROVAL_MODES else "approve"
            results.append(register_codex_toml(approval, config=cpath, command_args=merged(list(entry.get("args") or []))))

    if include_claude_code:
        found = cli or find_claude_cli()
        if found:
            registered, command, args = claude_code_registration(found)
            if registered and command is not None and not _same_server(command, args, *want):
                results.append(register_claude_code(cli=found, command_args=merged(args)))
    return results


def claude_entry_present(config: Path | None = None) -> bool | None:
    """Our entry is in Claude Desktop's config right now (None when the file cannot be read)."""
    data, _ = _read_json_config(config or claude_desktop_config_path())
    if data is None:
        return None
    return isinstance((data.get("mcpServers") or {}).get(SERVER_NAME), dict)


_SERVER_UP = "Server started and connected successfully"


def claude_log_connected(since: datetime, log_dirs: Sequence[Path] | None = None, tail_bytes: int = 65536) -> bool:
    """Read-only: Claude Desktop's own log for our server shows a successful start after ``since`` (tail only).

    ``since`` must be timezone-aware.  Each line starts with an ISO UTC time; when it cannot be parsed the file's
    modification time stands in.
    """
    dirs = list(log_dirs) if log_dirs is not None else [_local_appdata() / "Claude" / "logs", _appdata() / "Claude" / "logs"]
    for folder in dirs:
        path = folder / f"mcp-server-{SERVER_NAME}.log"
        try:
            with open(path, "rb") as handle:
                handle.seek(0, os.SEEK_END)
                handle.seek(max(0, handle.tell() - tail_bytes))
                lines = handle.read().decode("utf-8", "replace").splitlines()
            modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        except OSError:
            continue
        for line in reversed(lines):
            if _SERVER_UP not in line:
                continue
            try:
                stamp = datetime.fromisoformat(line.split(" ", 1)[0].replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
            except ValueError:
                stamp = modified
            if stamp >= since:
                return True
            break
    return False


_restart_pending = False


def claude_restart_pending() -> bool:
    """True when this run found Claude Desktop's entry pointing elsewhere while Claude was running (not rewritten)."""
    return _restart_pending


def is_portable_build(exe: str | os.PathLike | None = None, *, frozen: bool | None = None,
                      local_appdata: str | os.PathLike | None = None) -> bool:
    """A frozen build that does not live under the installer's %LOCALAPPDATA%\\Programs\\ScheduleHelperPython."""
    if not (getattr(sys, "frozen", False) if frozen is None else frozen):
        return False
    installed = Path(local_appdata) if local_appdata is not None else _local_appdata()
    installed = _norm(installed / "Programs" / "ScheduleHelperPython")
    here = _norm(exe or sys.executable)
    return not (here == installed or here.startswith(installed + os.sep))


def repair_on_start(db_path: str | None = None, *, frozen: bool | None = None, claude_running: Callable[[], bool] | None = None,
                    **kwargs: Any) -> list[RegResult]:
    """App-start repair of our ``schedule-helper`` entries so they point at the exe that is running now.

    Does nothing outside a frozen build.  Codex TOML and Claude Code are always rewritten; Claude Desktop's JSON only while
    Claude is not running (it rewrites its own config on exit) -- otherwise ``claude_restart_pending()`` turns True and the
    AI 연결 page offers the restart.  Never raises.
    """
    global _restart_pending
    try:
        if not (getattr(sys, "frozen", False) if frozen is None else frozen):
            return []
        want = kwargs.get("command_args") or server_entry(db_path)
        kwargs["command_args"] = want
        desktop_path = kwargs.get("claude_config") or claude_desktop_config_path()
        data, _ = _read_json_config(desktop_path)
        entry = (data or {}).get("mcpServers", {}).get(SERVER_NAME) if data else None
        stale = isinstance(entry, dict) and not _same_server(str(entry.get("command", "")), list(entry.get("args") or []), *want)
        running = bool(stale and (claude_running or claude_desktop_running)())
        _restart_pending = bool(stale and running)
        if _restart_pending:
            _log("repair_paths", None, "claude desktop running: entry kept, restart needed")
        results = repair_paths(db_path, include_claude_desktop=not running, **kwargs)
        for result in results:
            _log("repair_paths", result.ok, f"{result.method}: {result.message_ko}")
        return results
    except Exception as error:  # a background repair must never take the app down
        _log("repair_paths", False, f"{type(error).__name__}: {error}")
        return []


# ---------------------------------------------------------------------------------------------------------------
# install helpers (no UI)
# ---------------------------------------------------------------------------------------------------------------
_WINGET_FLAGS = ["--silent", "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"]
_WINGET_ALREADY = {0x8A150061, 0x8A15002B}  # already installed / no applicable update


def install_command(target: str, step: int = 1) -> list[str] | None:
    """The winget command line for design section 4.3 (step 1: winget id; step 2, Codex only: msstore id)."""
    if target == "claude_desktop" and step == 1:
        return ["winget", "install", "--id", "Anthropic.Claude", "-e", *_WINGET_FLAGS]
    if target == "codex" and step == 1:
        return ["winget", "install", "--id", "OpenAI.ChatGPT", "-e", *_WINGET_FLAGS]
    if target == "codex" and step == 2:
        return ["winget", "install", "--id", CODEX_STORE_ID, "-s", "msstore", *_WINGET_FLAGS]
    return None


def store_uri(target: str) -> str | None:
    product = {"claude_desktop": CLAUDE_STORE_ID, "codex": CODEX_STORE_ID}.get(target)
    return f"ms-windows-store://pdp/?ProductId={product}" if product else None


def download_url(target: str = "claude_desktop", machine: str | None = None) -> str | None:
    if target != "claude_desktop":
        return None
    import platform
    arch = "arm64" if (machine or platform.machine()).lower() in ("arm64", "aarch64") else "x64"
    return CLAUDE_DOWNLOAD.format(arch=arch)


def verify_signer(path: str | os.PathLike, expected: str = "Anthropic", timeout: float = 60) -> bool:
    """Authenticode must be Valid and the signer subject must contain ``expected``."""
    result = _powershell("$s = Get-AuthenticodeSignature -LiteralPath $env:SH_FILE; "
                         "[pscustomobject]@{Status=[string]$s.Status; Subject=[string]$s.SignerCertificate.Subject} | ConvertTo-Json -Compress",
                         timeout, {"SH_FILE": str(path)})
    if not result.ok:
        return False
    rows = _json_list(result.stdout)
    return bool(rows) and rows[0].get("Status") == "Valid" and expected.lower() in str(rows[0].get("Subject", "")).lower()


def _download(url: str, dest: Path, timeout: float) -> None:
    import urllib.request
    request = urllib.request.Request(url, headers={"User-Agent": "ScheduleHelper"})
    with urllib.request.urlopen(request, timeout=timeout) as response, open(dest, "wb") as handle:  # noqa: S310 - fixed https URL
        shutil.copyfileobj(response, handle)


def run_install(target: str, step: int = 1, timeout: float = 600, *, downloader: Callable[[str, Path, float], None] | None = None,
                work_dir: str | os.PathLike | None = None, cancel: Any = None) -> InstallResult:
    """Run one install step.  winget steps return exit code + output tail; Claude step 2 downloads, verifies the signer, runs."""
    if target == "claude_desktop" and step == 2:
        return _install_claude_download(timeout, downloader or _download, work_dir, cancel)
    command = install_command(target, step)
    if command is None:
        return InstallResult(False, None, "", message_ko="이 단계는 자동 설치를 지원하지 않습니다")
    result = _run(command, timeout, cancel=cancel)
    tail = ((result.stdout + "\n" + result.stderr).strip())[-1200:]
    if result.cancelled:
        outcome = InstallResult(False, None, tail, False, "설치를 취소했습니다", cancelled=True)
    elif result.timed_out:
        outcome = InstallResult(False, None, tail, True, "설치가 시간 안에 끝나지 않았습니다")
    elif result.returncode is None:
        outcome = InstallResult(False, None, result.error, False, "winget을 실행하지 못했습니다")
    else:
        code = result.returncode & 0xFFFFFFFF
        ok = result.returncode == 0 or code in _WINGET_ALREADY
        outcome = InstallResult(ok, result.returncode, tail, False, "설치했습니다" if ok else f"설치가 실패했습니다(종료 코드 {result.returncode})")
    _log(f"install:{target}:{step}", outcome.ok, f"exit={outcome.exit_code} timed_out={outcome.timed_out}")
    return outcome


def _install_claude_download(timeout: float, downloader: Callable[[str, Path, float], None], work_dir: str | os.PathLike | None,
                             cancel: Any = None) -> InstallResult:
    url = download_url("claude_desktop")
    folder = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="schedulehelper-claude-"))
    folder.mkdir(parents=True, exist_ok=True)
    installer = folder / "ClaudeSetup.exe"
    try:
        downloader(url, installer, min(timeout, 300))
    except Exception as error:  # noqa: BLE001 - network, proxy, TLS, disk: all mean "next fallback"
        _log("install:claude_desktop:2", False, f"download failed: {type(error).__name__}")
        return InstallResult(False, None, str(error)[:300], False, "설치 파일을 내려받지 못했습니다")
    if not verify_signer(installer, "Anthropic"):
        _log("install:claude_desktop:2", False, "signature mismatch")
        try:
            installer.unlink()
        except OSError:
            pass
        return InstallResult(False, None, "", False, "설치 파일의 서명을 확인하지 못해 실행하지 않았습니다")
    if cancel is not None and cancel.is_set():
        return InstallResult(False, None, "", False, "설치를 취소했습니다", cancelled=True)
    result = _run([str(installer)], timeout, cancel=cancel)
    if result.cancelled:
        return InstallResult(False, None, "", False, "설치를 취소했습니다", cancelled=True)
    ok = result.ok
    _log("install:claude_desktop:2", ok, f"exit={result.returncode} timed_out={result.timed_out}")
    return InstallResult(ok, result.returncode, ((result.stdout + result.stderr).strip())[-1200:], result.timed_out,
                         "설치했습니다" if ok else "설치 프로그램이 실패했습니다")


# ---------------------------------------------------------------------------------------------------------------
# support report
# ---------------------------------------------------------------------------------------------------------------
def _scrub(text: str) -> str:
    home = str(_home())
    for raw in {home, home.replace("\\", "/")}:
        if raw:
            text = text.replace(raw, "%USERPROFILE%")
    return text


def codex_report_lines(config: Path | None = None) -> list[str]:
    """The Codex section of the support report: path, CODEX_HOME, mtime, why the entry is or is not there (no other servers' values)."""
    state = codex_config_state(config)
    lines = ["--- Codex 설정 파일 (방금 다시 읽음) ---",
             f"경로: {state.path}",
             f"CODEX_HOME: {state.codex_home or '(설정 안 됨)'}",
             "파일: " + (f"있음 {state.size}바이트 · 수정 {state.modified}" if state.exists else "없음"),
             f"판정: {state.explain()} ({state.reason})"]
    if state.error:
        lines.append(f"오류: {state.error}")
    if state.reason not in ("file_missing", "read_error", "toml_error"):
        lines.append("다른 MCP 서버 이름: " + (", ".join(state.other_servers) if state.other_servers else "(없음)"))
    if state.entry is not None:
        entry = dict(state.entry)
        extra = entry.pop("other_keys", [])
        lines.append(codex_toml_block(str(entry.get("command", "")), [str(a) for a in entry.get("args", [])],
                                      str(entry.get(APPROVAL_KEY, ""))).rstrip())
        if extra:
            lines.append("(항목에 다른 키도 있음: " + ", ".join(extra) + ")")
    return lines


def setup_report(detection: Detection | None = None, log_lines: int = 50, *, settings: dict[str, str | None] | None = None,
                 codex_config: Path | None = None) -> str:
    """Text for the "문제 보고 복사" button: detection summary, a fresh Codex config reading, the last log lines.

    ``settings`` carries ``agent.last_client`` / ``agent.last_tool_call`` from the workspace.  A passed ``detection`` may be older
    than the registration it is reported next to, so the Codex section is always read again.  No other servers' values, no secrets.
    """
    lines = [f"ScheduleHelper AI 연결 진단 · 앱 {__version__} · {datetime.now().isoformat(timespec='seconds')}"]
    try:
        lines.append((detection or detect()).summary())
        if detection is not None:
            lines.append("(위 감지 결과는 마법사를 연 시점일 수 있습니다. Codex 설정은 아래에서 다시 읽은 값이 기준입니다.)")
    except Exception as error:  # noqa: BLE001 - the report must always be producible
        lines.append(f"감지 실패: {type(error).__name__}")
    try:
        fresh = codex_config_state(codex_config)
        if detection is not None and fresh.readable and detection.codex.registered != fresh.registered:
            lines.append(f"※ 감지 값과 다름: 위 codex registered={detection.codex.registered}, 방금 읽은 값 registered={fresh.registered}")
        lines.extend(codex_report_lines(codex_config))
    except Exception as error:  # noqa: BLE001
        lines.append(f"Codex 설정 읽기 실패: {type(error).__name__}")
    if settings is not None:
        for key in ("agent.last_client", "agent.last_tool_call"):
            lines.append(f"{key}: {settings.get(key) or '(없음)'}")
    lines.append("--- agent_setup.log (마지막 %d줄) ---" % log_lines)
    try:
        lines.extend(log_path().read_text(encoding="utf-8", errors="replace").splitlines()[-log_lines:])
    except OSError:
        lines.append("(기록 없음)")
    return _scrub("\n".join(lines))


def main_unregister() -> int:
    """Entry for ``ScheduleHelper.exe --mcp-unregister``: silent, never fails the uninstaller."""
    try:
        results = unregister_all()
        _log("mcp-unregister", all(r.ok for r in results), "; ".join(f"{r.method}={'ok' if r.ok else 'fail'}" for r in results))
    except Exception as error:  # noqa: BLE001
        _log("mcp-unregister", False, f"{type(error).__name__}: {error}")
    return 0
