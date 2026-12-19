"""Settings page "AI 연결" and the AI connection setup wizard (design docs/design/AGENT-MCP.md section 4, step M3).

Standalone widgets: nothing here is wired into the main window yet.  The backend (``agent_registration``) is reached
only through :class:`Backend`, so tests and snapshots inject fakes (:class:`PreviewBackend`).  Slow work (detection,
install, registration, self-check) always runs through a runner (:class:`ThreadRunner`) and never blocks the UI.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from PySide6.QtCore import QObject, QPoint, QSize, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QButtonGroup, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from . import agent_registration as reg
from . import theme
from . import window_fit
from .korean_text import josa
from .window_fit import fit_to_available
from .qt_common import set_shown

# --- UI helper shim -----------------------------------------------------------------------------------------------
# ``button`` and ``heading`` live in qt_input.py today and are being moved.  Update ONLY this block when they move.
try:  # pragma: no cover - depends on where the helpers currently live
    from .qt_input import button, heading
except ImportError:  # pragma: no cover
    def button(label, action, primary=False):
        widget = QPushButton(label)
        widget.setProperty("primary", primary)
        widget.clicked.connect(action)
        return widget

    def heading(text):
        label = QLabel(text)
        label.setObjectName("heading")
        return label
# ------------------------------------------------------------------------------------------------------------------

APPROVAL_SETTING = "agent.codex_approval"
APPROVAL_TITLE = "ChatGPT(Codex)가 업무를 바꿀 때 묻기"
APPROVAL_NOTE = "연결을 등록할 때 적용됩니다. 이미 연결돼 있으면 바로 다시 등록합니다."
APPROVE_TEXT = "묻지 않고 실행 (되돌리기 가능)"
PROMPT_TEXT = "매번 확인"
LAST_CLIENT_SETTING = "agent.last_client"  # initialize only: the AI app loaded the server (it does so for every server when it starts)
LAST_TOOL_CALL_SETTING = "agent.last_tool_call"  # a successful tools/call: the only proof that the AI really used it
SELF_CHECK_CLIENT = "schedule-helper-selfcheck"
EXPECTED_TOOLS = len(reg.MCP_TOOLS)
VERIFY_SENTENCE = "업무 비서 연결 확인해줘. 오늘 할 일 보여줘"
CLAUDE, CODEX, CLAUDE_CODE = "claude_desktop", "codex", "claude_code"
TITLES = {CLAUDE: "Claude", CODEX: "ChatGPT (Codex)", CLAUDE_CODE: "Claude Code"}
SHORT_TITLES = {CLAUDE: "Claude", CODEX: "ChatGPT(Codex)", CLAUDE_CODE: "Claude Code"}
POLICY_MESSAGE = "회사 관리 PC라 Claude 연결이 막혀 있습니다. ChatGPT를 쓰거나 IT 담당자에게 문의하세요."
CLASSIC_DETAIL = ("설치된 ChatGPT는 이전 앱(ChatGPT Classic)이라 업무 비서와 연결할 수 없습니다. "
                  "Codex가 들어 있는 새 ChatGPT 앱을 설치하세요(이전 앱은 지우지 않아도 됩니다).")
DOWNLOAD_PAGE = {CLAUDE: "https://claude.com/download", CODEX: "https://chatgpt.com/download"}
# (text shown, text copied)
EXAMPLES = (
    ("업무 비서에 오늘 할 일 보여줘", "업무 비서에 오늘 할 일 보여줘"),
    ("이 공문 업무 비서에 등록해줘", "이 공문 업무 비서에 등록해줘"),
    ("업무 비서 입력함 정리해줘", "업무 비서 입력함 정리해줘"),
)
# a muted note under a sentence (keyed by the copied text); it is not part of what is said, so it is not copied
EXAMPLE_NOTES = {"이 공문 업무 비서에 등록해줘": "공문 글이나 캡처를 같이 붙여 넣으세요."}
EXAMPLES_HEADING = "AI 앱 대화창에서 이렇게 말해 보세요"
EXAMPLES_GROUP_NAME = "예시 문장 3개"
CHECKLIST = ("AI 앱을 트레이 아이콘까지 완전히 종료했다가 다시 열었나요?",
             "AI 앱에 로그인했나요?",
             "ChatGPT라면 Codex 화면에서 전송했나요? (일반 ChatGPT 대화창에서는 업무 비서를 쓸 수 없습니다)",
             "도구 사용 허용 창이 떴다면 허용했나요?")
CODEX_TEST_NOTE = ("ChatGPT 앱의 Codex 화면에 시험 문장이 들어가 있습니다. 전송을 누르세요. "
                   "(일반 ChatGPT 대화창에서는 업무 비서를 쓸 수 없습니다.)")
CODEX_MODE_NOTE = "(일반 ChatGPT 대화창에서는 업무 비서를 쓸 수 없습니다.)"
CODEX_MANUAL_NOTE = reg.CODEX_MANUAL_NOTE
CODEX_SETTINGS_PATH_NOTE = "ChatGPT 앱 > 설정 > MCP 서버 > 서버 추가 화면에 입력합니다. 열린 화면에 MCP 서버 항목이 없으면 설정 목록에서 직접 찾아 주세요."
CODEX_LOST_NOTE = "ChatGPT 앱이 설정 파일을 다시 써서 연결 항목이 사라졌습니다"

STYLE = """
QLabel#acTitle {font-size:12pt;font-weight:700;color:@ink_strong@;}
QLabel#acMuted {color:@ink_muted@;font-size:9pt;}
QLabel#acNote {color:@nav_active@;font-size:9pt;}
QLabel#acHint {background:@info_bg@;border:1px solid @selection_line@;border-radius:6px;padding:8px 10px;color:@info_ink@;}
QLabel#acWarn {background:@warning_bg@;border:1px solid @warning_border@;border-radius:6px;padding:8px 10px;color:@warning_ink@;}
QFrame#agentCard {background:@surface_alt@;border:1px solid @line@;border-radius:8px;}
QFrame#agentCard[recommended="true"] {border:2px solid @surface~focus~60@;background:@surface_alt@;}
QFrame#agentCard[blocked="true"] {background:@disabled_bg@;}
QFrame#acPanel {background:@surface@;border:1px solid @line@;border-radius:8px;}
QFrame#acRow {background:@surface@;border:1px solid @line_soft@;border-radius:6px;}
QFrame#acRow[state="current"] {border:1px solid @surface~focus~60@;background:@surface_alt@;}
QFrame#acRow[state="failed"] {background:@surface~danger_bg~40@;}
QFrame#exRow {background:@bg@;border:1px solid @line_soft@;border-radius:6px;}
QFrame#exBubble {background:@surface_alt@;border:1px solid @line_soft@;border-left:3px solid @nav_active@;border-radius:10px;}
QFrame#exBubble QLabel {border:0;background:transparent;}
QLabel#exQuote {color:@ink_strong@;font-size:11pt;}
QLabel#acChip {border-radius:10px;padding:1px 9px;font-size:9pt;font-weight:700;background:@chip_bg@;color:@chip_ink@;}
QLabel#acChip[kind="ok"] {background:@success_bg@;color:@success_ink@;}
QLabel#acChip[kind="warn"] {background:@warning_bg@;color:@warning_ink@;}
QLabel#acChip[kind="bad"] {background:@danger_bg@;color:@danger_ink@;}
QLabel#acNum {border-radius:11px;background:@chip_bg@;color:@chip_ink@;font-weight:700;font-size:9pt;}
QFrame#acRow[state="failed"] QLabel#acNum {background:@danger_bg@;color:@danger_ink@;}
QFrame#acRow[state="current"] QLabel#acNum {background:@primary@;color:@primary_ink@;}
QFrame#acRow[state="done"] QLabel#acNum {background:@success_bg@;color:@success_ink@;}
QLabel#wizStep {color:@ink_muted@;font-size:9pt;border-bottom:3px solid @line@;padding:2px 0 5px;}
QLabel#wizStep[state="done"] {color:@success_ink@;border-bottom:3px solid @success_line@;}
QLabel#wizStep[state="cur"] {color:@nav_active@;font-weight:700;border-bottom:3px solid @nav_active@;}
QPushButton#acLink {border:0;background:transparent;color:@link@;padding:3px 4px;}
QPushButton#acLink:hover {text-decoration:underline;}
QPushButton#acLink:pressed {color:@nav_active@;}
QPlainTextEdit#acCode {background:@surface_alt@;border:1px solid @line@;border-radius:6px;font-family:Consolas,'Malgun Gothic',monospace;font-size:9pt;}
"""


# ==================================================================================================================
# pure helpers
# ==================================================================================================================
@dataclass
class LastClient:
    name: str
    at: datetime | None
    version: str = ""
    tool: str = ""  # the tool that was called (``agent.last_tool_call`` only)

    @property
    def family(self) -> str | None:
        return client_family(self.name)


def client_family(name: str | None) -> str | None:
    """claude-ai / claude-code -> claude_desktop (the "Claude" card); codex-mcp-client -> codex."""
    text = (name or "").lower()
    if text.startswith("schedule-helper"):
        return None
    if "claude" in text:
        return CLAUDE
    if "codex" in text or "chatgpt" in text or "openai" in text:
        return CODEX
    return None


def parse_last_client(raw: str | None) -> LastClient | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or not data.get("name"):
        return None
    at = None
    try:
        at = datetime.fromisoformat(str(data.get("at", "")))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
    except ValueError:
        at = None
    return LastClient(str(data["name"]), at, str(data.get("version", "")), str(data.get("tool", "")))


def read_last_client(store: Any) -> LastClient | None:
    try:
        return parse_last_client(store.get_setting(LAST_CLIENT_SETTING))
    except Exception:  # noqa: BLE001 - a settings read must never break the UI
        return None


def read_last_tool_call(store: Any) -> LastClient | None:
    try:
        return parse_last_client(store.get_setting(LAST_TOOL_CALL_SETTING))
    except Exception:  # noqa: BLE001
        return None


def aware_utc(value: datetime) -> datetime:
    """Compare times as aware UTC datetimes, never as strings; a naive value is taken as UTC."""
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value).astimezone(timezone.utc)


def codex_new_thread_url(prompt: str | None = None) -> str:
    """``codex://new?prompt=...``: the ChatGPT app opens a new Codex thread with the text typed in (the user still presses send)."""
    return reg.CODEX_NEW_THREAD_URL + (f"?prompt={quote(prompt, safe='')}" if prompt else "")


def loaded_note(target: str) -> str:
    name = "Claude" if target != CODEX else "ChatGPT 앱"
    josa = "가" if target != CODEX else "이"
    return (LOADED_NOTE if target != CODEX else f"{name}{josa} 업무 비서를 불러왔습니다 — 이제 Codex 화면에서 시험 문장을 전송하세요")


def format_last_used(at: datetime | None, now: datetime | None = None) -> str:
    if at is None:
        return ""
    local = at.astimezone()
    today = (now or datetime.now().astimezone()).astimezone()
    if local.date() == today.date():
        return f"오늘 {local:%H:%M}"
    if local.date() == (today - timedelta(days=1)).date():
        return f"어제 {local:%H:%M}"
    return f"{local.month}월 {local.day}일 {local:%H:%M}"


MISSING_DETAIL = "AI 앱에 등록된 업무 비서 파일을 찾을 수 없습니다(폴더를 옮기거나 지웠을 수 있음). [다시 등록]을 누르거나 등록을 지우세요"
PORTABLE_NOTE = ("포터블 버전입니다. 폴더를 옮기면 업무 비서를 한 번 실행해야 AI 연결이 새 위치로 바뀝니다. "
                 "폴더를 지우기 전에는 여기서 연결 해제를 눌러 주세요.")
LOADED_NOTE = "Claude가 업무 비서를 불러왔습니다 — 이제 대화창에서 말해 보세요"
RESTART_NOTE = "Claude를 다시 시작하면 새 위치로 연결됩니다. 지금 바꾸려면 [다시 등록]을 누르세요."


@dataclass
class CardState:
    target: str
    title: str
    chip: str
    kind: str  # ok / warn / bad / no
    detail: str
    primary: tuple[str, str] | None  # (action id, label)
    registered: bool = False
    stale: bool = False
    blocked: bool = False
    installed: bool = False
    verified: bool = False  # a tool call of this AI is on record: the only proof that the connection works


def card_state(target: str, status: reg.TargetStatus, last: LastClient | None = None, now: datetime | None = None,
               loaded: LastClient | None = None) -> CardState:
    """Status chip, detail line and the one next action of a card (design 4.2 step 1).

    ``last`` is the last tool call (``agent.last_tool_call``); ``loaded`` the last initialize (``agent.last_client``), shown
    only while there is no tool call of this AI: it means "loaded the server, not used yet".
    """
    title = TITLES[target]
    base = dict(target=target, title=title, registered=status.registered, stale=status.stale, blocked=status.blocked,
                installed=status.installed)
    short = SHORT_TITLES[target]
    if status.blocked:
        return CardState(chip="회사 정책으로 사용할 수 없음", kind="bad", detail=POLICY_MESSAGE, primary=None, **base)
    if not status.installed:
        detail = "Claude 앱이 필요합니다." if target == CLAUDE else "ChatGPT 앱의 Codex 화면에서 사용합니다."
        if target == CODEX and status.classic:
            detail = CLASSIC_DETAIL
        return CardState(chip="설치 안 됨", kind="no", detail=detail, primary=("install", "설치하고 연결"), **base)
    bits = ["설치됨"]
    if target == CODEX and status.logged_in is False:
        return CardState(chip="로그인 필요", kind="warn", detail="설치됨 · ChatGPT 앱에서 로그인해야 합니다.",
                         primary=("login", "로그인하기"), **base)
    if status.logged_in:
        bits.append("로그인됨")
    if not status.registered:
        return CardState(chip="연결 안 됨", kind="no", detail=" · ".join(bits + ["업무 비서와 연결되지 않았습니다"]),
                         primary=("connect", "연결하기"), **base)
    if status.missing:
        return CardState(chip="연결 끊김", kind="warn", detail=" · ".join(bits + [MISSING_DETAIL]),
                         primary=("reregister", "다시 등록"), **base)
    if status.stale:
        return CardState(chip="다시 등록 필요", kind="warn",
                         detail=" · ".join(bits + ["업무 비서 앱의 위치가 바뀌었습니다. [다시 등록]을 누르세요"]),
                         primary=("reregister", "다시 등록"), **base)
    mine = last if last is not None and last.family == target else None
    seen = loaded if loaded is not None and loaded.family == target else None
    if mine is not None:
        if mine.at:
            bits.append(f"마지막 사용 {format_last_used(mine.at, now)}")
        return CardState(chip="연결됨", kind="ok", detail=" · ".join(bits), primary=("open", f"{short.split('(')[0]} 열기"),
                         verified=True, **base)
    # registered, but no tool call yet: written is not connected (the wizard's verify step is the next action)
    if seen is not None and seen.at:
        bits.append(f"{format_last_used(seen.at, now)}에 업무 비서를 불러왔지만 아직 사용 기록 없음")
    else:
        bits.append("등록됨 · 아직 사용 기록 없음")
    return CardState(chip="확인 필요", kind="warn", detail=" · ".join(bits), primary=("verify", "연결 확인하기"), **base)


def recommended_target(det: reg.Detection) -> str | None:
    """The installed (usable) AI first, else Claude; a blocked one is never recommended."""
    usable = [t for t in (CLAUDE, CODEX) if not getattr(det, t).blocked]
    if not usable:
        return None
    for target in usable:
        if getattr(det, target).installed:
            return target
    return usable[0]


def summarize(states: list[CardState]) -> str:
    connected = [SHORT_TITLES[s.target] for s in states if s.chip == "연결됨"]
    if connected:
        return f"{'·'.join(connected)} 연결됨"
    if any(s.chip == "확인 필요" for s in states):
        return "연결 확인 필요"
    if any(s.chip in ("다시 등록 필요", "연결 끊김") for s in states):
        return "다시 등록 필요"
    if states and all(s.blocked for s in states):
        return "사용할 수 없음"
    return "연결 안 됨"


@dataclass
class SelfCheck:
    ok: bool
    reason: str = ""  # machine code: exe_missing / db_missing / timeout / exited / protocol / tools
    message_ko: str = ""
    tools: int = 0
    detail: str = ""


