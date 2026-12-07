"""Optional Korean dictation through the separately signed Windows voice helper."""

from __future__ import annotations

import base64
import ctypes
import os
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from ctypes import wintypes as wt
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMessageBox, QPushButton, QWidget


_PACKAGE_PREFIX = "ScheduleHelper.VoiceHelper_"
_PUBLISHER_SUFFIX = "_7d1tg3d4szqnw"
_INSTALL_KEY = r"Software\ScheduleHelper"
_INSTALL_VALUE = "InstalledExecutable"
_NOTICE = "한국어 받아쓰기는 Windows 온라인 음성 인식을 사용하며 Microsoft에 음성을 전송합니다."
_F9, _F10 = 0x78, 0x79
_TOGGLE, _PTT = 0x4B0, 0x4B1
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_MAX_MESSAGE = 16 * 1024
_ERRORS = {
    "language_unavailable": "이 장치에서 한국어 받아쓰기를 사용할 수 없습니다.",
    "online_speech_disabled": "Windows 온라인 음성 인식을 사용할 수 없습니다.",
    "permission_denied": "마이크 접근이 허용되지 않았습니다.",
    "not_started": "음성 인식 준비 중에 종료했습니다.",
    "start_interrupted": "음성 인식 준비 중에 종료했습니다.",
    "cancelled": "음성 입력을 취소했습니다.",
}


def _registered_executable() -> str | None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _INSTALL_KEY) as key:
            value, kind = winreg.QueryValueEx(key, _INSTALL_VALUE)
            return value if kind == winreg.REG_SZ and isinstance(value, str) else None
    except OSError:
        return None


def _installed() -> bool:
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    registered = _registered_executable()
    if not registered:
        return False
    try:
        return Path(sys.executable).resolve(strict=True) == Path(registered).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return False


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wt.BOOL)]


def _windows_api():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    security = ctypes.WinDLL("advapi32", use_last_error=True)
    user = ctypes.WinDLL("user32", use_last_error=True)
    ptr, dword_ptr = ctypes.c_void_p, ctypes.POINTER(wt.DWORD)
    prototypes = (
        (kernel.CreateNamedPipeW, wt.HANDLE, (wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.POINTER(_SecurityAttributes))),
        (kernel.GetNamedPipeClientProcessId, wt.BOOL, (wt.HANDLE, dword_ptr)),
        (kernel.GetCurrentProcess, wt.HANDLE, ()),
        (kernel.OpenProcess, wt.HANDLE, (wt.DWORD, wt.BOOL, wt.DWORD)),
        (kernel.GetPackageFullName, wt.LONG, (wt.HANDLE, dword_ptr, wt.LPWSTR)),
        (kernel.ConnectNamedPipe, wt.BOOL, (wt.HANDLE, ptr)),
        (kernel.PeekNamedPipe, wt.BOOL, (wt.HANDLE, ptr, wt.DWORD, dword_ptr, dword_ptr, dword_ptr)),
        (kernel.ReadFile, wt.BOOL, (wt.HANDLE, ptr, wt.DWORD, dword_ptr, ptr)),
        (kernel.WriteFile, wt.BOOL, (wt.HANDLE, ptr, wt.DWORD, dword_ptr, ptr)),
        (kernel.CloseHandle, wt.BOOL, (wt.HANDLE,)),
        (kernel.LocalFree, ptr, (ptr,)),
        (kernel.QueryPerformanceCounter, wt.BOOL, (ctypes.POINTER(ctypes.c_int64),)),
        (kernel.QueryPerformanceFrequency, wt.BOOL, (ctypes.POINTER(ctypes.c_int64),)),
        (security.ConvertStringSecurityDescriptorToSecurityDescriptorW, wt.BOOL, (wt.LPCWSTR, wt.DWORD, ctypes.POINTER(ptr), dword_ptr)),
        (security.OpenProcessToken, wt.BOOL, (wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE))),
        (security.GetTokenInformation, wt.BOOL, (wt.HANDLE, ctypes.c_int, ptr, wt.DWORD, dword_ptr)),
        (security.ConvertSidToStringSidW, wt.BOOL, (ptr, ctypes.POINTER(ptr))),
        (user.RegisterHotKey, wt.BOOL, (wt.HWND, ctypes.c_int, wt.UINT, wt.UINT)),
        (user.UnregisterHotKey, wt.BOOL, (wt.HWND, ctypes.c_int)),
        (user.GetAsyncKeyState, ctypes.c_short, (ctypes.c_int,)),
    )
    for function, result, arguments in prototypes:
        function.restype, function.argtypes = result, arguments
    return kernel, security, user


def _counter(kernel, *, frequency=False) -> int:
    value = ctypes.c_int64()
    query = kernel.QueryPerformanceFrequency if frequency else kernel.QueryPerformanceCounter
    return value.value if query(ctypes.byref(value)) else 0


