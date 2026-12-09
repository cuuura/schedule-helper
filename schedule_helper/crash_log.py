"""Always-on crash diagnostics: native fault dump, Python/Qt error logs and an abnormal-exit marker.

Everything lives in ``%LOCALAPPDATA%\\ScheduleHelper\\logs`` and stays on this PC.  Nothing here may raise, print to
stdout or take focus: the GUI process and the ``--mcp`` server process each write their own files.

GUI:  crash-native.log  errors.log  qt.log  session.json  abnormal.json
MCP:  mcp-crash-native.log  mcp-errors.log
Each log is capped at 1 MB with one ``.1`` backup.  String literals longer than 40 characters are redacted so task text
never reaches a log or the copied report.
"""
from __future__ import annotations

import atexit
import faulthandler
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

MAX_BYTES = 1024 * 1024
LITERAL_LIMIT = 40
LINE_LIMIT = 400
ENV_DEBUG = "SCHEDULEHELPER_DEBUG_RAISE"

_lock = threading.RLock()
_state = {"prefix": "", "fault": None, "installed": False, "qt_handler": None, "version": "?", "thread": None}
_qt_seen: dict = {}
_qt_budget = [0.0, 0]  # window start, lines written in it
_LITERAL = re.compile(r"""(?P<q>'|")(?P<body>(?:\\.|(?!(?P=q))[^\\\r\n]){%d,})(?P=q)""" % (LITERAL_LIMIT + 1))


def logs_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path(os.environ.get("USERPROFILE") or Path.home()) / "AppData" / "Local")
    return Path(base) / "ScheduleHelper" / "logs"


def _path(name: str) -> Path:
    return logs_dir() / (_state["prefix"] + name)


def _redact_line(line: str) -> str:
    shorten = lambda m: f"{m['q']}<{len(m['body'])}자 생략>{m['q']}"  # noqa: E731
    match = re.match(r'(\s*File "[^"]*",)(.*)$', line)
    if match:  # a traceback frame: keep the source path, redact the rest
        return match.group(1) + _LITERAL.sub(shorten, match.group(2))
    return _LITERAL.sub(shorten, line)


def redact(text: str) -> str:
    """Long quoted literals -> placeholder, home folder -> %USERPROFILE%, very long lines cut."""
    try:
        text = "\n".join(_redact_line(line) for line in str(text).split("\n"))
        home = os.environ.get("USERPROFILE") or ""
        for raw in {home, home.replace("\\", "/")}:
            if raw:
                text = text.replace(raw, "%USERPROFILE%")
        return "\n".join(line if len(line) <= LINE_LIMIT else line[:LINE_LIMIT] + "…" for line in text.splitlines())
    except Exception:  # noqa: BLE001
        return "(redaction failed)"


def _rotate(path: Path) -> None:
    try:
        if path.exists() and path.stat().st_size > MAX_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass


def append(name: str, text: str) -> None:
    """Append a redacted entry to a log file in the logs folder.  Never raises."""
    try:
        with _lock:
            path = _path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            _rotate(path)
            with open(path, "a", encoding="utf-8", errors="replace") as handle:
                handle.write(redact(text).rstrip("\n") + "\n")
    except Exception:  # noqa: BLE001
        pass


def _header(kind: str) -> str:
    return f"[{datetime.now().isoformat(timespec='seconds')}] {kind} v{_state['version']} pid={os.getpid()} thread={threading.current_thread().name}"


def log_exception(kind: str, exc_type, exc, tb) -> None:
    try:
        body = "".join(traceback.format_exception(exc_type, exc, tb))
    except Exception:  # noqa: BLE001
        body = f"{getattr(exc_type, '__name__', exc_type)}: (traceback unavailable)\n"
    append("errors.log", _header(kind) + "\n" + body)


# -- hooks ------------------------------------------------------------------------------------------------------
def _excepthook(exc_type, exc, tb):
    try:
        if exc_type is not None and issubclass(exc_type, KeyboardInterrupt):
            return
        log_exception("excepthook", exc_type, exc, tb)
    except Exception:  # noqa: BLE001
        pass