SELF_CHECK_ADVICE = {
    "exe_missing": "업무 비서 실행 파일을 찾지 못했습니다. 앱을 옮겼거나 지웠다면 연결을 다시 등록하세요.",
    "db_missing": "업무 DB 파일이 없습니다. 업무 비서를 한 번 실행해 주세요.",
    "timeout": "응답이 없습니다. 보안 프로그램에서 ScheduleHelper를 허용했는지 확인하세요.",
    "exited": "업무 비서가 바로 종료됐습니다. 보안 프로그램에서 ScheduleHelper를 허용했는지 확인하세요.",
    "protocol": "업무 비서의 응답이 올바르지 않습니다. 앱을 최신 버전으로 업데이트하세요.",
    "tools": "업무 비서가 기능 목록을 보내지 않았습니다. 앱을 최신 버전으로 업데이트하세요.",
}


def parse_tools_reply(reply: dict | None) -> SelfCheck:
    """Judge a ``tools/list`` reply: a non-empty tool list is enough.

    No exact count: the server and this check ship in the same exe, so a count mismatch only ever meant our two lists
    disagreed (RC73: 19 vs 15 failed every PC while the connection worked). The tests keep the lists equal; the real proof
    of a connection is the AI's own tool call in step 2."""
    if not isinstance(reply, dict):
        return SelfCheck(False, "protocol", SELF_CHECK_ADVICE["protocol"])
    if "error" in reply:
        text = str((reply.get("error") or {}).get("message", ""))[:120]
        return SelfCheck(False, "protocol", f"{SELF_CHECK_ADVICE['protocol']} ({text})", detail=text)
    tools = ((reply.get("result") or {}).get("tools")) if isinstance(reply.get("result"), dict) else None
    if not isinstance(tools, list):
        return SelfCheck(False, "protocol", SELF_CHECK_ADVICE["protocol"])
    if not tools:
        return SelfCheck(False, "tools", SELF_CHECK_ADVICE["tools"], 0)
    return SelfCheck(True, "", f"정상 (도구 {len(tools)}개)", len(tools))


def _expected_db(db_path: str | os.PathLike | None) -> Path | None:
    if db_path:
        return Path(db_path)
    try:
        from .working_database import default_database_path, selected_database_path
        return selected_database_path(default_database_path())
    except Exception:  # noqa: BLE001 - cannot tell: skip the check
        return None


def run_self_check(command: str, args: list[str], *, timeout: float = 10.0, db_path: str | os.PathLike | None = None,
                   popen: Callable[..., Any] | None = None) -> SelfCheck:
    """Spawn the server exactly as the AI app would and do initialize + tools/list (design 4.7 step 1)."""
    import queue
    import subprocess

    database = _expected_db(db_path)
    if database is not None and not database.exists():
        return SelfCheck(False, "db_missing", SELF_CHECK_ADVICE["db_missing"], detail=str(database))
    if os.path.isabs(command) and not Path(command).exists():
        return SelfCheck(False, "exe_missing", SELF_CHECK_ADVICE["exe_missing"], detail=command)
    try:
        proc = (popen or subprocess.Popen)([command, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, creationflags=reg._NO_WINDOW)
    except FileNotFoundError:
        return SelfCheck(False, "exe_missing", SELF_CHECK_ADVICE["exe_missing"], detail=command)
    except OSError as error:
        return SelfCheck(False, "exited", f"{SELF_CHECK_ADVICE['exited']} ({type(error).__name__})", detail=str(error))
    lines: "queue.Queue[bytes | None]" = queue.Queue()
    errors: list[bytes] = []

    def pump_out():
        try:
            for raw in iter(proc.stdout.readline, b""):
                lines.put(raw)
        except Exception:  # noqa: BLE001
            pass
        lines.put(None)

    def pump_err():
        try:
            for raw in iter(proc.stderr.readline, b""):
                if sum(map(len, errors)) < 2000:
                    errors.append(raw)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=pump_out, daemon=True).start()
    threading.Thread(target=pump_err, daemon=True).start()
    deadline = time.monotonic() + timeout

    def send(message: dict) -> None:
        proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        proc.stdin.flush()

    def read_reply(want_id: int) -> dict | None | str:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return "timeout"
            try:
                raw = lines.get(timeout=left)
            except queue.Empty:
                return "timeout"
            if raw is None:
                return "exited"
            try:
                message = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == want_id:
                return message

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                         "clientInfo": {"name": SELF_CHECK_CLIENT, "version": "1"}}})
        first = read_reply(1)
        if first in ("timeout", "exited"):
            return _self_check_failure(first, errors, timeout)
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        second = read_reply(2)
        if second in ("timeout", "exited"):
            return _self_check_failure(second, errors, timeout)
        return parse_tools_reply(second)  # type: ignore[arg-type]
    except (OSError, ValueError):
        return _self_check_failure("exited", errors, timeout)
    finally:
        try:
            proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            reg._kill_tree(proc)


def _self_check_failure(kind: str, errors: list[bytes], timeout: float) -> SelfCheck:
    tail = b"".join(errors).decode("utf-8", errors="replace").strip()[-300:]
    if kind == "timeout":
        return SelfCheck(False, "timeout", f"{int(timeout)}초 안에 응답이 없습니다. {SELF_CHECK_ADVICE['timeout']}", detail=tail)
    return SelfCheck(False, "exited", SELF_CHECK_ADVICE["exited"], detail=tail)


# ==================================================================================================================
# backend (injectable) and runners
# ==================================================================================================================
class Backend:
    """Everything the widgets do to the outside world.  Defaults delegate to ``agent_registration``."""

    def __init__(self, explicit_db: str | os.PathLike | None = None):
        self.explicit_db = str(explicit_db) if explicit_db else None

    def command_args(self) -> tuple[str, list[str]]:
        return reg.server_entry(self.explicit_db)

    def detect(self) -> reg.Detection:
        return reg.detect(command_args=self.command_args())

    def register(self, target: str, method: str = "auto", approval: str = "approve") -> reg.RegResult:
        if target == CLAUDE:
            return reg.register_claude_desktop_json(self.explicit_db)
        if target == CODEX:
            if method == "command":
                return reg.register_codex_command(approval, self.explicit_db)
            return reg.register_codex_toml(approval, self.explicit_db)
        return reg.register_claude_code(self.explicit_db)

    def unregister(self, target: str) -> reg.RegResult:
        if target == CLAUDE:
            return reg.unregister_claude_desktop_json()
        if target == CODEX:
            return reg.unregister_codex_toml()
        return reg.unregister_claude_code()

    def install(self, target: str, step: int, cancel: threading.Event | None = None) -> reg.InstallResult:
        return reg.run_install(target, step, cancel=cancel)

    def self_check(self) -> SelfCheck:
        command, args = self.command_args()
        return run_self_check(command, args, db_path=self.explicit_db)

    def quit_claude(self, force: bool = False) -> bool:
        """Graceful: a plain close for at most 3 s (Claude often just hides to the tray).  Force: kill it and wait up to 15 s."""
        if force:
            return reg.quit_claude_desktop(timeout=0.5, force=True, settle=15)
        return reg.quit_claude_desktop(timeout=3, force=False)

    def claude_entry_present(self) -> bool | None:
        return reg.claude_entry_present()

    def claude_log_connected(self, since: datetime) -> bool:
        return reg.claude_log_connected(since)

    def launch(self, target: str) -> bool:
        if target == CLAUDE:
            return reg.launch_claude_desktop()
        if target == CODEX:
            return reg.launch_codex_app()
        return False

    def quit_codex(self, force: bool = False) -> bool:
        """Graceful close for at most 3 s; force: kill the app and wait up to 15 s."""
        if force:
            return reg.quit_codex_app(timeout=0.5, force=True, settle=15)
        return reg.quit_codex_app(timeout=3, force=False)

    def codex_entry_present(self) -> bool | None:
        return reg.codex_entry_present()

    def restart_needed(self, target: str, running: bool | None = None) -> bool:
        """The AI app runs and has not read our entry yet (the entry is newer than the app's start)."""
        return reg.app_restart_needed(target, running)

    def build_mcpb(self) -> Path:
        return reg.build_mcpb(reg._local_appdata() / "ScheduleHelper" / "mcpb", self.explicit_db)

    def manual(self, target: str, approval: str = "approve") -> reg.ManualGuide:
        if target == CODEX:
            return reg.codex_manual(self.explicit_db, approval)
        if target == CLAUDE_CODE:
            command, args = self.command_args()
            text = " ".join(["claude", "mcp", "add", "-s", "user", reg.SERVER_NAME, "--", f'"{command}"', *args])
            return reg.ManualGuide(text, "", "터미널(PowerShell)에 아래 명령을 붙여 넣어 실행하세요.", {})
        return reg.claude_desktop_manual(self.explicit_db)

    def report(self, detection: reg.Detection | None, store: Any = None) -> str:
        """The report reads the Codex config again; the detection of the dialog may be older than the registration."""
        settings = None
        if store is not None:
            try:
                settings = {key: store.get_setting(key) for key in (LAST_CLIENT_SETTING, LAST_TOOL_CALL_SETTING)}
            except Exception:  # noqa: BLE001
                settings = {}
        return reg.setup_report(None if detection is None else detection, settings=settings)

    def store_uri(self, target: str) -> str | None:
        return reg.store_uri(target)

    def download_url(self, target: str) -> str | None:
        return reg.download_url(target)

    def open_url(self, url: str) -> bool:
        return QDesktopServices.openUrl(QUrl(url))

    def open_folder(self, path: str | os.PathLike) -> bool:
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def log(self, event: str, ok: bool | None, detail: str = "") -> None:
        reg._log(event, ok, detail)


class InlineRunner:
    """Runs jobs immediately on the calling thread (tests)."""

    def run(self, fn: Callable[[], Any], callback: Callable[[Any, BaseException | None], None]) -> None:
        try:
            result, error = fn(), None
        except Exception as exc:  # noqa: BLE001
            result, error = None, exc
        callback(result, error)


class ThreadRunner(QObject):
    """Runs jobs on a daemon thread and delivers the callback on the Qt thread that owns the runner."""
    _finished = Signal(int)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._jobs: dict[int, list] = {}
        self._next = 0
        self._lock = threading.Lock()
        self._finished.connect(self._deliver)

    def run(self, fn, callback) -> None:
        with self._lock:
            self._next += 1
            job = self._next
            self._jobs[job] = [callback, None, None]

        def work():
            try:
                outcome = (fn(), None)
            except Exception as exc:  # noqa: BLE001
                outcome = (None, exc)
            with self._lock:
                if job in self._jobs:
                    self._jobs[job][1:] = outcome
            try:
                self._finished.emit(job)
            except RuntimeError:  # the runner was destroyed with its window
                pass
        threading.Thread(target=work, daemon=True).start()

    @Slot(int)
    def _deliver(self, job: int) -> None:
        with self._lock:
            entry = self._jobs.pop(job, None)
        if entry is not None:
            entry[0](entry[1], entry[2])


class PreviewBackend(Backend):
    """Fake backend for snapshots and tests: nothing touches the machine; every call is recorded in ``calls``."""

    def __init__(self, detection: reg.Detection | None = None):
        super().__init__(None)
        self.detection = detection or make_detection()
        self.calls: list[tuple] = []
        self.install_results: list[reg.InstallResult] = []
        self.register_result = reg.RegResult(True, "claude_desktop_json", "연결을 추가했습니다", changed=True)
        self.register_results: list[reg.RegResult] = []
        self.unregister_result = reg.RegResult(True, "x", "연결을 지웠습니다", changed=True)
        self.self_check_result = SelfCheck(True, "", f"정상 (도구 {EXPECTED_TOOLS}개)", EXPECTED_TOOLS)
        self.quit_results: list[bool] = [True]
        self.entry_results: list[bool | None] = []  # what the post-relaunch config check finds (default: our entry is there)
        self.codex_entry_results: list[bool | None] = []  # the same for the ChatGPT app's config.toml
        self.log_connected = False  # Claude Desktop's own log shows our server started
        self.restart_needed_result: bool | None = None  # None: "needed" exactly when the app is running
        self.restart_checks: list[tuple] = []
        self.launch_ok = True
        self.after_install: reg.Detection | None = None  # detection returned once an install call has happened
        self.log_lines: list[tuple] = []
        self.opened: list[str] = []

    def command_args(self):
        return r"C:\Program Files\ScheduleHelper\ScheduleHelper.exe", ["--mcp"]

    def detect(self):
        self.calls.append(("detect",))
        if self.after_install is not None and any(c[0] == "install" for c in self.calls):
            return self.after_install
        return self.detection

    def register(self, target, method="auto", approval="approve"):
        self.calls.append(("register", target, method, approval))
        return self.register_results.pop(0) if self.register_results else self.register_result

    def unregister(self, target):
        self.calls.append(("unregister", target))
        return self.unregister_result

    def install(self, target, step, cancel=None):
        self.calls.append(("install", target, step))
        if self.install_results:
            return self.install_results.pop(0)
        return reg.InstallResult(True, 0, "", message_ko="설치했습니다")

    def self_check(self):
        self.calls.append(("self_check",))
        return self.self_check_result

    def quit_claude(self, force=False):
        self.calls.append(("quit", force))
        return self.quit_results.pop(0) if self.quit_results else True

    def claude_entry_present(self):
        self.calls.append(("entry_check",))
        return self.entry_results.pop(0) if self.entry_results else True

    def claude_log_connected(self, since):
        return self.log_connected

    def quit_codex(self, force=False):
        self.calls.append(("quit_codex", force))
        return self.quit_results.pop(0) if self.quit_results else True

    def codex_entry_present(self):
        self.calls.append(("codex_entry_check",))
        return self.codex_entry_results.pop(0) if self.codex_entry_results else True

    def restart_needed(self, target, running=None):
        self.restart_checks.append((target, running))
        return bool(running) if self.restart_needed_result is None else self.restart_needed_result

    def launch(self, target):
        self.calls.append(("launch", target))
        return self.launch_ok

    def build_mcpb(self):
        self.calls.append(("mcpb",))
        return Path(r"C:\Users\me\AppData\Local\ScheduleHelper\mcpb\schedule-helper.mcpb")

    def manual(self, target, approval="approve"):
        self.calls.append(("manual", target))
        if target == CODEX:
            command, args = self.command_args()
            return reg.ManualGuide(reg.codex_toml_block(command, args, approval), r"C:\Users\me\.codex",
                                   CODEX_MANUAL_NOTE,
                                   {"이름": reg.SERVER_NAME, "명령": command, "인수": " ".join(args)})
        return reg.ManualGuide('{\n  "mcpServers": {\n    "schedule-helper": {"command": "..."}\n  }\n}',
                               r"C:\Users\me\AppData\Roaming\Claude", "붙여 넣을 내용입니다.",
                               {"파일": r"C:\Users\me\AppData\Roaming\Claude\claude_desktop_config.json"})

    def report(self, detection, store=None):
        self.calls.append(("report",))
        return "REPORT " + (detection.summary() if detection else "no detection")

    def store_uri(self, target):
        return reg.store_uri(target)

    def download_url(self, target):
        return reg.download_url(target)

    def open_url(self, url):
        self.opened.append(url)
        return True

    def open_folder(self, path):
        self.opened.append(str(path))
        return True

    def log(self, event, ok, detail=""):
        self.log_lines.append((event, ok, detail))


def make_detection(claude: dict | None = None, codex: dict | None = None, claude_code: dict | None = None,
                   policy: reg.PolicyStatus | None = None, winget: bool = True) -> reg.Detection:
    return reg.Detection(reg.TargetStatus(CLAUDE, **(claude or {})), reg.TargetStatus(CODEX, **(codex or {})),
                         reg.TargetStatus(CLAUDE_CODE, **(claude_code or {})), policy or reg.PolicyStatus(), winget)


# ==================================================================================================================
# small widgets
# ==================================================================================================================
LOCAL_MCP_SETTING = "agent.local_mcp_enabled"
LOCAL_OFF_NOTE = "꺼져 있으면 이 PC의 AI 앱이 업무 비서 도구를 쓸 수 없습니다. 등록은 그대로 남습니다."