def _current_user_sid(kernel, security) -> str:
    token = wt.HANDLE()
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = wt.DWORD()
        security.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        if not 1 <= size.value <= 1024:
            raise OSError("현재 Windows 사용자의 보안 식별자를 읽지 못했습니다.")
        entry = ctypes.create_string_buffer(size.value)
        if not security.GetTokenInformation(token, 1, entry, size.value, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        # TOKEN_USER starts with the SID pointer in its SID_AND_ATTRIBUTES member.
        sid = ctypes.cast(entry, ctypes.POINTER(ctypes.c_void_p))[0]
        sid_string = ctypes.c_void_p()
        if not security.ConvertSidToStringSidW(sid, ctypes.byref(sid_string)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(sid_string)
        finally:
            kernel.LocalFree(sid_string)
    finally:
        kernel.CloseHandle(token)


class _Pipe:
    def __init__(self, kernel, security, session: str):
        self.kernel = kernel
        self.buffer = bytearray()
        acl = ctypes.c_void_p()
        # Protected access for the current Windows user, with remote clients rejected separately.
        acl_rule = "D:P(A;;GA;;;" + _current_user_sid(kernel, security) + ")"
        if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            acl_rule, 1, ctypes.byref(acl), None,
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), acl, False)
            self.handle = kernel.CreateNamedPipeW(
                rf"\\.\pipe\ScheduleHelperVoice-{session}", 0x00080003, 0x00000009,
                1, 4096, 4096, 0, ctypes.byref(attributes),
            )
            if not self.handle or self.handle == _INVALID_HANDLE:
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel.LocalFree(acl)

    def close(self):
        self.kernel.CloseHandle(self.handle)

    def connect(self) -> bool:
        if self.kernel.ConnectNamedPipe(self.handle, None):
            pid = wt.DWORD()
            return bool(self.kernel.GetNamedPipeClientProcessId(self.handle, ctypes.byref(pid)))
        error = ctypes.get_last_error()
        if error in (232, 535):
            return error == 535
        if error == 536:
            return False
        raise ctypes.WinError(error)

    def validate_helper(self, claimed: str) -> bool:
        if not claimed.startswith(_PACKAGE_PREFIX) or not claimed.endswith(_PUBLISHER_SUFFIX):
            return False
        pid = wt.DWORD()
        if not self.kernel.GetNamedPipeClientProcessId(self.handle, ctypes.byref(pid)):
            return False
        process = self.kernel.OpenProcess(0x1000, False, pid)
        if not process:
            return False
        try:
            length = wt.DWORD()
            result = self.kernel.GetPackageFullName(process, ctypes.byref(length), None)
            if result != 122 or not 1 <= length.value <= 512:
                return False
            package = ctypes.create_unicode_buffer(length.value)
            return self.kernel.GetPackageFullName(process, ctypes.byref(length), package) == 0 and package.value == claimed
        finally:
            self.kernel.CloseHandle(process)

    def send(self, command: bytes) -> None:
        size = wt.DWORD()
        data = ctypes.create_string_buffer(command + b"\n")
        if not self.kernel.WriteFile(self.handle, data, len(command) + 1, ctypes.byref(size), None) or size.value != len(command) + 1:
            raise OSError("음성 도우미에 명령을 보내지 못했습니다.")

    def read(self) -> str | None:
        available = wt.DWORD()
        if b"\n" not in self.buffer:
            if not self.kernel.PeekNamedPipe(self.handle, None, 0, None, ctypes.byref(available), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if available.value:
                buffer = ctypes.create_string_buffer(min(4096, available.value))
                count = wt.DWORD()
                if not self.kernel.ReadFile(self.handle, buffer, len(buffer), ctypes.byref(count), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                self.buffer.extend(buffer.raw[:count.value])
        end = self.buffer.find(b"\n")
        if end > _MAX_MESSAGE or (end < 0 and len(self.buffer) > _MAX_MESSAGE):
            raise ValueError("음성 도우미 메시지가 너무 깁니다.")
        if end < 0:
            return None
        line = bytes(self.buffer[:end]).decode("utf-8", errors="strict").rstrip("\r")
        del self.buffer[:end + 1]
        return line


class _Session:
    def __init__(self, mode: str, target):
        self.mode = mode
        self.target = target
        self.stopped = threading.Event()
        self.discard = False
        self.stop_tick = 0
        self.worker: threading.Thread | None = None

    def stop(self, kernel, *, discard=False, released=False):
        self.discard |= discard
        if not self.stopped.is_set():
            if released:
                self.stop_tick = _counter(kernel)
            self.stopped.set()


def _decode_end(line: str) -> tuple[str, int, str]:
    fields = line.split("\t")
    if len(fields) != 4 or fields[0] != "END" or len(fields[1]) > 64 or not fields[2].isascii() or not fields[2].isdecimal():
        raise ValueError("음성 도우미 응답 형식을 읽지 못했습니다.")
    kind = fields[1]
    text = base64.b64decode(fields[3], validate=True).decode("utf-8") if kind == "ok" else ""
    if len(text) > 1500:
        raise ValueError("음성 도우미 응답이 너무 깁니다.")
    return kind, int(fields[2]), text.strip()


class _Hotkeys(QAbstractNativeEventFilter):
    def __init__(self, controller: VoiceInputController):
        super().__init__()
        self.controller = controller

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type).startswith(b"windows_"):
            event = wt.MSG.from_address(int(message))
            if event.message == 0x0312 and event.wParam in self.controller.hotkeys:
                mode = "B" if event.wParam == _TOGGLE else "C"
                QTimer.singleShot(0, lambda: self.controller.trigger(mode))
                return True, 0
        return False, 0


class VoiceInputController(QObject):
    """Offer opt-in speech while preserving the regular text and capture paths."""

    state = Signal(str)
    _completed = Signal(object, str, str)
    _reported = Signal(str)

    def __init__(self, open_quick: Callable[[], object], parent=None):
        super().__init__(parent)
        self.open_quick = open_quick
        self.session: _Session | None = None
        self.target = None
        self.alias: Path | None = None
        self.opted_in = False
        self.status = ""
        self.installed = _installed()
        self.hotkeys: set[int] = set()
        self._filter = None
        self._closed = False
        self._ptt = QTimer(self)
        self._ptt.setInterval(20)
        self._ptt.timeout.connect(self._check_ptt)
        self._completed.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        self._reported.connect(self._status, Qt.ConnectionType.QueuedConnection)
        appdata = os.environ.get("LOCALAPPDATA")
        if self.installed and appdata:
            alias = Path(appdata) / "Microsoft" / "WindowsApps" / "ScheduleHelperKoreanVoice.exe"
            if alias.is_file():
                self.alias = alias
                self.kernel, self.security, self.user = _windows_api()

    def controls(self, receive_text: Callable[[str], object], can_capture: Callable[[], bool], parent=None) -> QWidget:
        widget = QWidget(parent)
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        unavailable = "음성 · 헬퍼 설치 필요" if self.installed else "음성 · 설치형 전용"
        action = QPushButton("음성 입력…" if self.alias is not None else unavailable)
        action.clicked.connect(lambda: self._button(widget))
        status = QLabel()
        status.setWordWrap(True)
        layout.addWidget(action)
        layout.addWidget(status, 1)
        if self.alias is None:
            action.setEnabled(False)
            return widget
        self.target = (widget, receive_text, can_capture)

        def refresh(message: str):
            status.setText(message)
            action.setText("음성 종료" if self.session is not None else ("음성 입력" if self.opted_in else "음성 입력…"))

        self.state.connect(refresh)

        def unlink(*_):
            # A closed or destroyed dialog must not keep receiving status text through this long-lived controller.
            try:
                self.state.disconnect(refresh)
            except (RuntimeError, TypeError):
                pass

        widget.destroyed.connect(unlink)
        if parent is not None and hasattr(parent, "finished"):
            parent.finished.connect(lambda _: (self._release(widget), unlink()))
        refresh(self.status)
        return widget

    def _release(self, widget: QWidget) -> None:
        if self.target is not None and self.target[0] is widget:
            self.target = None
            if self.session is not None:
                self.session.stop(self.kernel, discard=True)

    def _button(self, widget: QWidget) -> None:
        if not self.opted_in:
            if QMessageBox.question(widget, "한국어 음성 입력", _NOTICE + "\n이 실행에서 음성 입력을 사용하시겠습니까?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                self.opted_in = True
                self._filter = _Hotkeys(self)
                QApplication.instance().installNativeEventFilter(self._filter)
                for identifier, key in ((_TOGGLE, _F9), (_PTT, _F10)):
                    if self.user.RegisterHotKey(None, identifier, 0x4006, key):
                        self.hotkeys.add(identifier)
                shortcuts = []
                if _TOGGLE in self.hotkeys:
                    shortcuts.append("Ctrl+Shift+F9 시작·종료")
                if _PTT in self.hotkeys:
                    shortcuts.append("Ctrl+Shift+F10 누르고 말하기")
                if len(self.hotkeys) != 2:
                    shortcuts.append("등록되지 않은 단축키는 다른 앱에서 사용 중일 수 있습니다.")
                self._status(" · ".join(shortcuts))
            return
        self.trigger("A")

    def _status(self, message: str) -> None:
        self.status = message
        self.state.emit(message)

    def _ptt_down(self) -> bool:
        return all(self.user.GetAsyncKeyState(key) & 0x8000 for key in (_F10, 0x11, 0x10))

    def _check_ptt(self) -> None:
        if self.session is not None and not self._ptt_down():
            self.session.stop(self.kernel, released=True)
            self._ptt.stop()

    def trigger(self, mode: str) -> None:
        if self._closed or self.alias is None or not self.opted_in:
            return
        if self.session is not None:
            if mode != "C":
                self.session.stop(self.kernel)
            return
        if mode == "C" and not self._ptt_down():
            return
        if mode != "A":
            self.open_quick()
        if self.target is None or not self.target[2]():
            self._status("자료 검토나 분석을 마친 뒤 음성을 입력하세요.")
            return
        run = self.session = _Session(mode, self.target)
        if mode == "C":
            self._ptt.start()
        self._status("한국어 음성 인식을 준비하고 있습니다.")
        run.worker = threading.Thread(target=self._worker, args=(run,), daemon=True)
        run.worker.start()

    def _worker(self, run: _Session) -> None:
        try:
            status, text = self._capture(run)
        except TimeoutError:
            status, text = "음성 도우미 응답 시간이 초과됐습니다. 텍스트로 입력할 수 있습니다.", ""
        except (OSError, UnicodeError, ValueError):
            status, text = "음성 도우미를 실행하지 못했습니다. 설치와 마이크 설정을 확인하거나 텍스트로 입력하세요.", ""
        self._completed.emit(run, status, text)

    def _capture(self, run: _Session) -> tuple[str, str]:
        session = uuid.uuid4().hex
        pipe = _Pipe(self.kernel, self.security, session)
        process = None
        try:
            if run.stopped.is_set():
                return _ERRORS["not_started"], ""
            process = subprocess.Popen(
                [str(self.alias), "--session", session], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            until = time.monotonic() + 8
            greeting = None
            connected = False
            while greeting is None:
                if run.stopped.wait(0.02):
                    return _ERRORS["not_started"], ""
                if time.monotonic() >= until:
                    raise TimeoutError
                connected = connected or pipe.connect()
                if connected:
                    greeting = pipe.read()
            if not greeting.startswith("HELLO\t") or not pipe.validate_helper(greeting[6:]):
                raise ValueError("서명된 음성 도우미의 패키지 ID를 확인할 수 없습니다.")
            if run.stopped.is_set():
                return _ERRORS["not_started"], ""
            pipe.send(b"START")
            until = time.monotonic() + 15
            sent_stop, started = False, False
            while time.monotonic() < until:
                if run.stopped.is_set() and not sent_stop:
                    pipe.send(b"CANCEL" if run.discard else b"STOP")
                    sent_stop = True
                    until = time.monotonic() + 5
                line = pipe.read()
                if line is None:
                    time.sleep(0.02)
                    continue
                if line.startswith("STARTED\t") and not started:
                    started = True
                    if not sent_stop:
                        until = time.monotonic() + 125
                        msg = "한국어 음성 인식 중 · 누른 키를 놓으면 종료합니다." if run.mode == "C" else "한국어 음성 인식 중"
                        self._reported.emit(msg)
                    continue
                status, idle_tick, text = _decode_end(line)
                if run.discard:
                    return _ERRORS["cancelled"], ""
                note = ("음성을 텍스트로 옮겼습니다." if text else "인식된 음성이 없습니다.") if status == "ok" else _ERRORS.get(status, "음성 인식이 중단됐습니다. 텍스트로 입력하세요.")
                if run.mode == "C":
                    freq = _counter(self.kernel, frequency=True)
                    if freq and idle_tick >= run.stop_tick > 0:
                        note += f" 키 해제 감지부터 인식기 종료 관측까지 {(idle_tick - run.stop_tick) * 1000 / freq:.0f}ms."
                    else:
                        note += " PTT 종료 지연을 측정하지 못했습니다."
                return note, text
            raise TimeoutError
        finally:
            pipe.close()
            if process is not None:
                try:
                    process.wait(timeout=0.15)
                except subprocess.TimeoutExpired:
                    try:
                        process.kill()
                        process.wait(timeout=1)
                    except (OSError, subprocess.TimeoutExpired):
                        pass

    def _finish(self, run: _Session, message: str, text: str) -> None:
        if self.session is not run or self._closed:
            return
        self.session = None
        self._ptt.stop()
        self._status(message)
        if text and not run.discard and self.target is run.target:
            run.target[1](text)

    def close(self) -> None:
        self._closed = True
        self._ptt.stop()
        if self._filter is not None:
            QApplication.instance().removeNativeEventFilter(self._filter)
            self._filter = None
        for identifier in self.hotkeys:
            self.user.UnregisterHotKey(None, identifier)
        self.hotkeys.clear()
        if self.session is not None:
            self.session.stop(self.kernel, discard=True)
            if self.session.worker is not None:
                self.session.worker.join(timeout=6)