def _threading_hook(args):
    try:
        if args.exc_type is SystemExit:
            return
        name = getattr(args.thread, "name", "?")
        append("errors.log", _header(f"thread-exception[{name}]") + "\n" + "".join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
    except Exception:  # noqa: BLE001
        pass


def _unraisable_hook(unraisable):
    try:
        text = "".join(traceback.format_exception(unraisable.exc_type, unraisable.exc_value, unraisable.exc_traceback))
        append("errors.log", _header("unraisable") + f" {unraisable.err_msg or ''} object={type(unraisable.object).__name__}\n" + text)
    except Exception:  # noqa: BLE001
        pass


def _qt_message(mode, context, message):
    try:
        from PySide6.QtCore import QtMsgType

        if mode in (QtMsgType.QtDebugMsg, QtMsgType.QtInfoMsg):
            return
        now = time.monotonic()
        with _lock:
            if now - _qt_budget[0] > 60:
                _qt_budget[0], _qt_budget[1] = now, 0
            key = (int(mode.value) if hasattr(mode, "value") else int(mode), str(message)[:200])
            count = _qt_seen.get(key, 0) + 1
            if len(_qt_seen) > 500:
                _qt_seen.clear()
            _qt_seen[key] = count
            fatal = mode == QtMsgType.QtFatalMsg
            repeat = count > 1 and (count & (count - 1)) != 0  # log the 1st, 2nd, 4th, 8th ... occurrence only
            if not fatal and (repeat or _qt_budget[1] >= 100):
                return
            _qt_budget[1] += 1
        label = {QtMsgType.QtWarningMsg: "warning", QtMsgType.QtCriticalMsg: "critical", QtMsgType.QtFatalMsg: "FATAL"}.get(mode, "msg")
        where = f" ({os.path.basename(context.file)}:{context.line})" if getattr(context, "file", None) else ""
        suffix = f" [x{count}]" if count > 1 else ""
        append("qt.log", f"[{datetime.now().isoformat(timespec='seconds')}] {label}{suffix}{where} {message}")
    except Exception:  # noqa: BLE001
        pass


def is_installed() -> bool:
    return bool(_state["installed"])


def install(kind: str = "gui", version: str | None = None) -> bool:
    """Open the native-fault log and install the Python hooks.  ``kind`` is ``"gui"`` or ``"mcp"``.  Never raises."""
    try:
        with _lock:
            if _state["installed"]:
                return True
            _state["prefix"] = "mcp-" if kind == "mcp" else ""
            if version is None:
                from . import __version__ as version
            _state["version"] = version
            try:
                path = _path("crash-native.log")
                path.parent.mkdir(parents=True, exist_ok=True)
                _rotate(path)
                handle = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
                handle.write(f"--- {_header('start')} ---\n")
                _state["fault"] = handle  # kept open for the process lifetime: faulthandler writes to its descriptor
                faulthandler.enable(file=handle, all_threads=True)
            except Exception:  # noqa: BLE001
                _state["fault"] = None
            sys.excepthook = _excepthook
            threading.excepthook = _threading_hook
            sys.unraisablehook = _unraisable_hook
            _state["installed"] = True
        return True
    except Exception:  # noqa: BLE001
        return False


def install_qt_handler() -> None:
    try:
        from PySide6.QtCore import qInstallMessageHandler

        _state["qt_handler"] = _qt_message
        qInstallMessageHandler(_qt_message)
    except Exception:  # noqa: BLE001
        pass


# -- session marker ---------------------------------------------------------------------------------------------
def _marker() -> Path:
    return logs_dir() / "session.json"


def _write_json(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
    except Exception:  # noqa: BLE001
        pass


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _process_started(pid: int) -> float | None:
    """(alive?) -> creation time as epoch seconds, or None when the process is gone.  Non-Windows: signal 0."""
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return 0.0
        except OSError:
            return None
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            return ticks / 10_000_000 - 11644473600
        return 0.0
    finally:
        kernel.CloseHandle(handle)


def process_alive(pid, started: float | None = None) -> bool:
    try:
        created = _process_started(int(pid))
    except Exception:  # noqa: BLE001
        return False
    if created is None:
        return False
    if started and created and created > float(started) + 5:
        return False  # the pid was reused by a younger process
    return True


def begin_session() -> dict | None:
    """Write session.json "running".  Returns the previous marker when it shows an abnormal exit, else None."""
    previous = _read_json(_marker())
    abnormal = None
    try:
        if previous and previous.get("state") == "running" and not process_alive(previous.get("pid", 0), previous.get("started_epoch")):
            abnormal = previous
            record = {"detected": datetime.now().isoformat(timespec="seconds"), "previous": previous, "events": ""}
            _write_json(logs_dir() / "abnormal.json", record)
            append("errors.log", _header("abnormal-exit") + f" 이전 실행(pid={previous.get('pid')}, v{previous.get('version')}, "
                   f"시작 {previous.get('started')})이 정상 종료 표시 없이 사라졌습니다.")
            threading.Thread(target=_collect_windows_events, args=(record,), name="crash-wer", daemon=True).start()
    except Exception:  # noqa: BLE001
        pass
    _write_json(_marker(), {"pid": os.getpid(), "version": _state["version"], "started": datetime.now().isoformat(timespec="seconds"),
                            "started_epoch": time.time(), "state": "running"})
    atexit.register(end_session)
    return abnormal


def end_session() -> None:
    try:
        data = _read_json(_marker())
        if data and data.get("pid") == os.getpid() and data.get("state") == "running":
            data["state"] = "clean"
            data["ended"] = datetime.now().isoformat(timespec="seconds")
            _write_json(_marker(), data)
    except Exception:  # noqa: BLE001
        pass


def _collect_windows_events(record: dict) -> None:
    """Best effort (<= 2 s): last Application Error events that name ScheduleHelper.exe."""
    try:
        if sys.platform != "win32":
            return
        flags = 0x08000000
        out = subprocess.run(["wevtutil", "qe", "Application", "/q:*[System[Provider[@Name='Application Error']]]", "/c:5", "/rd:true", "/f:text"],
                             capture_output=True, timeout=2, creationflags=flags, stdin=subprocess.DEVNULL)
        text = out.stdout.decode("utf-8", errors="replace")
        blocks = [b for b in re.split(r"(?=^Event\[\d+\]:)", text, flags=re.M) if "ScheduleHelper" in b]
        record["events"] = redact("\n".join(b.strip()[:1500] for b in blocks[:3]))
        _write_json(logs_dir() / "abnormal.json", record)
        if record["events"]:
            append("errors.log", _header("abnormal-exit/windows-event") + "\n" + record["events"])
    except Exception:  # noqa: BLE001
        pass


# -- report -----------------------------------------------------------------------------------------------------
def _tail(path: Path, count: int) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[-count:]
    except OSError:
        return []


def _screen_text() -> str:
    try:
        from PySide6.QtGui import QGuiApplication

        parts = []
        for screen in QGuiApplication.screens():
            size = screen.geometry()
            parts.append(f"{size.width()}x{size.height()} @{screen.logicalDotsPerInch():.0f}dpi x{screen.devicePixelRatio():g}")
        return "; ".join(parts) or "(화면 정보 없음)"
    except Exception:  # noqa: BLE001
        return "(화면 정보 없음)"


def install_type() -> str:
    try:
        if not getattr(sys, "frozen", False):
            return "source (not frozen)"
        from .agent_registration import is_portable_build

        return "portable" if is_portable_build() else "installed"
    except Exception:  # noqa: BLE001
        return "unknown"


def build_report(lines: int = 200) -> str:
    """Text of the "오류 기록 복사" button / the abnormal-exit notice.  Always produces something."""
    out = []
    try:
        import platform
        from . import __version__

        out.append(f"ScheduleHelper 오류 기록 · 앱 {__version__} · {datetime.now().isoformat(timespec='seconds')}")
        out.append(f"Windows {platform.platform()} (build {platform.version()}) · Python {platform.python_version()} · 설치 형태 {install_type()}")
        out.append(f"화면 {_screen_text()}")
        out.append(f"기록 폴더 {logs_dir()}")
        out.append("--- session.json ---")
        out.append(json.dumps(_read_json(_marker()), ensure_ascii=False) if _marker().exists() else "(없음)")
        abnormal = _read_json(logs_dir() / "abnormal.json")
        if abnormal:
            out.append("--- 마지막 비정상 종료 감지 (abnormal.json) ---")
            out.append(json.dumps(abnormal.get("previous"), ensure_ascii=False) + f" · 감지 {abnormal.get('detected')}")
            if abnormal.get("events"):
                out.append(abnormal["events"])
        for name in ("errors.log", "qt.log", "crash-native.log"):
            out.append(f"--- {name} (마지막 {lines}줄) ---")
            out.extend(_tail(logs_dir() / name, lines) or ["(기록 없음)"])
        out.append("--- agent_setup.log (마지막 40줄) ---")
        out.extend(_tail(logs_dir() / "agent_setup.log", 40) or ["(기록 없음)"])
    except Exception as error:  # noqa: BLE001
        out.append(f"보고서 작성 오류: {type(error).__name__}")
    return redact("\n".join(out))


# -- hidden debug switch (SCHEDULEHELPER_DEBUG_RAISE=slot|fault) -----------------------------------------------
def apply_debug(app=None) -> None:
    mode = os.environ.get(ENV_DEBUG, "")
    if mode not in ("slot", "fault"):
        return
    from PySide6.QtCore import QTimer

    def slot():
        raise RuntimeError("SCHEDULEHELPER_DEBUG_RAISE slot test " + "x" * 60)

    def fault():
        import ctypes

        ctypes.string_at(0)  # access violation -> faulthandler dump

    QTimer.singleShot(2500, slot if mode == "slot" else fault)


# -- UI pieces (lazy Qt imports) --------------------------------------------------------------------------------
def make_notice(parent, on_copy=None):
    """A slim, non-modal banner for the abnormal-exit notice.  Never takes focus."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton

    frame = QFrame(parent)
    frame.setObjectName("crashNotice")
    frame.setAccessibleName("비정상 종료 안내")
    frame.setStyleSheet("#crashNotice{background:#fff4d6;border-bottom:1px solid #e0c36a;} #crashNotice QLabel{color:#4a3b00;}")
    row = QHBoxLayout(frame)
    row.setContentsMargins(16, 6, 16, 6)
    text = QLabel("지난번 업무 비서가 비정상 종료됐습니다.")
    text.setObjectName("crashNotice.text")
    text.setTextFormat(Qt.TextFormat.PlainText)
    row.addWidget(text)
    row.addStretch()
    copy = QPushButton("진단 정보 복사")
    copy.setObjectName("crashNotice.copy")
    copy.setAccessibleName("진단 정보 복사")
    close = QPushButton("닫기")
    close.setObjectName("crashNotice.close")
    close.setAccessibleName("닫기")

    def do_copy():
        QApplication.clipboard().setText(on_copy() if on_copy else build_report())
        text.setText("진단 정보를 복사했습니다. 문의할 때 붙여 넣어 주세요.")

    copy.clicked.connect(do_copy)
    close.clicked.connect(frame.hide)
    row.addWidget(copy)
    row.addWidget(close)
    return frame


def make_settings_card():
    """Settings › 문제 해결 card: 오류 기록 복사 + logs folder path + 폴더 열기."""
    from PySide6.QtCore import Qt, QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
    from .qt_common import troubleshoot_hint

    card = QGroupBox("오류 기록")
    card.setObjectName("settingsCard")
    layout = QVBoxLayout(card)
    row = QHBoxLayout()
    copy = QPushButton("오류 기록 복사")
    copy.setObjectName("prefs.copyErrorLog")
    copy.setAccessibleName("오류 기록 복사")
    open_folder = QPushButton("폴더 열기")
    open_folder.setObjectName("prefs.openLogFolder")
    open_folder.setAccessibleName("폴더 열기")
    path = QLabel(str(logs_dir()))
    path.setObjectName("prefs.logFolder")
    path.setAccessibleName("오류 기록 폴더")
    path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    path.setWordWrap(True)
    status = QLabel("")
    status.setObjectName("muted")

    def do_copy():
        QApplication.clipboard().setText(build_report())
        status.setText("오류 기록을 복사했습니다.")

    def do_open():
        try:
            logs_dir().mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(logs_dir())))

    copy.clicked.connect(do_copy)
    open_folder.clicked.connect(do_open)
    row.addWidget(copy)
    row.addWidget(open_folder)
    row.addStretch()
    layout.addLayout(row)
    layout.addWidget(path)
    layout.addWidget(status)
    layout.addWidget(troubleshoot_hint("앱이 갑자기 닫힐 때 남는 기록을 복사합니다. 긴 문자열(업무 내용)은 지우고 이 PC에서만 만들며 자료를 보내지 않습니다."))
    return card