def local_mcp_enabled(store: Any) -> bool:
    """PC 직접 연결 사용 여부(설정 ``agent.local_mcp_enabled``, 없으면 켜짐). mcp_server의 도우미가 있으면 그것을 쓴다."""
    try:
        from .mcp_server import local_enabled
        return bool(local_enabled(store))
    except ImportError:
        pass
    try:
        return store.get_setting(LOCAL_MCP_SETTING) != "0"
    except Exception:  # noqa: BLE001
        return True


def set_local_mcp_enabled(store: Any, enabled: bool) -> None:
    try:
        from .mcp_server import set_local_enabled
    except ImportError:
        store.set_setting(LOCAL_MCP_SETTING, "1" if enabled else "0")
        return
    set_local_enabled(store, enabled)


def _label(text: str = "", name: str | None = None, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(wrap)
    label.setTextFormat(Qt.PlainText)
    if name:
        label.setObjectName(name)
    return label


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def _set_prop(widget: QWidget, name: str, value: Any) -> None:
    widget.setProperty(name, value)
    _repolish(widget)


def _make_chip() -> QLabel:
    chip = QLabel("")
    chip.setObjectName("acChip")
    chip.setProperty("kind", "no")
    chip.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return chip


def copy_to_clipboard(text: str) -> None:
    QApplication.clipboard().setText(text)


def copy_button(get_text: Callable[[], str] | str, label: str = "복사") -> QPushButton:
    """A button that copies text; it says 복사됨 for a moment."""
    widget = QPushButton(label)
    widget.setObjectName("copyButton")
    timer = QTimer(widget)
    timer.setSingleShot(True)
    timer.setInterval(1500)
    timer.timeout.connect(lambda: widget.setText(label))

    def run():
        copy_to_clipboard(get_text() if callable(get_text) else get_text)
        widget.setText("복사됨")
        timer.start()
    widget.clicked.connect(run)
    return widget


def example_block(copy_buttons: list, *, open_example: Callable[[str], None] | None = None,
                  open_buttons: list | None = None) -> QWidget:
    """The sentences to say to the AI app: indented speech-bubble cards, each quoted, with a copy button.

    What is shown in quotes is exactly what is copied; a hint such as "공문 글을 같이 붙여 넣으세요" sits outside the quote."""
    block = QWidget()
    block.setObjectName("exampleBlock")
    block.setAccessibleName(EXAMPLES_GROUP_NAME)
    layout = QVBoxLayout(block)
    layout.setContentsMargins(24, 0, 0, 0)
    layout.setSpacing(6)
    for shown, copied in EXAMPLES:
        bubble = QFrame()
        bubble.setObjectName("exBubble")
        row = QHBoxLayout(bubble)
        row.setContentsMargins(12, 7, 8, 7)
        text = QVBoxLayout()
        text.setSpacing(1)
        quote = _label("“" + shown + "”", "exQuote")
        text.addWidget(quote)
        if copied in EXAMPLE_NOTES:
            text.addWidget(_label(EXAMPLE_NOTES[copied], "acMuted"))
        row.addLayout(text, 1)
        if open_example is not None:
            opener = button("Codex에서 열기", lambda _=False, sentence=copied: open_example(sentence))
            opener.setObjectName("codexOpenExample")
            opener.setAccessibleName("Codex에서 열기: " + copied)
            if open_buttons is not None:
                open_buttons.append(opener)
            row.addWidget(opener)
        copy = copy_button(copied)
        copy.setAccessibleName("복사: " + copied)
        copy_buttons.append(copy)
        row.addWidget(copy)
        layout.addWidget(bubble)
    return block


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


class InstallJob:
    """One running app install, shared by every wizard of this process (ES-21).

    Closing a wizard with [나중에] does not stop the install, and a wizard opened again attaches to the same job instead of
    starting a second winget run; only [설치 취소] sets ``cancel``, which kills the install process tree."""

    def __init__(self, target: str, step: int, index: int):
        self.target, self.step, self.index = target, step, index
        self.cancel = threading.Event()
        self.finished = False
        self.result: Any = None
        self.error: BaseException | None = None


_INSTALL_JOBS: dict[str, InstallJob] = {}
_INSTALL_LOCK = threading.Lock()


def running_install(target: str) -> InstallJob | None:
    with _INSTALL_LOCK:
        job = _INSTALL_JOBS.get(target)
        return job if job is not None and not job.finished else None


def _finish_install(job: InstallJob, result: Any, error: BaseException | None) -> None:
    with _INSTALL_LOCK:
        job.result, job.error, job.finished = result, error, True
        if _INSTALL_JOBS.get(job.target) is job:
            del _INSTALL_JOBS[job.target]


_CARD_ROW_HEIGHT = [126]  # placeholder height for the card row while the first detection runs (updated from the real cards)


class _AgentCard(QFrame):
    """One AI app: status chip, detail line, the next action and the two secondary actions."""
    action = Signal(str, str)  # target, action id

    def __init__(self, target: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.target = target
        self.setObjectName("agentCard")
        self.setProperty("recommended", False)
        self.setProperty("blocked", False)
        self.state: CardState | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(8)
        top = QHBoxLayout()
        self.title = _label(TITLES[target], "acTitle", wrap=False)
        self.chip = _make_chip()
        self.badge = _label("추천", "acNote", wrap=False)
        top.addWidget(self.title)
        top.addWidget(self.chip)
        top.addWidget(self.badge)
        top.addStretch(1)
        outer.addLayout(top)
        self.detail = _label("", "acMuted")
        outer.addWidget(self.detail)
        self.note = _label("", "acNote")
        self.note.hide()
        outer.addWidget(self.note)
        self.extra = QFrame()  # card-specific settings (the ChatGPT(Codex) approval choice)
        self.extra.setObjectName("acRow")
        self.extra_layout = QVBoxLayout(self.extra)
        self.extra_layout.setContentsMargins(10, 8, 10, 8)
        self.extra_layout.setSpacing(6)
        self.extra.hide()
        outer.addWidget(self.extra)
        self.actions = QWidget()
        row = QHBoxLayout(self.actions)
        row.setContentsMargins(0, 0, 0, 0)
        self.primary = button("", lambda: self._emit_primary(), True)
        self.reregister = button("다시 등록", lambda: self.action.emit(target, "reregister"))
        self.guide = button("연결 안내", lambda: self.action.emit(target, "guide"))
        self.disconnect_button = button("연결 해제", lambda: self._ask_disconnect())
        self.disconnect_button.setToolTip("AI 앱에서 업무 비서 연결을 지웁니다. 업무 자료는 지워지지 않고, 다시 연결할 수 있습니다.")
        for widget, name in ((self.primary, "primaryAction"), (self.reregister, "reregisterButton"),
                             (self.guide, "guideCardButton"), (self.disconnect_button, "disconnectButton")):
            widget.setObjectName(name)
        row.addWidget(self.primary)
        row.addWidget(self.guide)
        row.addWidget(self.reregister)
        row.addStretch(1)
        row.addWidget(self.disconnect_button)
        outer.addWidget(self.actions)
        self.confirm = QWidget()
        crow = QHBoxLayout(self.confirm)
        crow.setContentsMargins(0, 0, 0, 0)
        self.confirm_text = _label("이 AI 앱과의 연결을 해제할까요? 다시 연결할 수 있습니다.", "acNote")
        crow.addWidget(self.confirm_text, 1)
        self.confirm_yes = button("해제", lambda: self._confirm(True), True)
        self.confirm_no = button("취소", lambda: self._confirm(False))
        self.confirm_yes.setObjectName("confirmDisconnect")
        self.confirm_no.setObjectName("cancelDisconnect")
        crow.addWidget(self.confirm_yes)
        crow.addWidget(self.confirm_no)
        self.confirm.hide()
        outer.addWidget(self.confirm)

    def apply(self, state: CardState, recommended: bool, busy: bool = False, local_on: bool = True) -> None:
        self.state = state
        self.chip.setText(state.chip)
        _set_prop(self.chip, "kind", state.kind)
        self.detail.setText(state.detail)
        self.badge.setVisible(recommended)
        _set_prop(self, "recommended", recommended)
        _set_prop(self, "blocked", state.blocked)
        has_primary = state.primary is not None
        self.primary.setVisible(has_primary)
        if state.primary:
            self.primary.setText(state.primary[1])
        registered = state.registered and not state.blocked
        self.reregister.setVisible(registered and not state.stale and not (state.primary and state.primary[0] == "reregister"))
        self.guide.setVisible(state.chip == "연결됨")  # the connected summary of the wizard (the other states open it by the primary button)
        broken = state.chip in ("다시 등록 필요", "연결 끊김")  # the entry exists but points nowhere: say what the button erases
        self.disconnect_button.setText("등록 지우기" if broken else "연결 해제")
        self.confirm_text.setText("AI 앱에 남아 있는 업무 비서 등록을 지울까요? 필요하면 다시 연결할 수 있습니다." if broken
                                  else "이 AI 앱과의 연결을 해제할까요? 다시 연결할 수 있습니다.")
        self.confirm_yes.setText("지우기" if broken else "해제")
        self.disconnect_button.setVisible(registered)
        self.actions.setVisible(has_primary or registered)
        for widget in (self.primary, self.reregister, self.guide, self.disconnect_button):
            widget.setEnabled(not busy)
        for widget in (self.primary, self.reregister, self.guide):  # 꺼져 있으면 등록 쪽만 막는다(해제는 계속 가능)
            widget.setEnabled(not busy and local_on)
        self.confirm.hide()
        self.actions.setVisible((has_primary or registered))

    def set_note(self, text: str) -> None:
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def _emit_primary(self) -> None:
        if self.state and self.state.primary:
            self.action.emit(self.target, self.state.primary[0])

    def _ask_disconnect(self) -> None:
        self.actions.hide()
        self.confirm.show()

    def _confirm(self, yes: bool) -> None:
        self.confirm.hide()
        self.actions.show()
        if yes:
            self.action.emit(self.target, "disconnect")


class _AltRow(QFrame):
    """One numbered fallback: number, title (+ small text), status chip, action button."""
    clicked = Signal(int)
    LABELS = {"failed": ("실패", "bad"), "done": ("완료", "ok"), "running": ("진행 중", "warn"), "opened": ("열었음", "no")}

    def __init__(self, index: int, title: str, sub: str = "", button_label: str = "진행", parent: QWidget | None = None):
        super().__init__(parent)
        self.index = index
        self.state = "pending"
        self.setObjectName("acRow")
        self.setProperty("state", "pending")
        self.button_label = button_label
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setSpacing(10)
        self.number = QLabel("①②③④⑤"[index] if index < 5 else str(index + 1))
        self.number.setObjectName("acNum")
        self.number.setAlignment(Qt.AlignCenter)
        self.number.setFixedSize(24, 24)
        layout.addWidget(self.number, 0, Qt.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(1)
        self.title = _label(title)
        self.sub = _label(sub, "acMuted")
        self.sub.setVisible(bool(sub))
        self.reason = _label("", "acMuted")
        self.reason.hide()
        self.more = QPushButton("자세히")  # technical details stay folded; they also go to the problem report
        self.more.setObjectName("acLink")
        self.more.setCheckable(True)
        self.more.hide()
        self.detail = _label("", "acMuted")
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail.hide()
        self.more.toggled.connect(self._toggle_detail)
        text.addWidget(self.title)
        text.addWidget(self.sub)
        text.addWidget(self.reason)
        text.addWidget(self.more, 0, Qt.AlignLeft)
        text.addWidget(self.detail)
        layout.addLayout(text, 1)
        self.status = _make_chip()
        self.status.hide()
        layout.addWidget(self.status, 0, Qt.AlignTop)
        self.button = button(button_label, lambda: self.clicked.emit(self.index))
        layout.addWidget(self.button, 0, Qt.AlignTop)

    def _toggle_detail(self, shown: bool) -> None:
        self.detail.setVisible(shown and bool(self.detail.text()))
        self.more.setText("자세히 접기" if shown else "자세히")

    def set_state(self, state: str, reason: str = "", *, primary: bool = False, enabled: bool = True,
                  label: str | None = None, detail: str | None = None) -> None:
        if detail is None:  # unchanged reason (a row refresh) keeps its details; a new or empty reason drops them
            detail = self.detail.text() if reason and reason == self.reason.text() else ""
        self.detail.setText(detail)
        self.more.setVisible(bool(detail))
        if not detail:
            self.more.setChecked(False)
        self.detail.setVisible(bool(detail) and self.more.isChecked())
        self.state = state
        shown = "current" if (primary and state == "pending") else state
        _set_prop(self, "state", shown)
        self.number.setText({"done": "✓", "running": "…"}.get(state, "①②③④⑤"[self.index] if self.index < 5 else str(self.index + 1)))
        chip = self.LABELS.get(state)
        self.status.setVisible(chip is not None)
        if chip:
            self.status.setText(chip[0])
            _set_prop(self.status, "kind", chip[1])
        self.reason.setText(reason)
        self.reason.setVisible(bool(reason))
        text = label or (("다시 시도" if state == "failed" else self.button_label))
        self.button.setText(text)
        self.button.setProperty("primary", primary)
        _repolish(self.button)
        self.button.setEnabled(enabled and state not in ("running", "done"))
        self.button.setVisible(state != "done")


def _scrolling(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setWidget(widget)
    return area


def _set_approval(store: Any, value: str) -> None:
    if value in reg.APPROVAL_MODES:
        store.set_setting(APPROVAL_SETTING, value)


def get_approval(store: Any) -> str:
    try:
        value = store.get_setting(APPROVAL_SETTING, "approve")
    except Exception:  # noqa: BLE001
        value = "approve"
    return value if value in reg.APPROVAL_MODES else "approve"


# ==================================================================================================================
# settings page
# ==================================================================================================================
class AgentConnectionPage(QWidget):
    """Settings > AI 연결 (mockup section 1).

    ``store`` is the DesktopStore (settings ``agent.codex_approval`` and ``agent.last_client``; only touched on the Qt
    thread).  ``explicit_db`` is the ``--db`` value the app was started with (``agent_registration.explicit_db_from_argv()``),
    or None for the default workspace; it ends up in the registered server command.
    """
    connection_changed = Signal()      # a registration was added, repaired or removed
    summary_changed = Signal(str)      # new text for the settings category button
    wizard_opened = Signal(str)        # target
    open_sync = Signal()               # '서버 연결 열기': 설정 › 서버·휴대폰 연결로 이동

    def __init__(self, store: Any, explicit_db: str | os.PathLike | None = None, *, backend: Backend | None = None,
                 runner: Any = None, wizard_factory: Callable[..., QDialog] | None = None, parent: QWidget | None = None,
                 auto_refresh: bool = True, portable: bool | None = None, sync_transport: Callable | None = None):
        super().__init__(parent)
        self.setObjectName("agentConnectionPage")
        self._portable = reg.is_portable_build() if portable is None else portable
        self.store = store
        self.backend = backend or Backend(explicit_db)
        self.runner = runner or ThreadRunner(self)
        self._wizard_factory = wizard_factory or self._default_wizard
        self._auto_refresh = auto_refresh
        self.detection: reg.Detection | None = None
        self.states: dict[str, CardState] = {}
        self._detecting = False
        self._again = False
        self._busy = False
        self._alive = True
        self._local_on = local_mcp_enabled(store)
        self.wizard: QDialog | None = None
        theme.styled(self, STYLE)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        content.setObjectName("page")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(2, 2, 6, 8)
        layout.setSpacing(12)
        root.addWidget(_scrolling(content))

        # --- server path (main) first, then the PC direct section
        from .qt_server_connection import ServerConnectionCard
        self.server_card = ServerConnectionCard(store, sync_transport)
        self.server_card.open_sync.connect(self.open_sync)
        layout.addWidget(self.server_card)
        heading = _label("PC 직접 연결", "acTitle", wrap=False)
        heading.setObjectName("localConn.heading")
        theme.styled(heading, "font-size:12pt;font-weight:700;color:@ink_strong@;")
        layout.addWidget(heading)

        # --- connection panel
        panel, inner = self._panel()
        self.local_toggle = QCheckBox("PC 직접 연결 사용")
        self.local_toggle.setObjectName("localConn.enabled")
        self.local_toggle.setChecked(self._local_on)
        self.local_toggle.toggled.connect(self.set_local_on)
        # the default unchecked box nearly vanishes on dark surfaces; the checked state keeps the native look
        theme.styled(self.local_toggle, "QCheckBox::indicator:unchecked{width:14px;height:14px;border:1px solid @ink_muted@;"
                                        "border-radius:3px;background:@surface@;}")
        inner.addWidget(self.local_toggle)
        self.local_note = _label(LOCAL_OFF_NOTE, "acNote")
        self.local_note.setObjectName("localConn.offNote")
        theme.styled(self.local_note, "color:@nav_active@;font-size:9pt;")
        set_shown(self.local_note, not self._local_on)
        inner.addWidget(self.local_note)
        head = QHBoxLayout()
        head.addWidget(_label("AI 앱과 연결", "acTitle", wrap=False))
        head.addStretch(1)
        self.guide_button = button("연결 안내", self._open_guide)
        self.guide_button.setObjectName("guideButton")
        self.refresh_button = button("새로 확인", self.refresh)
        self.refresh_button.setObjectName("refreshButton")
        head.addWidget(self.refresh_button)
        head.addWidget(self.guide_button)
        inner.addLayout(head)
        inner.addWidget(_label("Claude나 ChatGPT 앱 대화창에서 \"업무 비서\"에게 일을 맡깁니다. 연결은 이 PC 안에서만 이루어지고 "
                               "업무 비서가 자료를 밖으로 보내지 않습니다.", "acMuted"))
        self.portable_note = _label(PORTABLE_NOTE, "acNote")
        set_shown(self.portable_note, self._portable)
        inner.addWidget(self.portable_note)
        self.cards_layout = QBoxLayout(QBoxLayout.LeftToRight)
        self.cards_layout.setSpacing(12)
        self.cards = {CLAUDE: _AgentCard(CLAUDE), CODEX: _AgentCard(CODEX)}
        for card in self.cards.values():
            card.action.connect(self._on_card_action)
            self.cards_layout.addWidget(card, 1, Qt.AlignTop)
            card.hide()
        inner.addLayout(self.cards_layout)
        self.loading = _label("AI 앱 설치 상태를 확인하는 중…", "acMuted")
        self.loading.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.loading.setMinimumHeight(_CARD_ROW_HEIGHT[0])  # UA-13b: hold the cards' place so the page does not jump when they appear
        inner.addWidget(self.loading)
        self.message = _label("", "acNote")
        self.message.hide()
        inner.addWidget(self.message)
        layout.addWidget(panel)

        # --- examples
        panel, inner = self._panel()
        inner.addWidget(_label(EXAMPLES_HEADING, "acTitle", wrap=False))
        self.example_buttons: list[QPushButton] = []
        inner.addWidget(example_block(self.example_buttons))
        layout.addWidget(panel)

        # --- approval and checks
        extra = self.cards[CODEX].extra_layout
        title = _label(APPROVAL_TITLE, "acTitle", wrap=False)
        title.setStyleSheet("font-size:10pt;")
        extra.addWidget(title)
        extra.addWidget(_label(APPROVAL_NOTE, "acMuted"))
        row = QHBoxLayout()
        self.approve_button = QPushButton(APPROVE_TEXT)
        self.prompt_button = QPushButton(PROMPT_TEXT)
        self.approval_group = QButtonGroup(self)
        self.approval_group.setExclusive(True)
        for value, widget, name in (("approve", self.approve_button, "approvalApprove"), ("prompt", self.prompt_button, "approvalPrompt")):
            widget.setObjectName(name)
            widget.setCheckable(True)
            self.approval_group.addButton(widget)
            widget.clicked.connect(lambda _=False, v=value: self.set_approval(v))
            row.addWidget(widget)
        row.addStretch(1)
        extra.addLayout(row)
        panel, inner = self._panel()
        row = QHBoxLayout()
        row.addWidget(_label("연결이 안 되나요?", "acMuted", wrap=False))
        self.check_button = button("연결 점검", self.run_check)
        self.check_button.setObjectName("checkButton")
        self.report_button = button("문제 보고 복사", self.copy_report)
        self.report_button.setObjectName("reportButton")
        row.addWidget(self.check_button)
        row.addWidget(self.report_button)
        row.addStretch(1)
        inner.addLayout(row)
        self.check_result = _label("", "acNote")
        self.check_result.hide()
        inner.addWidget(self.check_result)
        layout.addWidget(panel)
        layout.addStretch(1)
        self._sync_approval_buttons()
        self._relayout()

    # --- construction helpers
    def _panel(self) -> tuple[QFrame, QVBoxLayout]:
        panel = QFrame()
        panel.setObjectName("acPanel")
        inner = QVBoxLayout(panel)
        inner.setContentsMargins(14, 12, 14, 12)
        inner.setSpacing(9)
        return panel, inner

    def _relayout(self) -> None:
        wide = self.width() >= 820 or self.width() <= 0
        self.cards_layout.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.server_card.refresh()
        if self._auto_refresh:
            self.refresh()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._alive = False
        self.server_card.close()
        super().closeEvent(event)

    def _guard(self, callback: Callable[[Any, Any], None]) -> Callable[[Any, Any], None]:
        def run(result, error):
            if self._alive:
                callback(result, error)
        return run

    # --- state
    def refresh(self) -> None:
        """Detect in the background; the cards update when it finishes."""
        if self._detecting:
            self._again = True
            return
        self._detecting = True
        self.loading.setVisible(self.detection is None)
        self.refresh_button.setEnabled(False)
        self.runner.run(self.backend.detect, self._guard(self._on_detected))

    def _on_detected(self, detection: reg.Detection | None, error: BaseException | None) -> None:
        self._detecting = False
        self.refresh_button.setEnabled(True)
        self.loading.hide()
        if detection is None:
            self.loading.setText(f"상태를 확인하지 못했습니다 ({type(error).__name__ if error else '알 수 없음'}). [새로 확인]을 눌러 보세요.")
            self.loading.show()
        else:
            self.detection = detection
            self._apply()
        if self._again:
            self._again = False
            self.refresh()

    def set_detection(self, detection: reg.Detection) -> None:
        """Show a detection result directly (used by snapshots and tests)."""
        self.detection = detection
        self.loading.hide()
        self._apply()

    def _apply(self) -> None:
        det = self.detection
        if det is None:
            return
        last, loaded = read_last_tool_call(self.store), read_last_client(self.store)
        recommended = recommended_target(det)
        self.states = {t: card_state(t, getattr(det, t), last, loaded=loaded) for t in (CLAUDE, CODEX)}
        for target, card in self.cards.items():
            card.apply(self.states[target], target == recommended, self._busy, self._local_on)
            card.set_note(RESTART_NOTE if target == CLAUDE and self.states[target].stale and reg.claude_restart_pending() else "")
            card.show()
        codex = self.states[CODEX]
        self.cards[CODEX].extra.setVisible(codex.installed and not codex.blocked)  # nothing to ask while ChatGPT is not there
        _CARD_ROW_HEIGHT[0] = max(self.cards_layout.sizeHint().height(), 60)  # remembered for the next time the page opens
        self.summary_changed.emit(self.status_summary())

    def status_summary(self) -> str:
        """Short text for the settings category button ("Claude 연결됨", "연결 안 됨" ...)."""
        if not self.states:
            return "확인 중" if self._detecting else ""  # not checked yet: the settings list stays quiet
        return summarize(list(self.states.values()))

    def recommended(self) -> str | None:
        return recommended_target(self.detection) if self.detection else None

    # --- actions
    def _forget_use(self, target: str) -> None:
        """After a disconnect the old tool call proves nothing about the next registration: drop this AI's records."""
        for key in (LAST_TOOL_CALL_SETTING, LAST_CLIENT_SETTING):
            try:
                record = parse_last_client(self.store.get_setting(key))
                if record is not None and record.family == target:
                    self.store.set_setting(key, None)
            except Exception:  # noqa: BLE001
                pass

    def _on_card_action(self, target: str, action: str) -> None:
        if action in ("install", "login", "connect", "verify", "guide"):
            self.open_wizard(target)  # the wizard opens on the step that is next for this state (or the connected summary)
        elif action == "open":
            if target == CODEX:  # a new Codex thread: local servers only work on the app's Codex screen, not in plain chat
                ok = self.backend.open_url(codex_new_thread_url())
                self._show_message("ChatGPT 앱의 Codex 화면을 열었습니다." if ok else "ChatGPT(Codex)를 열지 못했습니다.")
                return
            self._job(lambda: self.backend.launch(target), lambda ok:f"{SHORT_TITLES[target]}{josa(SHORT_TITLES[target], '을/를')} 열었습니다." if ok else f"{SHORT_TITLES[target]}{josa(SHORT_TITLES[target], '을/를')} 열지 못했습니다.", refresh=False)
        elif action == "reregister":
            if self.detection is not None and getattr(self.detection, target).running:
                self.open_wizard(target, start_step=STEP_REGISTER)  # the app must restart: the wizard asks first, as the first time
                return
            approval = get_approval(self.store)
            self._job(lambda: self.backend.register(target, "auto", approval), self._reg_message, changed=True)
        elif action == "disconnect":
            def message(result: Any) -> str:
                if getattr(result, "ok", True):
                    self._forget_use(target)
                return self._reg_message(result)
            self._job(lambda: self.backend.unregister(target), message, changed=True)

    @staticmethod
    def _reg_message(result: Any) -> str:
        return getattr(result, "message_ko", "") or str(result)

    def _job(self, fn: Callable[[], Any], message: Callable[[Any], str], *, changed: bool = False, refresh: bool = True,
             commit: Callable[[], None] | None = None) -> None:
        """Run ``fn`` off the UI thread. ``commit`` runs only after it succeeded (ok result, no error), before the message."""
        self._set_busy(True)

        def done(result, error):
            self._set_busy(False)
            if error is not None:
                self._show_message(f"실패했습니다 ({type(error).__name__})")
            else:
                ok = getattr(result, "ok", True)
                if ok and commit is not None:
                    commit()
                self._show_message(message(result))
                if changed and ok:
                    self.connection_changed.emit()
            self._sync_approval_buttons()
            if refresh:
                self.refresh()
        self.runner.run(fn, self._guard(done))

    def set_local_on(self, enabled: bool) -> None:
        """PC 직접 연결 켜고 끄기. 설정에 쓰고 등록 버튼을 막거나 푼다(AI 앱의 등록 자체는 그대로)."""
        enabled = bool(enabled)
        try:
            set_local_mcp_enabled(self.store, enabled)
        except Exception:  # noqa: BLE001
            self.local_toggle.blockSignals(True)
            self.local_toggle.setChecked(self._local_on)
            self.local_toggle.blockSignals(False)
            self._show_message("설정을 저장하지 못했습니다.")
            return
        self._local_on = enabled
        if self.local_toggle.isChecked() != enabled:
            self.local_toggle.blockSignals(True)
            self.local_toggle.setChecked(enabled)
            self.local_toggle.blockSignals(False)
        set_shown(self.local_note, not enabled)
        for card in self.cards.values():
            if card.state is not None:
                card.apply(card.state, card.property("recommended") is True, self._busy, enabled)

    def refresh_server_card(self) -> None:
        self.server_card.status_changed()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for card in self.cards.values():
            if card.state is not None:
                card.apply(card.state, card.property("recommended") is True, busy, self._local_on)

    def _show_message(self, text: str) -> None:
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def _open_wizard_window(self) -> QDialog | None:
        dialog = self.wizard
        try:
            return dialog if dialog is not None and dialog.isVisible() else None
        except RuntimeError:  # the C++ dialog is gone
            return None

    def open_wizard(self, target: str, **options: Any) -> QDialog:
        current = self._open_wizard_window()
        if current is not None:  # ES-01: one wizard at a time; bring the open one forward
            current.raise_()
            current.activateWindow()
            if getattr(current, "target", target) != target:
                self._show_message(f"{SHORT_TITLES.get(getattr(current, 'target', ''), 'AI')} 연결 안내가 이미 열려 있습니다. "
                                   "그 창을 마치거나 [나중에]로 닫은 뒤 다시 눌러 주세요.")
            return current
        dialog = self._wizard_factory(target, **options)
        self.wizard = dialog
        if hasattr(dialog, "connection_changed"):
            dialog.connection_changed.connect(self.connection_changed)
        dialog.finished.connect(lambda _=0: self.refresh() if self._alive else None)
        self.wizard_opened.emit(target)
        dialog.open()
        return dialog

    def _default_wizard(self, target: str, **options: Any) -> QDialog:
        return AgentSetupWizard(self.store, target, backend=self.backend, parent=self, **options)

    def guide_target(self) -> str:
        """The AI the header button's wizard is about: the one in use (latest tool call), else one waiting for its check,
        else the recommended one -- so it matches what that AI's card button would open."""
        states = self.states
        last = read_last_tool_call(self.store)
        if last is not None and last.family in states and states[last.family].chip == "연결됨":
            return last.family
        for chip in ("연결됨", "확인 필요"):
            for target in (CLAUDE, CODEX):
                if target in states and states[target].chip == chip:
                    return target
        return self.recommended() or CLAUDE

    def _open_guide(self) -> None:
        self.open_wizard(self.guide_target())

    # --- approval
    def approval(self) -> str:
        return get_approval(self.store)

    def _sync_approval_buttons(self) -> None:
        current = get_approval(self.store)
        for value, widget, text in (("approve", self.approve_button, APPROVE_TEXT), ("prompt", self.prompt_button, PROMPT_TEXT)):
            widget.setChecked(value == current)
            widget.setText(("✓ " if value == current else "") + text)  # the choice is not shown by colour alone
            _set_prop(widget, "primary", value == current)

    def set_approval(self, value: str) -> None:
        if value not in reg.APPROVAL_MODES:
            return
        previous = get_approval(self.store)
        changed = previous != value
        if not changed:
            self._sync_approval_buttons()
            return
        self.backend.log("approval_changed", None, value)
        codex = self.detection.codex if self.detection else None
        if codex is not None and codex.registered:
            # The new value is saved (and shown with its check mark) only once Codex really has it: a failed
            # re-registration leaves the old value everywhere instead of a screen that says something untrue.
            label = "매번 확인" if value == "prompt" else "묻지 않고 실행"
            old_label = "매번 확인" if previous == "prompt" else "묻지 않고 실행"
            self._job(lambda: self.backend.register(CODEX, "toml", value),
                      lambda r: (f"ChatGPT(Codex) 연결을 '{label}'으로 다시 등록했습니다." if r.ok else
                                 f"다시 등록하지 못했습니다. {r.message_ko} 승인 방식은 이전 값 '{old_label}'으로 그대로 둡니다."),
                      changed=True, commit=lambda: _set_approval(self.store, value))
        else:
            _set_approval(self.store, value)
            self._sync_approval_buttons()
            self._show_message("ChatGPT(Codex)를 등록할 때 적용됩니다.")

    # --- checks
    def run_check(self) -> None:
        self.check_button.setEnabled(False)
        self.check_result.setText("업무 비서 자체 점검 중…")
        self.check_result.show()
        previous = self._raw_last_client()

        def done(result, error):
            self.check_button.setEnabled(True)
            self._restore_last_client(previous)
            if error is not None or result is None:
                text = f"점검하지 못했습니다 ({type(error).__name__ if error else '알 수 없음'})"
            else:
                text = ("업무 비서 자체 점검: " + result.message_ko) if result.ok else ("업무 비서 자체 점검 실패: " + result.message_ko)
            self.check_result.setText(text)
            self.backend.log("page_self_check", bool(result and result.ok), text)
        self.runner.run(self.backend.self_check, self._guard(done))

    def _raw_last_client(self) -> str | None:
        try:
            return self.store.get_setting(LAST_CLIENT_SETTING)
        except Exception:  # noqa: BLE001
            return None

    def _restore_last_client(self, previous: str | None) -> None:
        restore_last_client(self.store, previous)

    def copy_report(self) -> None:
        det = self.detection

        def done(result, error):
            copy_to_clipboard(result if isinstance(result, str) else f"보고서를 만들지 못했습니다 ({type(error).__name__})")
            self._show_message("문제 보고 내용을 복사했습니다. 지원 요청에 붙여 넣으세요.")
        self.runner.run(lambda: self.backend.report(det, self.store), self._guard(done))


def restore_last_client(store: Any, previous: str | None) -> None:
    """The server records every client that connects, including our own self-check; put the real value back."""
    try:
        current = parse_last_client(store.get_setting(LAST_CLIENT_SETTING))
        if current is not None and current.name == SELF_CHECK_CLIENT and previous != store.get_setting(LAST_CLIENT_SETTING):
            store.set_setting(LAST_CLIENT_SETTING, previous)
    except Exception:  # noqa: BLE001
        pass


# ==================================================================================================================
# setup wizard
# ==================================================================================================================
STEP_INSTALL, STEP_LOGIN, STEP_REGISTER, STEP_VERIFY, STEP_USAGE, STEP_CONNECTED = range(6)
STEP_NAMES = ("① 설치", "② 로그인", "③ 연결 등록", "④ 연결 확인", "⑤ 사용법")
_PAGE_LOADING, _PAGE_POLICY, _PAGE_CONNECTED = 0, 6, 7  # stack index of step n is n + 1 (STEP_CONNECTED has its own page)
RESTART_HINTS = {CLAUDE: "Claude를 완전히 종료했다가 다시 열어야 연결이 적용됩니다.",
                 CODEX: "ChatGPT 앱은 완전히 종료했다가 다시 열어야 연결이 적용됩니다."}


def _install_specs(target: str) -> list[dict]:
    """Design 4.3: the ordered install fallbacks."""
    if target == CLAUDE:
        return [dict(kind="auto", step=1, title="자동 설치", sub="관리자 권한 없이 설치합니다. 1분쯤 걸립니다.", button="진행"),
                dict(kind="auto", step=2, title="공식 설치 파일 받아서 실행", sub="claude.ai에서 받은 파일의 서명(Anthropic)을 확인한 뒤 실행합니다.", button="진행"),
                dict(kind="store", step=0, title="Microsoft Store에서 설치", sub="", button="Store 열기"),
                dict(kind="manual", step=0, title="직접 설치하기 (안내)", sub="", button="안내 보기")]
    return [dict(kind="auto", step=1, title="자동 설치", sub="관리자 권한 없이 설치합니다. 10초에서 1분쯤 걸립니다.", button="진행"),
            dict(kind="auto", step=2, title="Microsoft Store 방식으로 자동 설치", sub="", button="진행"),
            dict(kind="store", step=0, title="Microsoft Store에서 설치", sub="", button="Store 열기"),
            dict(kind="manual", step=0, title="직접 설치하기 (안내)", sub="", button="안내 보기")]


def _register_specs(target: str) -> list[dict]:
    """Design 4.5: the ordered registration fallbacks (Claude Code CLI is not a Claude Desktop fallback)."""
    if target == CLAUDE:
        return [dict(kind="json", title="설정 파일에 연결 추가", sub="Claude를 한 번 종료했다가 다시 시작합니다. 기존 설정은 백업하고 유지합니다.", button="다시 시작하고 연결"),
                dict(kind="mcpb", title="Claude 안에서 확장 파일로 설치", sub="Claude에 끼워 넣는 확장 파일을 만들고 그 폴더를 열어 드립니다.", button="파일 만들기"),
                dict(kind="manual", title="직접 편집 안내", sub="설정 파일에 붙여 넣을 내용을 복사합니다.", button="안내 보기")]
    if target == CODEX:
        return [dict(kind="toml", title="설정 파일에 연결 추가", sub="ChatGPT 앱의 설정 파일에 업무 비서 항목만 추가합니다. 기존 설정은 백업하고 유지합니다.", button="연결하기"),
                dict(kind="command", title="ChatGPT 앱의 등록 기능 사용", sub="ChatGPT 앱에 들어 있는 등록 기능으로 연결합니다.", button="진행"),
                dict(kind="values", title="앱 설정 화면에서 직접 추가", sub="ChatGPT 앱 설정에서 연결을 직접 추가할 때 넣을 값을 복사합니다.", button="값 보기"),
                dict(kind="manual", title="직접 편집 안내", sub="ChatGPT 앱의 설정 파일 끝에 붙여 넣을 내용을 복사합니다.", button="안내 보기")]
    return [dict(kind="cli", title="Claude Code에 자동 등록", sub="Claude Code에 업무 비서를 등록합니다.", button="연결하기"),
            dict(kind="manual", title="직접 명령 안내", sub="터미널에 붙여 넣을 명령을 복사합니다.", button="안내 보기")]


def _install_reason(result: Any) -> str:
    """What happened, in plain words; the exit code is :func:`_install_detail` (folded under "자세히")."""
    if result is None:
        return "예상하지 못한 문제가 생겼습니다"
    if getattr(result, "cancelled", False):
        return "취소했습니다"
    if getattr(result, "timed_out", False):
        return "시간이 너무 오래 걸려 중단했습니다"
    code = getattr(result, "exit_code", None)
    if code is None:
        return getattr(result, "message_ko", "") or "설치를 시작하지 못했습니다"
    return "설치가 끝까지 진행되지 않았습니다"


def _install_detail(result: Any) -> str:
    if result is None:
        return ""
    code = getattr(result, "exit_code", None)
    if code is None:
        return ""
    shown = f"0x{code & 0xFFFFFFFF:X}" if code < 0 or code > 255 else str(code)
    return f"설치 프로그램 오류 코드 {shown}"


class AgentSetupWizard(QDialog):
    """AI connection wizard (mockup section 2).  ``target``: "claude_desktop", "codex" (or "claude_code")."""
    connection_changed = Signal()  # a registration was written (also emitted when the dialog closes after one)
    verified = Signal(str)         # target connected and seen by the server

    def __init__(self, store: Any, target: str = CLAUDE, *, backend: Backend | None = None, runner: Any = None,
                 explicit_db: str | os.PathLike | None = None, parent: QWidget | None = None,
                 detection: reg.Detection | None = None, poll_ms: int = 4000, verify_poll_ms: int = 2000,
                 verify_timeout_s: float = 180.0, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] | None = None, auto_start: bool = True, entry_check_ms: int = 5000,
                 start_step: int | None = None):
        super().__init__(parent)
        if target not in (CLAUDE, CODEX, CLAUDE_CODE):
            raise ValueError(f"unknown target {target!r}")
        self.store = store
        self.target = target
        self.backend = backend or Backend(explicit_db)
        self.runner = runner or ThreadRunner(self)
        self._clock = clock
        self.entry_check_ms = entry_check_ms  # Claude rewrites its config at start: re-read it this long after the relaunch
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.started_at = self._now()
        self.verify_timeout_s = verify_timeout_s
        self.detection: reg.Detection | None = detection
        self.step = -1
        self.done_steps: set[int] = set()
        self._alive = True
        self._changed = False
        self._busy_detect = False
        self._install_busy = False
        self._cancel = threading.Event()
        self._install_cursor = 0
        self._register_cursor = 0
        self._register_busy = False
        self._launched = False
        self._quit_by_us = False
        self._codex_quit_by_us = False  # we closed the ChatGPT app for the registration: relaunch it afterwards
        self._server_loaded = False
        self._verified = False
        self._wait_t0: float | None = None
        self._self_ok = False
        self._previous_last_client: str | None = None
        self._start_step = start_step  # an explicit entry point (the card's [다시 등록] with the app running); None: where the state says
        self._app_fresh = False  # we restarted the AI app after writing the entry: no "restart it" hint
        self.setObjectName("agentSetupWizard")
        self.setWindowTitle(f"{SHORT_TITLES[target]} 연결")
        self.setModal(False)
        theme.styled(self, STYLE)
        fit_to_available(self, 680, 640)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)
        self.title = heading(f"{SHORT_TITLES[target]} 연결")
        self.title.setObjectName("wizardTitle")
        theme.styled(self.title, "font-size:16pt;font-weight:700;color:@ink_strong@;")
        outer.addWidget(self.title)
        self.stepbar = QWidget()
        sb = QHBoxLayout(self.stepbar)
        sb.setContentsMargins(0, 0, 0, 0)
        sb.setSpacing(4)
        self.step_labels = []
        for name in STEP_NAMES:
            label = QLabel(name)
            label.setObjectName("wizStep")
            label.setAlignment(Qt.AlignCenter)
            label.setProperty("state", "todo")
            sb.addWidget(label, 1)
            self.step_labels.append(label)
        outer.addWidget(self.stepbar)
        self.stack = QStackedWidget()
        outer.addWidget(_scrolling(self.stack), 1)
        self.stack.addWidget(self._build_loading())
        self.stack.addWidget(self._build_install())
        self.stack.addWidget(self._build_login())
        self.stack.addWidget(self._build_register())
        self.stack.addWidget(self._build_verify())
        self.stack.addWidget(self._build_usage())
        self.stack.addWidget(self._build_policy())
        self.stack.addWidget(self._build_connected())
        self.status_line = _label("", "acNote")
        self.status_line.hide()
        outer.addWidget(self.status_line)
        bottom = QHBoxLayout()
        self.report_button = button("문제 보고 복사", self.copy_report)
        self.report_button.setObjectName("wizardReport")
        self.later_button = button("나중에", self.reject)
        self.later_button.setObjectName("wizardLater")
        bottom.addWidget(self.report_button)
        bottom.addStretch(1)
        bottom.addWidget(self.later_button)
        outer.addLayout(bottom)

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(poll_ms)
        self.poll_timer.timeout.connect(self._poll)
        self.verify_timer = QTimer(self)
        self.verify_timer.setInterval(verify_poll_ms)
        self.verify_timer.timeout.connect(self.tick_verify)
        self.stack.setCurrentIndex(_PAGE_LOADING)
        if auto_start:
            self.start()

    # ------------------------------------------------------------------ helpers
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        fit_to_available(self)  # the screen it opens on may be smaller than the one it was built for
        area = window_fit.available_size(self)
        top_left = self.pos()
        if window_fit.AVAILABLE_OVERRIDE is None and top_left.y() + self.height() > area.height() + 8:
            self.move(QPoint(top_left.x(), 0))

    def _log(self, event: str, ok: bool | None, detail: str = "") -> None:
        self.backend.log(f"wizard:{self.target}:{event}", ok, detail)

    def _run(self, fn: Callable[[], Any], callback: Callable[[Any, BaseException | None], None]) -> None:
        def guarded(result, error):
            if self._alive:
                callback(result, error)
        self.runner.run(fn, guarded)

    def _status(self) -> reg.TargetStatus:
        assert self.detection is not None
        return getattr(self.detection, self.target)

    def _say(self, text: str) -> None:
        self.status_line.setText(text)
        self.status_line.setVisible(bool(text))

    def _approval(self) -> str:
        return get_approval(self.store)

    def _page_index(self, step: int) -> int:
        return _PAGE_CONNECTED if step == STEP_CONNECTED else step + 1

    # ------------------------------------------------------------------ pages
    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 2, 6, 2)
        layout.setSpacing(9)
        return widget, layout

    def _build_loading(self) -> QWidget:
        page, layout = self._page()
        self.loading_label = _label("AI 앱 설치 상태를 확인하는 중…", "acHint")
        layout.addWidget(self.loading_label)
        layout.addStretch(1)
        return page

    def _build_policy(self) -> QWidget:
        page, layout = self._page()
        self.policy_label = _label(POLICY_MESSAGE, "acWarn")
        layout.addWidget(self.policy_label)
        close = button("닫기", self.reject, True)
        close.setObjectName("policyClose")
        layout.addWidget(close, 0, Qt.AlignLeft)
        layout.addStretch(1)
        return page

    # --- install
    def _build_install(self) -> QWidget:
        page, layout = self._page()
        self.install_hint = _label("", "acHint")
        layout.addWidget(self.install_hint)
        self.install_specs = _install_specs(self.target) if self.target != CLAUDE_CODE else []
        self.install_rows: list[_AltRow] = []
        for i, spec in enumerate(self.install_specs):
            row = _AltRow(i, spec["title"], spec["sub"], spec["button"])
            row.clicked.connect(self._install_action)
            layout.addWidget(row)
            self.install_rows.append(row)
        self.install_info = _label("", "acHint")
        self.install_info.hide()
        layout.addWidget(self.install_info)
        row = QHBoxLayout()
        self.install_cancel = button("설치 취소", self.cancel_install)
        self.install_cancel.setObjectName("installCancel")
        self.install_cancel.hide()
        self.installed_button = button("설치했어요", self.recheck_install)
        self.installed_button.setObjectName("installedButton")
        row.addWidget(self.install_cancel)
        row.addStretch(1)
        row.addWidget(self.installed_button)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def _enter_install(self) -> None:
        det = self.detection
        if not getattr(self, "_install_inited", False):
            self._install_inited = True
            self._install_cursor = 0
            if det is not None and not det.winget:
                for i, spec in enumerate(self.install_specs):
                    if spec["kind"] == "auto" and (spec["step"] == 1 or self.target == CODEX):
                        self.install_rows[i].set_state("failed", "이 PC에서는 자동 설치를 쓸 수 없습니다",
                                                       detail="Windows 패키지 관리자(winget)를 찾지 못했습니다")
                        self._install_cursor = max(self._install_cursor, i + 1)
            self._refresh_install_rows()
            self.install_hint.setText(f"{SHORT_TITLES[self.target]} 앱이 아직 설치되어 있지 않습니다. 자동으로 설치합니다."
                                      if self._install_cursor == 0 else "자동 설치를 쓸 수 없어 다음 방법으로 이어서 설치합니다.")
            if self.target == CODEX and det is not None and det.codex.classic:
                self.install_hint.setText(CLASSIC_DETAIL + " " + self.install_hint.text())
            if self._install_cursor == 0:
                self._run_install(0)
        self.poll_timer.start()

    def _refresh_install_rows(self) -> None:
        for i, row in enumerate(self.install_rows):
            if row.state in ("running", "done"):
                continue
            current = i == self._install_cursor
            state = row.state if row.state in ("failed", "opened") else "pending"
            row.set_state(state, row.reason.text(), primary=current, enabled=not self._install_busy)

    def _install_action(self, index: int) -> None:
        if self._install_busy:
            return
        spec = self.install_specs[index]
        kind = spec["kind"]
        if kind == "auto":
            self._run_install(index)
        elif kind == "store":
            uri = self.backend.store_uri(self.target)
            ok = bool(uri) and self.backend.open_url(uri)
            self._log(f"install_store", ok, uri or "")
            self.install_rows[index].set_state("opened" if ok else "failed", "" if ok else "Store를 열지 못했습니다", primary=True)
            if not ok:
                self._install_cursor = index + 1
            self.install_info.setText("Store에서 설치한 뒤 이 창으로 돌아오면 자동으로 알아차립니다. 안 되면 [설치했어요]를 누르세요.")
            self.install_info.show()
            self._refresh_install_rows()
        else:
            self._show_manual_install(index)

    def _show_manual_install(self, index: int) -> None:
        url = DOWNLOAD_PAGE.get(self.target, "")
        ok = self.backend.open_url(url)
        self._log("install_manual", ok, url)
        name = SHORT_TITLES[self.target]
        self.install_rows[index].set_state("opened", primary=True)
        self.install_cursor_manual = True
        self.install_info.setText(f"1. 열린 웹 페이지에서 {name} 설치 파일을 내려받으세요.\n"
                                  "2. 내려받은 파일을 실행해 설치하세요.\n"
                                  "3. 설치가 끝나면 이 창의 [설치했어요]를 누르세요.\n"
                                  "회사 PC라서 설치가 막히면 IT 담당자에게 설치를 요청하세요.")
        self.install_info.show()
        self._refresh_install_rows()

    def _run_install(self, index: int) -> None:
        spec = self.install_specs[index]
        row = self.install_rows[index]
        self._install_busy = True
        self._cancel = threading.Event()
        cancel = self._cancel
        with _INSTALL_LOCK:
            job = _INSTALL_JOBS.get(self.target)
            running = job if job is not None and not job.finished else None
            if running is None:
                job = _INSTALL_JOBS[self.target] = InstallJob(self.target, spec["step"], index)
        if running is not None:
            self._attach_install(running)
            return
        self._cancel = cancel = job.cancel
        row.set_state("running")
        self.install_cancel.show()
        self._refresh_install_rows()
        self._say(f"{spec['title']} 실행 중… [나중에]로 창을 닫아도 설치는 계속되고, 다시 열면 이어서 보여 줍니다.")
        self._log(f"install_{spec['step']}", None, "start")

        def work():
            try:
                result = self.backend.install(self.target, spec["step"], cancel)
            except BaseException as exc:  # noqa: BLE001 - recorded for a wizard that attaches later, then reported as usual
                _finish_install(job, None, exc)
                raise
            _finish_install(job, result, None)
            return result
        self._run(work, lambda result, error: self._on_install_done(index, result, error))

    def _attach_install(self, job: InstallJob) -> None:
        """An install of this app is already running (started by an earlier wizard): follow it, never start another."""
        index = min(job.index, len(self.install_rows) - 1)
        self._install_busy = True
        self._cancel = job.cancel
        self.install_rows[index].set_state("running")
        self.install_cancel.show()
        self._refresh_install_rows()
        self._say("설치가 아직 진행 중입니다. 끝나면 이어서 진행합니다. 새로 시작하지 않습니다.")
        self._log("install_attach", None, f"step={job.step}")
        timer = QTimer(self)
        timer.setInterval(400)

        def check():
            if not job.finished:
                return
            timer.stop()
            timer.deleteLater()
            if self._alive:
                self._on_install_done(index, job.result, job.error)
        timer.timeout.connect(check)
        timer.start()
        self._attach_timer = timer

    def _on_install_done(self, index: int, result: Any, error: BaseException | None) -> None:
        row = self.install_rows[index]
        self._install_busy = False
        self.install_cancel.hide()
        self._say("")
        if error is None and result is not None and result.ok:
            self._log(f"install_{self.install_specs[index]['step']}", True, "ok")
            self._run(self.backend.detect, lambda det, err: self._after_install_detect(index, det, err))
            return
        reason = _install_reason(result) if error is None else "예상하지 못한 문제가 생겼습니다"
        detail = _install_detail(result) if error is None else f"{type(error).__name__}: {error}"
        self._log(f"install_{self.install_specs[index]['step']}", False, f"{reason} | {detail}" if detail else reason)
        self._install_failed(index, reason, detail)

    def _install_failed(self, index: int, reason: str, detail: str = "") -> None:
        self.install_rows[index].set_state("failed", reason, detail=detail)
        self._install_cursor = max(self._install_cursor, index + 1)
        self._install_cursor = min(self._install_cursor, len(self.install_rows) - 1)
        self.install_hint.setText(f"{self.install_specs[index]['title']} 방법으로는 설치하지 못했습니다. 다음 방법으로 이어서 설치할게요.")
        self._refresh_install_rows()

    def _after_install_detect(self, index: int, det: Any, error: BaseException | None) -> None:
        if det is not None:
            self.detection = det
        if det is not None and self._status().installed:
            self.install_rows[index].set_state("done")
            self.done_steps.add(STEP_INSTALL)
            self._advance_after_install()
        else:
            self._install_failed(index, "설치는 끝났지만 앱을 찾지 못했습니다", "설치 뒤에도 앱의 실행 파일을 찾지 못했습니다")

    def cancel_install(self) -> None:
        job = running_install(self.target)
        (job.cancel if job is not None else self._cancel).set()
        self._log("install_cancel", None, "requested")
        self._say("설치를 취소하는 중…")

    def recheck_install(self) -> None:
        self._say("설치된 앱을 확인하는 중…")

        def done(det, error):
            if det is not None:
                self.detection = det
            if det is not None and self._status().installed:
                self._say("")
                self._advance_after_install()
            else:
                classic = det is not None and self.target == CODEX and self._status().classic
                self._say(CLASSIC_DETAIL if classic else "아직 설치된 앱을 찾지 못했습니다. 설치가 끝난 뒤 다시 눌러 보세요.")
        self._run(self.backend.detect, done)

    def _advance_after_install(self) -> None:
        if self.step == STEP_INSTALL:
            st = self._status()
            self.done_steps.add(STEP_INSTALL)
            self._goto(STEP_LOGIN if not (st.registered or st.logged_in) else self._first_open_step(start=STEP_LOGIN))

    # --- login
    def _build_login(self) -> QWidget:
        page, layout = self._page()
        text = ("열린 창에서 로그인하세요. 무료 계정도 됩니다(확인 중). 계정이 없으면 같은 창에서 가입할 수 있습니다.")
        if self.target != CODEX:
            text += "\n이미 로그인되어 있으면 바로 [로그인 했어요]를 누르세요."
        if self.target == CODEX:
            text += "\n로그인한 뒤 ChatGPT 앱에서 Codex를 선택하세요. 일반 채팅이 아니라 Codex 화면에서 연결이 동작합니다."
        self.login_text = _label(text, "acHint")
        layout.addWidget(self.login_text)
        self.login_note = _label("로그인을 마치면 아래 [로그인 했어요]를 누르세요." + (" (로그인 파일이 생기면 자동으로 넘어갑니다)" if self.target == CODEX else ""), "acMuted")
        layout.addWidget(self.login_note)
        row = QHBoxLayout()
        self.launch_button = button(f"{SHORT_TITLES[self.target]} 열기", self._launch_app)
        self.launch_button.setObjectName("launchButton")
        self.logged_in_button = button("로그인 했어요", lambda: self._login_done(manual=True), True)
        self.logged_in_button.setObjectName("loggedInButton")
        row.addWidget(self.launch_button)
        row.addStretch(1)
        row.addWidget(self.logged_in_button)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def _enter_login(self) -> None:
        if not self._launched:
            self._launched = True
            self._launch_app()
        self.poll_timer.start()

    def _launch_app(self) -> None:
        self._log("launch", None, "request")
        def done(ok, err):
            if ok and self.target == CODEX and self.detection is not None:
                self.detection.codex.running = True  # the registration step then asks for a restart first
            self._say("" if ok else f"{SHORT_TITLES[self.target]}{josa(SHORT_TITLES[self.target], '을/를')} 열지 못했습니다. 시작 메뉴에서 직접 열어 주세요.")
        self._run(lambda: self.backend.launch(self.target), done)

    def _login_done(self, manual: bool = False) -> None:
        if self.step != STEP_LOGIN:
            return
        self._log("login_done", True, "manual" if manual else "auto")
        self.done_steps.add(STEP_LOGIN)
        self._goto(STEP_REGISTER)

    # --- register
    def _build_register(self) -> QWidget:
        page, layout = self._page()
        self.register_hint = _label("", "acHint")
        layout.addWidget(self.register_hint)
        self.register_specs = _register_specs(self.target)
        self.register_rows: list[_AltRow] = []
        for i, spec in enumerate(self.register_specs):
            row = _AltRow(i, spec["title"], spec["sub"], spec["button"])
            row.clicked.connect(self._register_action)
            layout.addWidget(row)
            self.register_rows.append(row)
        if self.target == CODEX:
            panel = QFrame()
            panel.setObjectName("acPanel")
            pl = QVBoxLayout(panel)
            pl.addWidget(_label(APPROVAL_TITLE, "acMuted"))
            arow = QHBoxLayout()
            self.wiz_approve = QPushButton(APPROVE_TEXT)
            self.wiz_prompt = QPushButton(PROMPT_TEXT)
            self.wiz_group = QButtonGroup(self)
            for value, widget, name in (("approve", self.wiz_approve, "wizApprove"), ("prompt", self.wiz_prompt, "wizPrompt")):
                widget.setObjectName(name)
                widget.setCheckable(True)
                self.wiz_group.addButton(widget)
                widget.clicked.connect(lambda _=False, v=value: self._wizard_set_approval(v))
                arow.addWidget(widget)
            arow.addStretch(1)
            pl.addLayout(arow)
            layout.addWidget(panel)
            self._sync_wizard_approval()
        self.lost_box = QFrame()
        self.lost_box.setObjectName("acPanel")
        ll = QVBoxLayout(self.lost_box)
        self.lost_label = _label(CODEX_LOST_NOTE + ". 앱이 실행 중일 때 설정 파일을 다시 쓰면 이런 일이 생깁니다. "
                                 "앱을 완전히 닫은 뒤 다시 등록하거나, 앱 설정 화면에서 직접 추가하세요.", "acWarn")
        ll.addWidget(self.lost_label)
        lrow = QHBoxLayout()
        self.lost_retry = button("ChatGPT 앱 종료 후 다시 등록", self._codex_lost_retry, True)
        self.lost_retry.setObjectName("lostRetry")
        self.lost_manual = button("직접 등록 안내", self._codex_lost_manual)
        self.lost_manual.setObjectName("lostManual")
        lrow.addWidget(self.lost_retry)
        lrow.addStretch(1)
        lrow.addWidget(self.lost_manual)
        ll.addLayout(lrow)
        self.lost_box.hide()
        layout.addWidget(self.lost_box)
        self.guide_box = QFrame()
        self.guide_box.setObjectName("acPanel")
        self.guide_layout = QVBoxLayout(self.guide_box)
        self.guide_layout.setSpacing(6)
        self.guide_box.hide()
        layout.addWidget(self.guide_box)
        row = QHBoxLayout()
        row.addStretch(1)
        self.registered_button = button("등록했어요", self._manual_registered, True)
        self.registered_button.setObjectName("registeredButton")
        self.registered_button.hide()
        row.addWidget(self.registered_button)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def _sync_wizard_approval(self) -> None:
        if self.target != CODEX:
            return
        current = self._approval()
        for value, widget, text in (("approve", self.wiz_approve, APPROVE_TEXT), ("prompt", self.wiz_prompt, PROMPT_TEXT)):
            widget.setChecked(value == current)
            widget.setText(("✓ " if value == current else "") + text)
            _set_prop(widget, "primary", value == current)

    def _wizard_set_approval(self, value: str) -> None:
        _set_approval(self.store, value)
        self._sync_wizard_approval()

    def _enter_register(self, from_verify: bool = False) -> None:
        self.poll_timer.stop()
        self.guide_box.hide()
        self.lost_box.hide()
        self.registered_button.hide()
        det = self.detection
        if not from_verify:
            self._register_cursor = 0
            for row in self.register_rows:
                row.set_state("pending")
            if self.target == CLAUDE and det is not None:
                if det.policy.json_blocked:
                    self.register_rows[0].set_state("failed", "회사 정책으로 막혀 있습니다")
                    self._register_cursor = 1
                if det.policy.mcpb_blocked:
                    self.register_rows[1].set_state("failed", "회사 정책으로 막혀 있습니다")
                    if self._register_cursor == 1:
                        self._register_cursor = 2
        running = bool(self.target == CLAUDE and det is not None and det.claude_desktop.running)
        if self.target == CLAUDE:
            self.register_specs[0]["button"] = "다시 시작하고 연결" if running else "연결하기"
            self.register_rows[0].button_label = self.register_specs[0]["button"]
            self.register_hint.setText("Claude를 다시 시작해야 연결됩니다. [다시 시작하고 연결]을 누르면 Claude를 닫았다가 다시 엽니다. "
                                       "Claude에서 보내지 않은 메시지는 사라질 수 있으니 먼저 보내거나 저장하세요." if running
                                       else "설정 파일에 연결을 추가하고 Claude를 시작합니다.")
        elif self.target == CODEX:
            if self._codex_running():
                self.register_hint.setText("ChatGPT 앱이 실행 중입니다. 앱은 시작할 때 연결 설정을 읽고, 실행 중에 설정 파일을 다시 쓰기도 합니다. "
                                           "[다시 시작하고 연결]을 누르면 ChatGPT 앱을 닫은 뒤 연결을 등록하고 다시 엽니다. "
                                           "앱에서 보내지 않은 입력은 사라질 수 있으니 먼저 보내거나 저장하세요.")
            else:
                self.register_hint.setText("설정 파일에 연결을 추가합니다. ChatGPT 앱은 시작할 때 연결 설정을 읽으므로, 등록 뒤 앱을 여는 것으로 적용됩니다.")
            for spec, row in list(zip(self.register_specs, self.register_rows))[:2]:
                spec["button"] = "다시 시작하고 연결" if self._codex_running() else ("연결하기" if spec["kind"] == "toml" else "진행")
                row.button_label = spec["button"]
        else:
            self.register_hint.setText("Claude Code에 연결을 등록합니다. (Claude Desktop에는 영향이 없습니다.)")
        self._refresh_register_rows()

    def _refresh_register_rows(self) -> None:
        for i, row in enumerate(self.register_rows):
            if row.state in ("running", "done"):
                continue
            state = "failed" if row.state == "failed" else "pending"
            row.set_state(state, row.reason.text(), primary=(i == self._register_cursor), enabled=not self._register_busy,
                          label=None)

    def _register_failed(self, index: int, reason: str, detail: str = "") -> None:
        self._register_busy = False
        self.register_rows[index].set_state("failed", reason, detail=detail)
        self._register_cursor = min(max(self._register_cursor, index + 1), len(self.register_rows) - 1)
        self._say("")
        self.register_hint.setText(f"{self.register_specs[index]['title']} 방법으로는 연결하지 못했습니다. 다음 방법으로 이어서 해 볼게요.")
        self._refresh_register_rows()

    def _register_action(self, index: int) -> None:
        if self._register_busy:
            return
        kind = self.register_specs[index]["kind"]
        self.guide_box.hide()
        self.registered_button.hide()
        if kind == "json":
            self._claude_json_begin(index)
        elif kind in ("toml", "command") and self.target == CODEX:
            self._codex_begin(index, kind)
        elif kind in ("toml", "command", "cli"):
            self._register_call(index, kind)
        elif kind == "mcpb":
            self._register_mcpb(index)
        elif kind == "values":
            self._show_values(index)
        else:
            self._show_manual(index)

    # automatic registration
    def _register_call(self, index: int, method: str) -> None:
        self._register_busy = True
        self.register_rows[index].set_state("running")
        self._refresh_register_rows()
        self._say("연결을 등록하는 중…")
        approval = self._approval()
        self._run(lambda: self.backend.register(self.target, method, approval),
                  lambda result, error: self._on_registered(index, result, error))

    def _on_registered(self, index: int, result: Any, error: BaseException | None) -> None:
        self._register_busy = False
        self._say("")
        if error is not None or result is None:
            self._log(f"register_{self.register_specs[index]['kind']}", False, f"{type(error).__name__}" if error else "no result")
            self._register_failed(index, "예상하지 못한 문제가 생겼습니다", f"{type(error).__name__}: {error}" if error else "")
        elif not result.ok:
            shown = result.detail if result.detail and result.detail != result.message_ko else ""
            self._register_failed(index, result.message_ko or "등록하지 못했습니다", shown)
        else:
            self._changed = True
            self.register_rows[index].set_state("done")
            self.done_steps.add(STEP_REGISTER)
            self._register_cursor = index
            self.connection_changed.emit()
            self._register_finished(result)

    def _register_finished(self, result: Any) -> None:
        if self.target == CODEX and self._codex_quit_by_us:
            self._codex_quit_by_us = False
            self._app_fresh = True  # relaunched below, after the entry was written
            index = self._register_cursor

            def relaunched(ok, err):
                if self.detection is not None:
                    self.detection.codex.running = bool(ok)
                self._say("ChatGPT 앱이 시작되는 동안 연결 설정을 확인하는 중…")
                self._later(lambda: self._check_codex_entry(index, to_verify=True))
            self._say("ChatGPT 앱을 다시 여는 중…")
            self._run(lambda: self.backend.launch(CODEX), relaunched)
            return
        if self.target != CLAUDE:
            self._goto(STEP_VERIFY)
            return
        self._app_fresh = True  # Claude is started (again) right after the entry was written
        index = self._register_cursor
        wrote_json = self.register_specs[index]["kind"] == "json"
        self._run(lambda: self.backend.launch(CLAUDE), lambda ok, err: self._after_launch(index, wrote_json))

    def _after_launch(self, index: int, wrote_json: bool) -> None:
        """Claude Desktop rewrites its own config while starting: look again before trusting what we wrote."""
        if not wrote_json:
            self._goto(STEP_VERIFY)
            return
        self._say("Claude가 시작되는 동안 연결 설정을 확인하는 중…")
        if self.entry_check_ms <= 0:
            self._check_entry(index)
        else:
            QTimer.singleShot(self.entry_check_ms, lambda: self._check_entry(index) if self._alive else None)

    def _check_entry(self, index: int) -> None:
        self._run(self.backend.claude_entry_present, lambda present, err: self._after_entry_check(index, present, err))

    def _after_entry_check(self, index: int, present: Any, error: BaseException | None) -> None:
        self._say("")
        if error is None and present is False:  # unreadable (None) is not proof of a lost entry
            self._log("entry_check", False, "entry missing after relaunch")
            self.done_steps.discard(STEP_REGISTER)
            self._register_failed(index, "Claude가 시작하면서 연결 설정을 지웠습니다")
            return
        self._log("entry_check", True, "")
        self._goto(STEP_VERIFY)

    # ChatGPT (Codex) app: it reads config.toml when it starts and may rewrite the file while it runs or when it closes, so a
    # running app is closed first (graceful <= 3 s, else force), the entry is written, the app is started again and the
    # file is read again 5 s later (and once more at the verify timeout) to see whether our entry survived.
    def _codex_running(self) -> bool:
        return bool(self.target == CODEX and self.detection is not None and self.detection.codex.running)

    def _later(self, fn: Callable[[], None]) -> None:
        if self.entry_check_ms <= 0:
            fn()
        else:
            QTimer.singleShot(self.entry_check_ms, lambda: fn() if self._alive else None)

    def _codex_begin(self, index: int, method: str, *, force_quit: bool = False) -> None:
        if not (force_quit or self._codex_running()):
            self._register_call(index, method)
            return
        self._register_busy = True
        self.register_rows[index].set_state("running")
        self._refresh_register_rows()
        self._say("ChatGPT 앱을 종료하는 중…")
        self._log("quit_codex", None, "graceful then force (confirmed by the restart button)")

        def quit_app() -> str | None:
            if self.backend.quit_codex(False):
                return "graceful"
            return "force" if self.backend.quit_codex(True) else None

        def after(how, err):
            self._register_busy = False
            if err is None and how:
                self._log("quit_codex", True, str(how))
                self._codex_quit_by_us = True
                if self.detection is not None:
                    self.detection.codex.running = False
                self._register_call(index, method)
            else:
                self._log("quit_codex", False, "still running")
                self._register_failed(index, "ChatGPT 앱을 종료하지 못했습니다. 앱을 직접 완전히 종료한 뒤 다시 시도하거나 다음 방법을 쓰세요")
        self._run(quit_app, after)

    def _check_codex_entry(self, index: int, *, to_verify: bool = False) -> None:
        def done(present, err):
            self._say("")
            if err is None and present is False:  # unreadable (None) is not proof of a lost entry
                self._codex_lost(index, "entry missing after launch")
            elif to_verify:
                self._log("codex_entry_check", True, "")
                self._goto(STEP_VERIFY)
        self._run(self.backend.codex_entry_present, done)

    def _codex_lost(self, index: int, why: str) -> None:
        """Our entry is gone from config.toml: say so and offer the restart-and-register or the manual route."""
        self._log("codex_entry_check", False, why)
        self.done_steps.discard(STEP_REGISTER)
        self._register_cursor = min(index, len(self.register_rows) - 1)
        self.register_rows[self._register_cursor].set_state("failed", CODEX_LOST_NOTE)
        self._goto(STEP_REGISTER, from_verify=True)
        self.register_hint.setText(CODEX_LOST_NOTE + ".")
        self.lost_box.show()

    def _codex_lost_retry(self) -> None:
        if self._register_busy:
            return
        self.lost_box.hide()
        self._codex_begin(0, "toml", force_quit=True)

    def _codex_lost_manual(self) -> None:
        self.lost_box.hide()
        self._show_values(min(2, len(self.register_rows) - 1))

    def _recheck_codex_entry(self) -> None:
        """Re-read config.toml (after the app was started by the test link, and at the verify timeout)."""
        if self.target != CODEX or self.step != STEP_VERIFY:
            return

        def done(present, err):
            if err is None and present is False and self.step == STEP_VERIFY:
                self._codex_lost(self._register_cursor, "entry missing during verify")
        self._run(self.backend.codex_entry_present, done)

    # Claude Desktop JSON: one confirmation ([다시 시작하고 연결]) -> quit (graceful <= 3 s, else force, wait <= 15 s)
    # -> write -> relaunch -> look at the config again -> verify
    def _claude_json_begin(self, index: int) -> None:
        self._json_index = index
        det = self.detection
        running = bool(det is not None and det.claude_desktop.running)
        if not running:
            self._claude_json_write(index)
            return
        self._register_busy = True
        self.register_rows[index].set_state("running")
        self._refresh_register_rows()
        self._say("Claude를 종료하는 중…")
        self._log("quit_claude", None, "graceful then force (confirmed by the restart button)")

        def quit_claude() -> str | None:
            # Claude usually only hides to the tray on a plain close, so a failed graceful close is not asked about again.
            if self.backend.quit_claude(False):
                return "graceful"
            return "force" if self.backend.quit_claude(True) else None
        self._run(quit_claude, lambda how, err: self._after_quit(index, how, err))

    def _after_quit(self, index: int, how: Any, error: BaseException | None) -> None:
        self._register_busy = False
        if error is None and how:
            self._log("quit_claude", True, str(how))
            self._quit_by_us = True
            self._claude_json_write(index)
        else:
            self._log("quit_claude", False, "still running")
            self._register_failed(index, "Claude를 종료하지 못했습니다. Claude를 직접 종료한 뒤 다시 시도하거나 다음 방법을 쓰세요")

    def _claude_json_write(self, index: int) -> None:
        self._register_call(index, "json")

    # manual routes
    def _register_mcpb(self, index: int) -> None:
        self._register_busy = True
        self.register_rows[index].set_state("running")
        self._refresh_register_rows()
        self._say("확장 파일을 만드는 중…")

        def done(path, error):
            self._register_busy = False
            self._say("")
            if error is not None or path is None:
                self._log("mcpb", False, type(error).__name__ if error else "none")
                self._register_failed(index, "확장 파일을 만들지 못했습니다")
                return
            self._log("mcpb", True, str(path))
            self.register_rows[index].set_state("opened", primary=True)
            self.backend.open_folder(Path(path).parent)
            self._show_guide("확장 파일을 만들었습니다",
                             "Claude에서 설정 > 데스크톱 앱 > 확장 프로그램 관리 > 고급 설정 > 확장 설치… 를 눌러 아래 파일을 고르세요.",
                             values={"파일": str(path)}, folder=str(Path(path).parent))
            self._refresh_register_rows()
        self._run(self.backend.build_mcpb, done)

    def _show_values(self, index: int) -> None:
        guide = self.backend.manual(self.target, self._approval())
        self.register_rows[index].set_state("opened", primary=True)
        opened = self.backend.open_url(reg.CODEX_SETTINGS_URL) if self.target == CODEX else False
        intro = "ChatGPT 앱 설정에서 연결을 직접 추가하는 방법입니다. 아래 값을 복사해 넣으세요."
        if opened:
            intro = "ChatGPT 앱의 설정 화면을 열었습니다. 아래 값을 복사해 넣으세요."
        self._show_guide("앱 설정 화면에서 직접 추가", intro, values=guide.values, folder=None, detail=CODEX_SETTINGS_PATH_NOTE)
        self._log("manual_values", True, f"settings link {'opened' if opened else 'not opened'}")
        self._refresh_register_rows()

    def _show_manual(self, index: int) -> None:
        guide = self.backend.manual(self.target, self._approval())
        self.register_rows[index].set_state("opened", primary=True)
        self._show_guide("직접 편집", guide.message_ko, text=guide.text, values=None, folder=guide.folder or None,
                         detail=CODEX_SETTINGS_PATH_NOTE if self.target == CODEX else None)
        self._log("manual_text", True, "")
        self._refresh_register_rows()

    def _show_guide(self, title: str, intro: str, *, text: str | None = None, values: dict[str, str] | None = None,
                    folder: str | None = None, detail: str | None = None) -> None:
        _clear_layout(self.guide_layout)
        self.guide_layout.addWidget(_label(title, "acTitle"))
        self.guide_layout.addWidget(_label(intro, "acMuted"))
        if detail:
            more = QPushButton("자세히")
            more.setObjectName("acLink")
            more.setCheckable(True)
            body = _label(detail, "acMuted")
            body.hide()
            more.toggled.connect(lambda on, b=body, m=more: (b.setVisible(on), m.setText("자세히 접기" if on else "자세히")))
            self.guide_layout.addWidget(more, 0, Qt.AlignLeft)
            self.guide_layout.addWidget(body)
        for key, value in (values or {}).items():
            row = QHBoxLayout()
            row.addWidget(_label(key, "acMuted", wrap=False))
            shown = _label(value)
            shown.setTextInteractionFlags(Qt.TextSelectableByMouse)
            row.addWidget(shown, 1)
            row.addWidget(copy_button(value))
            self.guide_layout.addLayout(row)
        if text:
            box = QPlainTextEdit(text)
            box.setObjectName("acCode")
            box.setReadOnly(True)
            lines = text.count("\n") + 1
            box.setFixedHeight(16 + 17 * lines)  # fits its text: the page's own scroll bar is the only one
            box.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.guide_layout.addWidget(box)
            row = QHBoxLayout()
            row.addWidget(copy_button(text, "전체 복사"))
            row.addStretch(1)
            if folder:
                row.addWidget(button("폴더 열기", lambda: self.backend.open_folder(folder)))
            self.guide_layout.addLayout(row)
        elif folder:
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(button("폴더 열기", lambda: self.backend.open_folder(folder)))
            self.guide_layout.addLayout(row)
        self.guide_box.show()
        self.registered_button.show()

    def _manual_registered(self) -> None:
        self._log("manual_registered", True, "user confirmed")
        self._changed = True
        self.done_steps.add(STEP_REGISTER)
        self.connection_changed.emit()
        self._goto(STEP_VERIFY)

    # --- verify
    def _build_verify(self) -> QWidget:
        page, layout = self._page()
        self.verify_hint = _label("", "acHint")
        layout.addWidget(self.verify_hint)
        self.self_row = _AltRow(0, "업무 비서 자체 점검", "AI 앱 없이 업무 비서만 따로 실행해 정상인지 확인합니다.", "다시 점검")
        self.self_row.clicked.connect(lambda _i: self._run_self_check())
        layout.addWidget(self.self_row)
        self.self_detail = _label("", "acMuted")
        self.self_detail.hide()
        layout.addWidget(self.self_detail)
        self.ai_row = _AltRow(1, f"{SHORT_TITLES[self.target]}에서 시험 대화 보내기", "", "시험 대화 열기")
        self.ai_row.clicked.connect(lambda _i: self.open_test_chat())
        layout.addWidget(self.ai_row)
        self.wait_label = _label("", "acMuted")
        layout.addWidget(self.wait_label)
        self.timeout_box = QFrame()
        self.timeout_box.setObjectName("acPanel")
        tl = QVBoxLayout(self.timeout_box)
        tl.addWidget(_label("3분이 지나도 도구 사용 기록이 없습니다. 아래를 확인해 보세요.", "acWarn"))
        for line in CHECKLIST:
            tl.addWidget(_label("□ " + line))
        trow = QHBoxLayout()
        self.wait_more = button("계속 기다리기", self._wait_again)
        self.wait_more.setObjectName("waitMore")
        self.other_method = button("다른 등록 방법 보기", self._back_to_register, True)
        self.other_method.setObjectName("otherMethod")
        trow.addWidget(self.wait_more)
        trow.addStretch(1)
        trow.addWidget(self.other_method)
        tl.addLayout(trow)
        self.timeout_box.hide()
        layout.addWidget(self.timeout_box)
        layout.addStretch(1)
        return page

    def _enter_verify(self) -> None:
        self.poll_timer.stop()
        self.timeout_box.hide()
        self.ai_row.set_state("pending", primary=False, enabled=False)
        hint = "먼저 업무 비서 쪽을 점검하고, 이어서 AI 앱에서 시험 대화를 보냅니다."
        self.verify_hint.setText(hint)
        self._restart_hint(hint)
        self.ai_row.sub.setText(("열린 Claude 창에서 전송만 누르세요. 도구 사용 허용 창이 뜨면 \"항상 허용\"을 고르세요." if self.target != CODEX
                                 else "ChatGPT 앱의 Codex 화면에 시험 문장이 들어간 채로 열립니다. 전송을 누르고, 도구 승인 창이 뜨면 허용하세요. "
                                      + CODEX_MODE_NOTE))
        self.ai_row.sub.show()
        self.ai_row.button_label = "시험 대화 열기" if self.target != CODEX else "Codex에서 시험 문장 열기"
        self._run_self_check()

    def _restart_hint(self, base: str) -> None:
        """Say "restart the AI app" only when the app runs and our entry is newer than its start (it has not read it yet).

        Same rule at the first connection and at a reopen: an app we restarted ourselves, or that is not running, needs nothing.
        """
        hint = RESTART_HINTS.get(self.target)
        if hint is None or self._app_fresh or self.detection is None or not self._status().running:
            return
        running = self._status().running

        def done(needed, error):
            if self.step == STEP_VERIFY and (needed or error is not None):  # unknown: safer to say it
                self.verify_hint.setText(base + " " + hint)
        self._run(lambda: self.backend.restart_needed(self.target, running), done)

    def _run_self_check(self) -> None:
        self.verify_timer.stop()
        self._self_ok = False
        self.self_row.set_state("running")
        self.self_detail.hide()
        self._previous_last_client = self._raw_last_client()
        self._log("self_check", None, "start")
        self._run(self.backend.self_check, self._on_self_check)

    def _raw_last_client(self) -> str | None:
        try:
            return self.store.get_setting(LAST_CLIENT_SETTING)
        except Exception:  # noqa: BLE001
            return None

    def _on_self_check(self, result: Any, error: BaseException | None) -> None:
        restore_last_client(self.store, self._previous_last_client)
        if error is not None or result is None:
            result = SelfCheck(False, "protocol", f"점검하지 못했습니다 ({type(error).__name__ if error else '알 수 없음'})")
        self._log("self_check", result.ok, f"{result.reason} {result.message_ko}")
        if result.ok:
            self._self_ok = True
            self.self_row.set_state("done")
            self.self_detail.setText(result.message_ko)
            self.self_detail.show()
            self.ai_row.set_state("current", primary=True, enabled=True)
            self.ai_row.button.setText(self.ai_row.button_label)
            self._start_wait()
        else:
            self.self_row.set_state("failed", result.message_ko, enabled=True, primary=True)
            self.wait_label.setText("업무 비서 쪽 문제를 먼저 해결해야 합니다. 해결한 뒤 [다시 점검]을 누르세요.")

    def _start_wait(self) -> None:
        self._wait_t0 = self._clock()
        self._server_loaded = False
        self.timeout_box.hide()
        self._update_wait_label(0.0)
        self.verify_timer.start()

    def _wait_again(self) -> None:
        self._start_wait()

    def _update_wait_label(self, elapsed: float) -> None:
        total = int(self.verify_timeout_s)
        e = int(elapsed)
        self.wait_label.setText(f"기다리는 중 · {e // 60}:{e % 60:02d} / {total // 60}:{total % 60:02d} — "
                                "시간이 지나도 응답이 없으면 원인 점검표와 다른 연결 방법을 보여 드립니다.")

    def open_test_chat(self) -> None:
        if self.target == CODEX:
            copy_to_clipboard(VERIFY_SENTENCE)  # fallback when the link does not fill the Codex screen
            url = codex_new_thread_url(VERIFY_SENTENCE)
            ok = self.backend.open_url(url)
            self._log("test_sentence", ok, "codex://new?prompt (also copied)")
            if ok:
                self._say(CODEX_TEST_NOTE)
                if self.detection is not None:
                    self.detection.codex.running = True
                self._later(self._recheck_codex_entry)
            else:
                self._run(lambda: self.backend.launch(CODEX), lambda ok2, err: None)
                self._say("Codex 화면을 바로 열지 못했습니다. 시험 문장을 복사했으니 ChatGPT 앱의 Codex 화면에 붙여 넣고 전송하세요. " + CODEX_MODE_NOTE)
        else:
            url = verify_chat_url()
            ok = self.backend.open_url(url)
            self._log("test_chat", ok, "claude://")
            self._say("Claude에서 시험 대화를 열었습니다. 전송만 누르세요." if ok else "Claude를 열지 못했습니다. 앱을 직접 열어 위 문장을 보내 보세요.")

    def _since_start(self, last: LastClient | None) -> LastClient | None:
        """``last`` if it belongs to this wizard's AI and is newer than the wizard start (aware UTC datetimes, never strings)."""
        if last is None or last.at is None:
            return None
        family = CLAUDE if self.target == CLAUDE_CODE else self.target
        if last.family != family:
            return None
        return last if aware_utc(last.at) >= aware_utc(self.started_at).replace(microsecond=0) else None

    def matching_tool_call(self) -> LastClient | None:
        """The AI's last tool call if it happened after the wizard started: the only thing that completes the verify step."""
        return self._since_start(read_last_tool_call(self.store))

    def matching_client(self) -> LastClient | None:
        """The AI's last initialize after the wizard started: the app loaded the server (intermediate state, not a success)."""
        return self._since_start(read_last_client(self.store))

    def tick_verify(self) -> None:
        """One 2-second poll: success, still waiting, or the 3-minute timeout."""
        if self.step != STEP_VERIFY or self._wait_t0 is None or self._verified:
            return
        if self.matching_tool_call() is not None:
            self._verify_success()
            return
        if not self._server_loaded and self.matching_client() is not None:
            self._server_loaded = True  # the app connected (initialize) but has not used a tool yet
            self._log("verify", None, "initialize seen, no tool call yet")
        if self.target == CLAUDE and not self._server_loaded and self._log_connected():
            self._server_loaded = True  # Claude Desktop's own log: it started our server (no tool call yet)
            self._log("verify", None, "claude log: server started")
        elapsed = self._clock() - self._wait_t0
        if elapsed >= self.verify_timeout_s:
            self.verify_timer.stop()
            text = "3분 동안 기다렸지만 AI 앱이 업무 비서 도구를 사용한 기록이 없습니다."
            if self._server_loaded:
                text += " 앱이 업무 비서를 불러오기는 했습니다. "
                text += ("시험 문장을 ChatGPT 앱의 Codex 화면에서 전송했는지 확인하세요. " + CODEX_MODE_NOTE if self.target == CODEX
                         else "시험 문장을 전송했는지 확인하세요.")
            self.wait_label.setText(text)
            self.timeout_box.show()
            self._log("verify_timeout", False, "no last_tool_call within timeout" + (" (initialize seen)" if self._server_loaded else ""))
            self._recheck_codex_entry()
            return
        self._update_wait_label(elapsed)
        if self._server_loaded:
            self.wait_label.setText(loaded_note(self.target))

    def _log_connected(self) -> bool:
        try:
            return bool(self.backend.claude_log_connected(self.started_at))
        except Exception:  # noqa: BLE001 - an extra hint must never break the wait
            return False

    def _verify_success(self) -> None:
        self._verified = True
        self.verify_timer.stop()
        self.done_steps.add(STEP_VERIFY)
        self._log("verify", True, "last_tool_call seen")
        self.verified.emit(self.target)
        self.connection_changed.emit()
        self._goto(STEP_USAGE)

    def _back_to_register(self) -> None:
        self.verify_timer.stop()
        self.timeout_box.hide()
        cursor = min(self._register_cursor + 1, len(self.register_rows) - 1)
        self.register_rows[self._register_cursor].set_state("failed", "연결 확인이 되지 않았습니다")
        self._register_cursor = cursor
        self._goto(STEP_REGISTER, from_verify=True)

    # --- usage
    def _build_usage(self) -> QWidget:
        page, layout = self._page()
        layout.addWidget(_label("연결됐습니다." + (" " + CODEX_MODE_NOTE if self.target == CODEX else ""), "acHint"))
        self.usage_buttons = []
        self.usage_open_buttons = []
        heading = ("ChatGPT 앱의 Codex 화면에서 이렇게 말해 보세요" if self.target == CODEX else EXAMPLES_HEADING)
        layout.addWidget(_label(heading, "acTitle", wrap=False))
        layout.addWidget(example_block(
            self.usage_buttons, open_buttons=self.usage_open_buttons,
            open_example=((lambda text: self.backend.open_url(codex_new_thread_url(text))) if self.target == CODEX else None)))
        row = QHBoxLayout()
        row.addStretch(1)
        self.finish_button = button("완료", self.accept, True)
        self.finish_button.setObjectName("finishButton")
        row.addWidget(self.finish_button)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    # --- connected summary (a reopen after a tool call was recorded)
    def _build_connected(self) -> QWidget:
        page, layout = self._page()
        self.connected_hint = _label("", "acHint")
        layout.addWidget(self.connected_hint)
        self.connected_detail = _label("", "acMuted")
        layout.addWidget(self.connected_detail)
        row = QHBoxLayout()
        self.retest_button = button("시험 다시 하기", self._retest)
        self.retest_button.setObjectName("retestButton")
        self.show_usage_button = button("사용법 보기", lambda: self._goto(STEP_USAGE))
        self.show_usage_button.setObjectName("showUsageButton")
        self.connected_close = button("닫기", self.accept, True)
        self.connected_close.setObjectName("connectedClose")
        row.addWidget(self.retest_button)
        row.addWidget(self.show_usage_button)
        row.addStretch(1)
        row.addWidget(self.connected_close)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def _last_tool_call(self) -> LastClient | None:
        last = read_last_tool_call(self.store)
        family = CLAUDE if self.target == CLAUDE_CODE else self.target
        return last if last is not None and last.family == family else None

    def _is_connected(self) -> bool:
        """Registered with the current exe, the file exists, and this AI has used a tool before: nothing left to do."""
        st = self._status()
        return bool(st.registered and not st.stale and not st.missing and self._last_tool_call() is not None)

    def _enter_connected(self) -> None:
        last = self._last_tool_call()
        when = format_last_used(last.at, self._now()) if last is not None and last.at else ""
        self.connected_hint.setText(f"{SHORT_TITLES[self.target]}에 연결되어 있습니다." + (f" 마지막 사용 {when}" if when else ""))
        self.connected_detail.setText("연결을 다시 확인하려면 [시험 다시 하기], AI 앱에서 말하는 방법은 [사용법 보기]를 누르세요. "
                                      "이 창을 여는 것만으로 설정이 바뀌거나 앱이 다시 시작되지는 않습니다.")

    def _retest(self) -> None:
        """A new check on request: needs a NEW tool call after now, exactly like the first connection."""
        self.started_at = self._now()
        self._verified = False
        self._server_loaded = False
        self.done_steps.discard(STEP_VERIFY)
        self._goto(STEP_VERIFY)

    # ------------------------------------------------------------------ flow
    def start(self) -> None:
        """Detect (unless a detection was passed in), then jump to the first step that is not satisfied yet."""
        self._log("open", None, "start")
        if self.detection is not None:
            self._begin()
            return
        self.stack.setCurrentIndex(_PAGE_LOADING)

        def done(det, error):
            if det is None:
                self.loading_label.setText(f"AI 앱 상태를 확인하지 못했습니다 ({type(error).__name__ if error else '알 수 없음'}). 문제 보고를 복사해 알려 주세요.")
                return
            self.detection = det
            self._begin()
        self._run(self.backend.detect, done)

    def _begin(self) -> None:
        det = self.detection
        assert det is not None
        if self.target != CLAUDE_CODE and self._status().blocked:
            self.stepbar.hide()
            self.policy_label.setText(POLICY_MESSAGE)
            self.stack.setCurrentIndex(_PAGE_POLICY)
            self._log("blocked", False, "policy")
            return
        first = self._first_open_step()
        if self._start_step is not None:
            self._goto(self._start_step)
        elif first == STEP_VERIFY and self._is_connected():
            self._goto(STEP_CONNECTED)
        else:
            self._goto(first)

    def _first_open_step(self, start: int = STEP_INSTALL) -> int:
        st = self._status()
        for step in range(STEP_INSTALL, STEP_REGISTER + 1):
            if self.target == CLAUDE_CODE and step < STEP_REGISTER:
                satisfied = True
            elif step == STEP_INSTALL:
                satisfied = st.installed
            elif step == STEP_LOGIN:
                satisfied = bool(st.logged_in) or st.registered
            else:
                satisfied = st.registered and not st.stale and not st.missing
            if satisfied:
                self.done_steps.add(step)
            elif step >= start:
                return step
        return STEP_VERIFY

    def _goto(self, step: int, **kwargs: Any) -> None:
        self.step = step
        self.poll_timer.stop()
        if step != STEP_VERIFY:
            self.verify_timer.stop()
        self.stack.setCurrentIndex(self._page_index(step))
        self.later_button.setVisible(step != STEP_CONNECTED)  # the summary has its own [닫기]
        for i, label in enumerate(self.step_labels):
            state = "cur" if i == step else ("done" if i in self.done_steps or i < step or step == STEP_CONNECTED else "todo")
            _set_prop(label, "state", state)
            label.setText(STEP_NAMES[i] + (" ✓" if state == "done" else ""))
        self._say("")
        self._log(f"step_{step}", None, "enter")
        if step == STEP_INSTALL:
            self._enter_install()
        elif step == STEP_LOGIN:
            self._enter_login()
        elif step == STEP_REGISTER:
            self._enter_register(**kwargs)
        elif step == STEP_VERIFY:
            self._enter_verify()
        elif step == STEP_CONNECTED:
            self._enter_connected()

    # --- background polling (an install or login done outside the dialog)
    def _poll(self) -> None:
        if not self._alive or self._busy_detect or self._install_busy or self._register_busy:
            return
        self._busy_detect = True

        def done(det, error):
            self._busy_detect = False
            if det is None:
                return
            self.detection = det
            st = self._status()
            if self.step == STEP_INSTALL and st.installed and not self._install_busy:
                self._log("poll", True, "installed")
                self._advance_after_install()
            elif self.step == STEP_LOGIN and self.target == CODEX and st.logged_in:
                self._login_done(manual=False)
        self._run(self.backend.detect, done)

    # --- misc buttons
    def copy_report(self) -> None:
        det = self.detection
        self._log("copy_report", None, "")

        def done(result, error):
            copy_to_clipboard(result if isinstance(result, str) else f"보고서를 만들지 못했습니다 ({type(error).__name__})")
            self._say("문제 보고 내용을 복사했습니다. 지원 요청에 붙여 넣으세요.")
        self._run(lambda: self.backend.report(det, self.store), done)

    def done(self, result: int) -> None:  # noqa: A003 - Qt override: runs for accept, reject and close
        self._alive = False  # a running install is not cancelled here: it is shared (InstallJob) and [설치 취소] stops it
        self.poll_timer.stop()
        self.verify_timer.stop()
        if self._changed:
            self.connection_changed.emit()
        self._log("close", None, f"step={self.step} result={result}")
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._alive = False
        self.poll_timer.stop()
        self.verify_timer.stop()
        super().closeEvent(event)


def verify_chat_url(sentence: str = VERIFY_SENTENCE) -> str:
    return "claude://claude.ai/new?q=" + quote(sentence, safe="")


# ==================================================================================================================
# snapshots for review
# ==================================================================================================================
def render_snapshots(out_dir: str | os.PathLike, widths: tuple[int, ...] = (0, 760)) -> list[Path]:
    """Build the page and the wizard in representative states with fake backends and save ``widget.grab()`` PNGs."""
    import tempfile

    from .desktop import apply_theme
    from .desktop_store import DesktopStore

    app = QApplication.instance() or QApplication(["agent-connection-snapshots"])
    apply_theme(app)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    now = datetime.now(timezone.utc)

    def settle():
        for _ in range(5):
            app.processEvents()

    def save(widget: QWidget, name: str, width: int) -> None:
        widget.resize(width or widget.width() or 980, widget.height())
        widget.show()
        settle()
        path = out / (name + (f"-{width}" if width else "") + ".png")
        widget.grab().save(str(path))
        saved.append(path)
        widget.hide()

    with tempfile.TemporaryDirectory() as folder, DesktopStore(Path(folder) / "snap.sqlite") as store:
        installed = dict(installed=True, config_path="x")
        scenes = {
            "page-nothing-installed": make_detection(),
            "page-claude-connected": make_detection(
                claude=dict(installed=True, registered=True, running=False), codex={}),
            "page-policy-blocked": make_detection(claude=dict(installed=True, blocked=True), codex={},
                                                  policy=reg.PolicyStatus(False, False)),
        }
        for name, det in scenes.items():
            store.set_setting(LAST_TOOL_CALL_SETTING, json.dumps({"name": "claude-ai", "version": "1", "tool": "today_briefing",
                                                                  "at": now.isoformat()}) if name == "page-claude-connected" else None)
            for width in widths:
                page = AgentConnectionPage(store, backend=PreviewBackend(det), runner=InlineRunner(), auto_refresh=False)
                page.resize(980, 700)
                page.set_detection(det)
                save(page, name, width)
                page.deleteLater()

        # wizard: reopened after a tool call was recorded (summary), and registered but never used (verify, same texts as the first time)
        store.set_setting(LAST_TOOL_CALL_SETTING, json.dumps({"name": "claude-ai", "version": "1", "tool": "today_briefing",
                                                              "at": now.isoformat()}))
        for width in (0, 760):
            det = make_detection(claude=dict(installed=True, registered=True))
            wizard = AgentSetupWizard(store, CLAUDE, backend=PreviewBackend(det), runner=InlineRunner(), detection=det)
            wizard.resize(680, 420)
            save(wizard, "wizard-connected-summary", width)
            wizard.deleteLater()
        store.set_setting(LAST_TOOL_CALL_SETTING, None)

        # wizard: install step after the winget failure
        backend = PreviewBackend(make_detection())
        backend.install_results = [reg.InstallResult(False, -1978335215, "", message_ko="설치가 실패했습니다")]
        for width in (0, 760):
            backend.calls.clear()
            backend.install_results = [reg.InstallResult(False, -1978335215, "", message_ko="설치가 실패했습니다")]
            wizard = AgentSetupWizard(store, CLAUDE, backend=backend, runner=InlineRunner(), detection=make_detection())
            wizard.resize(680, 640)
            save(wizard, "wizard-install-winget-failed", width)
            wizard.deleteLater()

        # wizard: verify step waiting
        for width in (0, 760):
            det = make_detection(claude=dict(installed=True, registered=True, running=True))
            ticks = iter(range(10_000))
            wizard = AgentSetupWizard(store, CLAUDE, backend=PreviewBackend(det), runner=InlineRunner(), detection=det,
                                      clock=lambda: 42.0)
            wizard._wait_t0 = 0.0
            wizard._update_wait_label(42.0)
            wizard.resize(680, 640)
            save(wizard, "wizard-verify-waiting", width)
            wizard.deleteLater()

        # wizard: Codex registration, manual fallbacks open; verify step after the 3 minutes
        for width in (0, 760):
            det = make_detection(codex=dict(installed=True, logged_in=True))
            wizard = AgentSetupWizard(store, CODEX, backend=PreviewBackend(det), runner=InlineRunner(), detection=det)
            wizard.register_rows[0].set_state("failed", "설정 파일을 읽을 수 없습니다")
            wizard.register_rows[1].set_state("failed", "ChatGPT 앱의 자동 등록이 끝나지 않았습니다", detail="종료 코드 1")
            wizard._register_cursor = 2
            wizard._register_action(3)
            wizard._refresh_register_rows()
            wizard.resize(680, 760)
            save(wizard, "wizard-register-codex-manual", width)
            wizard.deleteLater()
            det = make_detection(claude=dict(installed=True, registered=True))
            wizard = AgentSetupWizard(store, CLAUDE, backend=PreviewBackend(det), runner=InlineRunner(), detection=det,
                                      clock=lambda: 500.0)
            wizard._wait_t0 = 0.0
            wizard.tick_verify()
            wizard.resize(680, 700)
            save(wizard, "wizard-verify-timeout", width)
            wizard.deleteLater()
    return saved


if __name__ == "__main__":  # pragma: no cover
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "m3_shots"
    for item in render_snapshots(target):
        print(item)
