"""Verify the Python panel against a native Windows Shell and another process."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from schedule_helper.overlay_placement import OverlaySettings, _MonitorInfo
from schedule_helper.qt_overlay import OverlayController


def _rect_tuple(bounds) -> tuple[int, int, int, int]:
    return bounds.left, bounds.top, bounds.right, bounds.bottom


def _assert_aligned(header, body, monitor_bounds) -> None:
    if any(abs(delta) > 1 for delta in (header[0] - body[0], header[2] - body[2], header[3] - body[1])):
        raise AssertionError(f"native header/body edges do not line up: {header}, {body}")
    left, top, right, bottom = monitor_bounds
    for part in (header, body):
        if not (left - 1 <= part[0] < part[2] <= right + 1 and top - 1 <= part[1] < part[3] <= bottom + 1):
            raise AssertionError(f"native panel extends outside its selected monitor: {part} in {monitor_bounds}")


def _passive_taps(bounds) -> tuple[tuple[int, int], ...]:
    width, height = bounds.right - bounds.left, bounds.bottom - bounds.top
    return tuple((bounds.left + width * column // 4, bounds.top + 8 if row == 0 else bounds.top + height * row // 4)
                 for column, row in ((2, 0), (1, 1), (2, 2), (3, 3), (1, 3)))


def _read_int(path: Path) -> int:
    for attempt in range(20):
        try:
            return int(path.read_text(encoding="utf-8"))
        except PermissionError:  # mid-replace on Windows (sharing violation): retry briefly, then not yet available
            if attempt < 19:
                time.sleep(0.01)
        except (OSError, ValueError):
            break
    return 0


def _replace_retry(source: Path, target: Path) -> None:
    for attempt in range(20):
        try:
            return source.replace(target)
        except PermissionError:  # the reader holds the target open at this instant
            if attempt == 19:
                raise
            time.sleep(0.01)


def external(root: Path) -> int:
    app = QApplication([sys.argv[0]])
    screen = QWidget(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
    screen.setWindowTitle("ScheduleHelper external click target")
    click = QPushButton("External click target")
    click.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    layout = QVBoxLayout(screen)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(click)
    click.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    counter = 0

    def record() -> None:
        nonlocal counter
        counter += 1
        temporary = root / "external-click.tmp"
        temporary.write_text(str(counter), encoding="utf-8")
        _replace_retry(temporary, root / "external-click.txt")

    click.clicked.connect(record)
    screen.resize(680, 570)
    screen.show()
    app.processEvents()
    (root / "external-hwnd.txt").write_text(str(int(screen.winId())), encoding="utf-8")
    return app.exec()


def _probe(root: Path, *, workspace_only: bool = False) -> dict:
    if sys.platform != "win32":
        raise RuntimeError("The placement regression needs an interactive Windows Shell.")
    root.mkdir(parents=True, exist_ok=True)
    for name in ("external-hwnd.txt", "external-click.txt", "placement-result.json"):
        (root / name).unlink(missing_ok=True)
    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    if app.platformName() != "windows":
        raise RuntimeError("The placement regression needs the Qt Windows platform.")
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    user.GetWindowRect.restype = wintypes.BOOL
    user.GetForegroundWindow.argtypes = ()
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    user.GetCursorPos.restype = wintypes.BOOL
    user.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
    user.SetCursorPos.restype = wintypes.BOOL
    user.GetDpiForWindow.argtypes = (wintypes.HWND,)
    user.GetDpiForWindow.restype = wintypes.UINT
    user.MonitorFromPoint.argtypes = (wintypes.POINT, wintypes.DWORD)
    user.MonitorFromPoint.restype = wintypes.HMONITOR
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user.PostMessageW.restype = wintypes.BOOL
    user.mouse_event.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t)
    user.mouse_event.restype = None
    user.keybd_event.argtypes = (wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t)
    user.keybd_event.restype = None
    callback_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                      wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
    user.SetWinEventHook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, callback_type,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
    user.SetWinEventHook.restype = wintypes.HANDLE
    user.UnhookWinEvent.argtypes = (wintypes.HANDLE,)
    user.UnhookWinEvent.restype = wintypes.BOOL

    overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
    original_foreground = int(user.GetForegroundWindow() or 0)
    original_identity = overlay._windows.identity(original_foreground) if original_foreground else None
    original_pointer = wintypes.POINT()
    if not user.GetCursorPos(ctypes.byref(original_pointer)):
        raise ctypes.WinError(ctypes.get_last_error())
    child = subprocess.Popen([sys.executable, "-m", "windows_python.placement_smoke", "--external", str(root)])

    def tick_until(condition, label: str, seconds: float = 5, *, process_qt=True):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if process_qt:
                app.processEvents()
            value = condition()
            if value:
                return value
            if child.poll() is not None:
                raise RuntimeError(f"{label}: external process exited with {child.returncode}")
            time.sleep(0.025)
        raise AssertionError(label)

    def read_hwnd():
        return _read_int(root / "external-hwnd.txt")

    def click_count() -> int:
        return _read_int(root / "external-click.txt")

    def click_at(x, y):
        if not user.SetCursorPos(x, y):
            raise ctypes.WinError(ctypes.get_last_error())
        user.mouse_event(0x0002, 0, 0, 0, 0)  # Left down.
        user.mouse_event(0x0004, 0, 0, 0, 0)  # Left up.

    def rect(hwnd):
        bounds = wintypes.RECT()
        if not user.GetWindowRect(hwnd, ctypes.byref(bounds)):
            raise ctypes.WinError(ctypes.get_last_error())
        return bounds

    def foreground():
        return int(user.GetForegroundWindow() or 0)

    def monitor_info(monitor):
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if not overlay._windows.win.GetMonitorInfoW(monitor, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return info

    def measure(monitor):
        return _rect_tuple(monitor_info(monitor).work)

    def monitor_under_pointer():
        point = wintypes.POINT()
        if not user.GetCursorPos(ctypes.byref(point)):
            raise ctypes.WinError(ctypes.get_last_error())
        return user.MonitorFromPoint(point, 2)

    def observe_foreground(perform, expected, label, *, start=None, ready=None):
        events = []

        @callback_type
        def record(_hook, _event, hwnd, _object, _child, _thread, _when):
            events.append(int(hwnd or 0))

        # EVENT_SYSTEM_FOREGROUND, WINEVENT_OUTOFCONTEXT. Observe transient changes too.
        hook = user.SetWinEventHook(3, 3, None, record, 0, 0, 0)
        if not hook:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            initial = expected if start is None else start
            if foreground() != initial:
                raise AssertionError(f"{label}: expected window did not hold foreground at start")
            perform()
            if ready is not None:
                tick_until(lambda: foreground() == expected and ready(), f"{label}: passive panel did not return")
            until = time.monotonic() + 0.40
            while time.monotonic() < until:
                app.processEvents()
                if foreground() != expected:
                    raise AssertionError(f"{label}: foreground polling observed an unexpected change")
                time.sleep(0.02)
            if any(handle not in (initial, expected) for handle in events):
                raise AssertionError(f"{label}: WinEvent reported an unexpected foreground activation")
            return {"duration_ms": 400, "foreground_events": len(events), "unexpected_events": 0}
        finally:
            user.UnhookWinEvent(hook)

    def geometry_on(screen, expected_monitor):
        handles = (overlay._hotkey_window, overlay._body_hwnd)
        def on_monitor():
            return all(overlay._windows.win.MonitorFromWindow(hwnd, 2) == expected_monitor for hwnd in handles)

        tick_until(on_monitor, f"panel did not appear on the selected screen {screen.name()}")
        dpis = tuple(user.GetDpiForWindow(hwnd) for hwnd in handles)
        if not dpis[0] or dpis[0] != dpis[1]:
            raise AssertionError(f"header/body Win32 DPI differs on {screen.name()}: {dpis}")
        header, body = (_rect_tuple(rect(hwnd)) for hwnd in handles)
        _assert_aligned(header, body, _rect_tuple(monitor_info(expected_monitor).monitor))
        return {"screen": screen.name(), "qt_scale": screen.devicePixelRatio(), "win32_dpi": dpis[0],
                "header": header, "body": body}

    def workspace_yield(external_hwnd, screen, monitor):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore

        with tempfile.TemporaryDirectory(prefix="schedule-placement-workspace-") as folder, DesktopStore(
                Path(folder) / "tasks.db") as store:
            workspace = Workspace(store)
            original_helper = rect(external_hwnd)
            repositioned = False
            try:
                workspace.attach_overlay(overlay)
                area = screen.availableGeometry()
                workspace.setGeometry(area.adjusted(min(124, area.width() // 8), 6, -6, -6))
                workspace.show()
                hwnd = int(workspace.winId())
                dashboard = rect(hwnd)
                header = rect(overlay._hotkey_window)
                if not (max(dashboard.left, header.left) < min(dashboard.right, header.right)
                        and max(dashboard.top, header.top) < min(dashboard.bottom, header.bottom)):
                    raise AssertionError(f"dashboard fixture did not intersect the panel header: "
                                         f"{_rect_tuple(dashboard)}, {_rect_tuple(header)}")
                click_at(dashboard.left + 62, dashboard.top + 15)
                tick_until(lambda: foreground() == hwnd and not overlay.header.isVisible() and not overlay.body.isVisible(),
                           "the active Windows dashboard did not hide the overlapping panel")

                left, top, _, bottom = measure(monitor)
                external_y = min(top + 100, bottom - 100)
                if not overlay._windows.win.SetWindowPos(external_hwnd, None, left + 8, external_y, 110, 90, 0x0014):
                    raise ctypes.WinError(ctypes.get_last_error())
                repositioned = True
                helper = rect(external_hwnd)
                external_point = (helper.left + 22, helper.top + (helper.bottom - helper.top) // 2)
                dashboard = rect(hwnd)
                if dashboard.left <= external_point[0] < dashboard.right and dashboard.top <= external_point[1] < dashboard.bottom:
                    raise AssertionError("the external click fixture is covered by the dashboard")
                before_click = click_count()
                passive = observe_foreground(lambda: click_at(*external_point), external_hwnd, "returning from dashboard",
                                             start=hwnd, ready=lambda: click_count() > before_click
                                             and overlay.header.isVisible() and overlay.body.isVisible())
                if overlay._editing or click_count() != before_click + 1:
                    raise AssertionError("the outgoing click did not reach the external window exactly once")
                return {"dashboard": _rect_tuple(dashboard), "overlapping_header": _rect_tuple(header),
                        "external_activation": list(external_point),
                        "passive_restore": passive}
            finally:
                workspace.clock.stop()
                workspace.hide()
                workspace.deleteLater()
                QCoreApplication.sendPostedEvents(workspace, QEvent.Type.DeferredDelete)
                if repositioned and not overlay._windows.win.SetWindowPos(
                        external_hwnd, None, original_helper.left, original_helper.top,
                        original_helper.right - original_helper.left, original_helper.bottom - original_helper.top, 0x0014):
                    raise ctypes.WinError(ctypes.get_last_error())

    try:
        external_hwnd = tick_until(read_hwnd, "external Qt window did not appear", 20)
        bounds = rect(external_hwnd)
        click_at((bounds.left + bounds.right) // 2, (bounds.top + bounds.bottom) // 2)
        tick_until(lambda: (foreground() == external_hwnd and click_count() >= 1),
                   "could not give the external test window real foreground input")

        overlay.update([{"id": 1, "title": "작업 영역 테스트", "due": "2030-01-01", "status": "할 일"}])
        target_monitor = monitor_under_pointer()
        if workspace_only:
            observe_foreground(overlay.show, external_hwnd, "workspace fixture overlay")
            tick_until(overlay.body.isVisible, "floating workspace fixture body did not appear")
            return workspace_yield(external_hwnd, overlay._screen, target_monitor)
        foreground_evidence = {"passive_panel": observe_foreground(overlay.show, external_hwnd, "passive overlay")}
        tick_until(lambda: overlay.body.isVisible(), "floating body did not appear")
        first_screen = overlay._screen
        measured_screens = [geometry_on(first_screen, target_monitor)]
        body = rect(overlay._body_hwnd)
        if not overlay._windows.win.SetWindowPos(external_hwnd, None, body.left - 180, body.top - 15,
                                                body.right - body.left + 210, body.bottom - body.top + 55, 0x0014):
            raise ctypes.WinError(ctypes.get_last_error())
        before_taps = click_count()
        points = _passive_taps(body)
        for count, (x, y) in enumerate(points, 1):
            click_at(x, y)
            tick_until(lambda: click_count() >= before_taps + count, f"passive body click {count}/{len(points)} never reached the external process")
            if click_count() != before_taps + count or foreground() != external_hwnd:
                raise AssertionError(f"passive body click {count}/{len(points)} duplicated or moved focus")
        delivered_taps = click_count() - before_taps

        header = rect(overlay._hotkey_window)
        local = overlay._heading.mapTo(overlay.header, overlay._heading.rect().center())
        click_at(header.left + round(local.x() * (header.right - header.left) / overlay.header.width()),
                 header.top + round(local.y() * (header.bottom - header.top) / overlay.header.height()))
        tick_until(lambda: overlay._editing and foreground() == overlay._body_hwnd,
                   "clickable header did not enter overlay editing or move focus to its body")
        user.keybd_event(0x1B, 0, 0, 0)
        user.keybd_event(0x1B, 0, 2, 0)
        tick_until(lambda: not overlay._editing and foreground() == external_hwnd,
                   "Escape did not return foreground focus to the external window")
        if click_count() != before_taps + delivered_taps:
            raise AssertionError("the editing header click leaked to the external process")

        def show_reminder():
            if not overlay.show_reminder("작업 영역 테스트", "마감 10분 전", mode="persistent", task_id=1):
                raise AssertionError("persistent reminder did not display")

        foreground_evidence["persistent_alert"] = observe_foreground(show_reminder, external_hwnd, "persistent reminder")
        if overlay._alert is None or not overlay._alert.isVisible():
            raise AssertionError("persistent reminder did not stay visible during foreground observation")
        overlay._alert.hide()
        other_screens = [screen for screen in app.screens() if screen != first_screen]
        if other_screens:
            # Launch the same floating panel on each real screen by selecting it with
            # the pointer. This does not change DPI settings or simulate another display.
            for screen in (*other_screens, first_screen):
                overlay.hide()
                QCursor.setPos(screen.geometry().center())
                app.processEvents()
                if app.screenAt(QCursor.pos()) != screen:
                    raise AssertionError(f"could not position the pointer on {screen.name()}")
                intended_monitor = monitor_under_pointer()
                overlay.show()
                tick_until(overlay.body.isVisible, f"panel body did not reappear on {screen.name()}")
                observed = geometry_on(screen, intended_monitor)
                if screen != first_screen:
                    measured_screens.append(observed)
                if foreground() != external_hwnd:
                    raise AssertionError("reopening on a different monitor took external foreground")

        monitor = overlay._windows.win.MonitorFromWindow(overlay._hotkey_window, 2)
        baseline = measure(monitor)
        overlay.configure(OverlaySettings(placement=2))
        reserved = tick_until(lambda: (area if (area := measure(monitor))[2] < baseline[2] else None),
                              "AppBar did not reserve right-side Windows work area")
        if not overlay._appbar.registered or reserved[0] != baseline[0]:
            raise AssertionError("AppBar registered on the wrong side")
        appbar = overlay._appbar
        # Remove the Shell registration for this test window only. Retain the
        # controller's remembered state so its real TaskbarCreated handler must reset it.
        stale = appbar._data(overlay._hotkey_window)
        if not appbar.shell.SHAppBarMessage(1, ctypes.byref(stale)):
            raise AssertionError("could not remove the harness AppBar registration from the Shell")
        tick_until(lambda: measure(monitor) == baseline, "test AppBar work area was not released before TaskbarCreated",
                   process_qt=False)
        if not appbar.registered or not appbar.taskbar_created:
            raise AssertionError("the controller did not retain the stale registration or register TaskbarCreated")
        if not user.PostMessageW(overlay._hotkey_window, appbar.taskbar_created, 0, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        rebound = tick_until(lambda: (area if (area := measure(monitor)) == reserved else None),
                             "TaskbarCreated did not re-reserve the native Shell work area")
        if not appbar.registered or foreground() != external_hwnd:
            raise AssertionError("AppBar re-registration did not stay passive")
        appbar_geometry = geometry_on(first_screen, monitor)
        overlay.close()
        tick_until(lambda: measure(monitor) == baseline, "closing Python AppBar did not release work area")
        evidence = {"baseline": baseline, "reserved": reserved, "released": measure(monitor),
                    "external_clicks": click_count(), "foreground_restored": True,
                    "passive_body": {"attempted": len(points), "delivered": delivered_taps, "header_leaks": 0},
                    "foreground": foreground_evidence,
                    "floating_monitors": measured_screens,
                    "mixed_dpi_observed": len({item["win32_dpi"] for item in measured_screens}) > 1,
                    "appbar_geometry": appbar_geometry,
                    "taskbar_created": {"stimulus": "targeted test message after removing only our AppBar",
                                        "work_area_with_registration_removed": baseline,
                                        "work_area_after_handler": rebound},
                    "not_run": ["target-PC PoC-0", "actual Explorer restart", "whole-system sleep/RDP",
                                "full-screen application", "physical Korean IME", "AppBar process termination",
                                "live drag between monitors"]}
        if not evidence["mixed_dpi_observed"]:
            evidence["not_run"].append("mixed-DPI monitors unavailable in the session")
        print("PASS Windows native click-through, activation tracking, monitor geometry and targeted TaskbarCreated recovery", flush=True)
        return evidence
    finally:
        overlay.close()
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=10)
        user.SetCursorPos(original_pointer.x, original_pointer.y)
        overlay._windows.restore(original_foreground, original_identity)


class _MouseInput(ctypes.Structure):
    _fields_ = (("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t))


class _KeyInput(ctypes.Structure):
    _fields_ = (("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("extra", ctypes.c_size_t))


class _InputUnion(ctypes.Union):
    _fields_ = (("mi", _MouseInput), ("ki", _KeyInput))


class _Input(ctypes.Structure):
    _fields_ = (("type", wintypes.DWORD), ("u", _InputUnion))


class _Recorder(QObject):
    """Counts what the text window would feel: deactivation, focus loss (both end an IME composition) and Esc."""

    def __init__(self, losses: list, escapes: list) -> None:
        super().__init__()
        self.losses, self.escapes = losses, escapes

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.Type.WindowDeactivate, QEvent.Type.FocusOut):
            self.losses.append(int(kind.value))
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.escapes.append(1)
        return False


def drag_probe(root: Path) -> dict:
    """Phase "drag": real SendInput presses on the panel header while another window holds keyboard focus.

    The other window is a small Qt text window created here (never one of the user's applications). Checks that the
    foreground window never changes and the text window receives no deactivation or focus loss (which would also end an
    IME composition), that header and body stay adjacent natively, and that Esc, a right click and the release behave.
    """
    if sys.platform != "win32":
        raise RuntimeError("The drag phase needs Windows.")
    root.mkdir(parents=True, exist_ok=True)
    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    if app.platformName() != "windows":
        raise RuntimeError("The drag phase needs the Qt Windows platform.")
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    user.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
    user.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
    user.GetWindowLongW.restype = wintypes.LONG
    user.GetSystemMetrics.argtypes = (ctypes.c_int,)
    user.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int)
    user.SendInput.restype = wintypes.UINT
    callback_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                      wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
    user.SetWinEventHook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, callback_type,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
    user.SetWinEventHook.restype = wintypes.HANDLE
    user.UnhookWinEvent.argtypes = (wintypes.HANDLE,)

    def send(*inputs):
        array = (_Input * len(inputs))(*inputs)
        if user.SendInput(len(inputs), array, ctypes.sizeof(_Input)) != len(inputs):
            raise ctypes.WinError(ctypes.get_last_error())

    def mouse(flags, x=0, y=0):
        return _Input(0, _InputUnion(mi=_MouseInput(x, y, 0, flags, 0, 0)))

    def key(vk, up=False):
        return _Input(1, _InputUnion(ki=_KeyInput(vk, 1, 2 if up else 0, 0, 0)))

    desk_left, desk_top = user.GetSystemMetrics(76), user.GetSystemMetrics(77)
    desk_width, desk_height = user.GetSystemMetrics(78), user.GetSystemMetrics(79)

    def move_to(x, y):  # real input: an absolute move on the virtual desktop (MOVE | ABSOLUTE | VIRTUALDESK)
        send(mouse(0x0001 | 0x8000 | 0x4000, round((x - desk_left) * 65535 / (desk_width - 1)),
                   round((y - desk_top) * 65535 / (desk_height - 1))))

    def rect(hwnd):
        bounds = wintypes.RECT()
        if not user.GetWindowRect(hwnd, ctypes.byref(bounds)):
            raise ctypes.WinError(ctypes.get_last_error())
        return _rect_tuple(bounds)

    def foreground():
        return int(user.GetForegroundWindow() or 0)

    def pump(seconds=0.05):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)

    def until(condition, label, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if condition():
                return
            time.sleep(0.01)
        raise AssertionError(label)

    losses, escapes = [], []
    editor = QWidget(None, Qt.WindowType.Window)
    editor.setWindowTitle("ScheduleHelper drag test text window")
    line = QLineEdit()
    line.setText("한글 입력 중")
    layout = QVBoxLayout(editor)
    layout.addWidget(line)
    recorder = _Recorder(losses, escapes)
    editor.installEventFilter(recorder)
    line.installEventFilter(recorder)
    overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
    original_foreground = int(user.GetForegroundWindow() or 0)
    original_identity = overlay._windows.identity(original_foreground) if original_foreground else None
    original_pointer = wintypes.POINT()
    user.GetCursorPos(ctypes.byref(original_pointer))
    hook = None
    try:
        work = app.primaryScreen().availableGeometry()
        editor.setGeometry(work.x() + 60, work.y() + 300, 420, 120)
        editor.show()
        pump(0.3)
        box = rect(int(editor.winId()))
        move_to((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
        pump(0.1)
        send(mouse(0x0002), mouse(0x0004))  # a real click gives the text window real foreground input
        editor_hwnd = int(editor.winId())
        until(lambda: foreground() == editor_hwnd and line.hasFocus(), "text window did not get focus")
        losses.clear()
        overlay.update([{"id": 1, "title": "끌기 테스트", "due": "2030-01-01", "status": "할 일"}])
        overlay.show()
        until(overlay.body.isVisible, "panel did not appear")
        pump(0.4)
        if foreground() != editor_hwnd:
            raise AssertionError("showing the panel took the foreground")
        header_hwnd, body_hwnd = overlay._hotkey_window, overlay._body_hwnd
        no_activate = bool(user.GetWindowLongW(header_hwnd, -20) & 0x08000000)
        if not no_activate:
            raise AssertionError("the header lost WS_EX_NOACTIVATE")
        events = []

        @callback_type
        def record(_hook, _event, hwnd, _object, _child, _thread, _when):
            events.append(int(hwnd or 0))

        hook = user.SetWinEventHook(3, 3, None, record, 0, 0, 0)  # EVENT_SYSTEM_FOREGROUND, out of context

        def heading_point():
            header = rect(header_hwnd)
            local = overlay._heading.mapTo(overlay.header, overlay._heading.rect().center())
            return (header[0] + round(local.x() * (header[2] - header[0]) / overlay.header.width()),
                    header[1] + round(local.y() * (header[3] - header[1]) / overlay.header.height()))

        def adjacent(label):
            header, body = rect(header_hwnd), rect(body_hwnd)
            if abs(header[0] - body[0]) > 1 or abs(header[2] - body[2]) > 1 or abs(header[3] - body[1]) > 1:
                raise AssertionError(f"{label}: header {header} and body {body} are not adjacent")
            return header, body

        def steady(label):
            if foreground() != editor_hwnd or losses:
                raise AssertionError(f"{label}: focus left the text window (foreground {foreground()}, losses {losses})")
            if not line.hasFocus() or app.activeWindow() is not editor:
                raise AssertionError(f"{label}: the text field lost keyboard focus")

        def drag_left(distance, label, *, release):
            x, y = heading_point()
            move_to(x, y)
            pump(0.1)
            send(mouse(0x0002))
            samples = []
            for step in range(1, distance // 20 + 1):
                move_to(x - 20 * step, y)
                pump(0.04)
                if step >= 2:
                    if overlay._drag is None:
                        raise AssertionError(f"{label}: drag did not start")
                    samples.append(adjacent(f"{label} step {step}")[0][0])
                    steady(f"{label} step {step}")
            mid_header = adjacent(f"{label} end")[0]
            text = overlay._heading.text()
            if not text.startswith("화면 "):
                raise AssertionError(f"{label}: header shows {text!r} instead of the drop target")
            overlay.header.grab().save(str(root / f"drag-{label}.png"))  # this app window only
            if release:
                send(mouse(0x0004))
                until(lambda: overlay._drag is None, f"{label}: drag did not end")
                pump(0.3)
            return mid_header, samples, text

        first_header = adjacent("before")[0]
        steady("before")
        mid_header, samples, text = drag_left(200, "drop", release=True)
        steady("after drop")
        moved = rect(header_hwnd)
        delta = moved[0] - first_header[0]
        if abs(delta + 200) > 4 or abs(moved[1] - first_header[1]) > 2:
            raise AssertionError(f"panel moved by {delta} px instead of about -200: {first_header} -> {moved}")
        adjacent("after drop")
        if abs(moved[0] - mid_header[0]) > 2:
            raise AssertionError("the dropped panel is not where it was released")
        stored = (overlay._preferences.anchor, overlay._preferences.offset)

        # Esc during a drag restores the position. It is polled (no keyboard hook), so it also reaches the text window.
        before_esc = rect(header_hwnd)
        escapes.clear()
        drag_left(160, "esc", release=False)
        if rect(header_hwnd)[0] >= before_esc[0] - 100:
            raise AssertionError("the Esc drag did not move the panel")
        send(key(0x1B))
        pump(0.12)  # held like a person's key press: the drag polls GetAsyncKeyState every 15 ms
        send(key(0x1B, up=True))
        until(lambda: overlay._drag is None, "Esc did not end the drag")
        pump(0.3)
        after_esc = rect(header_hwnd)
        if max(abs(a - b) for a, b in zip(after_esc, before_esc)) > 1:
            raise AssertionError(f"Esc did not restore the position: {before_esc} -> {after_esc}")
        send(mouse(0x0004))  # release the physical button after the cancel
        pump(0.3)
        adjacent("after esc")
        steady("after esc")
        if (overlay._preferences.anchor, overlay._preferences.offset) != stored or overlay._editing:
            raise AssertionError("a cancelled drag changed the stored placement or toggled the operation mode")

        # A right click while dragging cancels as well.
        before_right = rect(header_hwnd)
        drag_left(120, "right", release=False)
        send(mouse(0x0008), mouse(0x0010))
        until(lambda: overlay._drag is None, "right click did not cancel the drag")
        pump(0.3)
        send(mouse(0x0004))
        pump(0.3)
        if max(abs(a - b) for a, b in zip(rect(header_hwnd), before_right)) > 1:
            raise AssertionError("the right-click cancel did not restore the position")
        steady("after right click")

        user.UnhookWinEvent(hook)
        hook = None
        unexpected = [handle for handle in events if handle != editor_hwnd]
        if unexpected:
            raise AssertionError(f"foreground activation events reached other windows: {unexpected}")
        evidence = {
            "text_window_foreground_unchanged": True, "foreground_events_for_other_windows": 0,
            "focus_losses_in_text_window": len(losses), "header_ws_ex_noactivate": no_activate,
            "drag_200px": {"header_before": first_header, "header_after": moved, "delta_x": delta,
                           "drop_target_text": text, "stored_anchor": stored[0], "stored_offset": list(stored[1])},
            "adjacent_samples_during_drag": samples,
            "esc": {"restored": True, "escape_reached_text_window": bool(escapes), "detection": "GetAsyncKeyState polling"},
            "right_click_cancel": True,
            "not_run": ["physical Korean IME composition (ImmGetCompositionString needs an active IME; device checklist)",
                        "drag between monitors / mixed DPI", "Alt+Tab capture loss by a person"],
        }
        print("PASS Windows header drag keeps the text window's foreground and focus, moves header and body together, "
              "and cancels with Esc and right click", flush=True)
        return evidence
    finally:
        if hook:
            user.UnhookWinEvent(hook)
        overlay.close()
        editor.close()
        user.SetCursorPos(original_pointer.x, original_pointer.y)
        overlay._windows.restore(original_foreground, original_identity)


class _Native:
    """Small SendInput and window helpers for the mode drag phases (real input, this app's windows only)."""

    def __init__(self, app: QApplication) -> None:
        self.app = app
        user = self.user = ctypes.WinDLL("user32", use_last_error=True)
        user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        user.GetForegroundWindow.restype = wintypes.HWND
        user.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
        user.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
        user.GetSystemMetrics.argtypes = (ctypes.c_int,)
        user.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
        user.GetWindowLongW.restype = wintypes.LONG
        user.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int)
        user.SendInput.restype = wintypes.UINT
        user.SystemParametersInfoW.argtypes = (wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT)
        self.left, self.top = user.GetSystemMetrics(76), user.GetSystemMetrics(77)
        self.width, self.height = user.GetSystemMetrics(78), user.GetSystemMetrics(79)

    def send(self, *inputs) -> None:
        array = (_Input * len(inputs))(*inputs)
        if self.user.SendInput(len(inputs), array, ctypes.sizeof(_Input)) != len(inputs):
            raise ctypes.WinError(ctypes.get_last_error())

    @staticmethod
    def mouse(flags):
        return _Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, flags, 0, 0)))

    @staticmethod
    def key(vk, up=False):
        return _Input(1, _InputUnion(ki=_KeyInput(vk, 1, 2 if up else 0, 0, 0)))

    def move_to(self, x, y) -> None:
        self.send(_Input(0, _InputUnion(mi=_MouseInput(
            round((x - self.left) * 65535 / (self.width - 1)), round((y - self.top) * 65535 / (self.height - 1)),
            0, 0x0001 | 0x8000 | 0x4000, 0, 0))))

    def rect(self, hwnd) -> tuple[int, int, int, int]:
        bounds = wintypes.RECT()
        if not self.user.GetWindowRect(hwnd, ctypes.byref(bounds)):
            raise ctypes.WinError(ctypes.get_last_error())
        return _rect_tuple(bounds)

    def work_area(self) -> tuple[int, int, int, int]:
        bounds = wintypes.RECT()
        if not self.user.SystemParametersInfoW(0x0030, 0, ctypes.byref(bounds), 0):  # SPI_GETWORKAREA
            raise ctypes.WinError(ctypes.get_last_error())
        return _rect_tuple(bounds)

    def foreground(self) -> int:
        return int(self.user.GetForegroundWindow() or 0)

    def pump(self, seconds=0.05) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)

    def until(self, condition, label, seconds=5) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            if condition():
                return
            time.sleep(0.01)
        raise AssertionError(label)


def mode_drag_probe(root: Path, mode: str) -> dict:
    """Phases "appbar-drag" and "edge-drag": real SendInput drags of the header in 자리 확보 / 가장자리로 비키기 mode.

    A text window made by this phase keeps the foreground. appbar-drag: reserved on the right, dragged to the left
    edge; the work area (SPI_GETWORKAREA) is compared before, during and after; Esc leaves the reservation alone;
    dragging back and switching to floating restores the baseline. edge-drag: the panel is reached through the arrow
    handle (the panel hides under the pointer), then the header follows the pointer vertically and sticks to the
    nearer side; hiding and expanding still work. Single monitor only: multi-monitor moves are
    device-checklist items.
    """
    if sys.platform != "win32":
        raise RuntimeError("The mode drag phases need Windows.")
    appbar_mode = mode == "appbar"
    root.mkdir(parents=True, exist_ok=True)
    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    if app.platformName() != "windows":
        raise RuntimeError("The mode drag phases need the Qt Windows platform.")
    native = _Native(app)
    user = native.user
    losses, escapes = [], []
    editor = QWidget(None, Qt.WindowType.Window)
    editor.setWindowTitle("ScheduleHelper mode drag test text window")
    line = QLineEdit()
    line.setText("한글 입력 중")
    QVBoxLayout(editor).addWidget(line)
    recorder = _Recorder(losses, escapes)
    editor.installEventFilter(recorder)
    line.installEventFilter(recorder)
    from schedule_helper.desktop_store import DesktopStore
    store = DesktopStore(Path(tempfile.mkdtemp(prefix="schedule-mode-drag-")) / "mode-drag.db")  # a throwaway database: settings are written here, never to a user's
    store.set_setting("overlay_placement", "2" if appbar_mode else "1")
    store.set_setting("overlay_anchor", "top-right")
    overlay = OverlayController(lambda: None, lambda: None, lambda _: None, settings=store)
    original_foreground = int(user.GetForegroundWindow() or 0)
    original_identity = overlay._windows.identity(original_foreground) if original_foreground else None
    original_pointer = wintypes.POINT()
    user.GetCursorPos(ctypes.byref(original_pointer))
    baseline = native.work_area()
    try:
        work = app.primaryScreen().availableGeometry()
        editor.setGeometry(work.x() + 60, work.y() + 300, 420, 120)
        editor.show()
        native.pump(0.3)
        box = native.rect(int(editor.winId()))
        native.move_to((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
        native.pump(0.1)
        native.send(native.mouse(0x0002), native.mouse(0x0004))
        editor_hwnd = int(editor.winId())
        native.until(lambda: native.foreground() == editor_hwnd and line.hasFocus(), "text window did not get focus")
        losses.clear()
        if native.work_area() != baseline:
            raise AssertionError("the work area changed before the panel was shown")
        overlay.update([{"id": 1, "title": "끌기 테스트", "due": "2030-01-01", "status": "할 일"}])
        overlay.show()
        native.until(overlay.header.isVisible, "panel did not appear")
        header_hwnd, body_hwnd = overlay._hotkey_window, overlay._body_hwnd
        events: list[int] = []
        callback_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                          wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
        user.SetWinEventHook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, callback_type,
                                        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
        user.SetWinEventHook.restype = wintypes.HANDLE
        user.UnhookWinEvent.argtypes = (wintypes.HANDLE,)

        @callback_type
        def record(_hook, _event, hwnd, _object, _child, _thread, _when):
            events.append(int(hwnd or 0))

        hook = user.SetWinEventHook(3, 3, None, record, 0, 0, 0)  # EVENT_SYSTEM_FOREGROUND
        try:
            native.pump(0.5)
            if native.foreground() != editor_hwnd:
                raise AssertionError("showing the panel took the foreground")

            def steady(label):
                if native.foreground() != editor_hwnd or losses:
                    raise AssertionError(f"{label}: focus left the text window (foreground {native.foreground()}, losses {losses})")
                if not line.hasFocus() or app.activeWindow() is not editor:
                    raise AssertionError(f"{label}: the text field lost keyboard focus")

            def heading_point():
                header = native.rect(header_hwnd)
                local = overlay._heading.mapTo(overlay.header, overlay._heading.rect().center())
                return (header[0] + round(local.x() * (header[2] - header[0]) / overlay.header.width()),
                        header[1] + round(local.y() * (header[3] - header[1]) / overlay.header.height()))

            def expand_through_handle(label):
                """The pointer is (or goes) over the panel: both windows hide and the arrow handle appears at the edge; the
                pointer rests on the handle until the panel is back (pinned). A panel that is already pinned stays."""
                x, y = heading_point()
                native.move_to(x, y)
                native.pump(0.3)
                if overlay._edge_hidden or not overlay.header.isVisible():
                    native.until(lambda: not overlay.header.isVisible() and not overlay.body.isVisible()
                                 and overlay._edge_handle is not None and overlay._edge_handle.isVisible(),
                                 f"{label}: header and body did not hide with the arrow handle at the edge")
                    handle = native.rect(int(overlay._edge_handle.winId()))
                    native.move_to((handle[0] + handle[2]) // 2, (handle[1] + handle[3]) // 2)
                    native.until(lambda: overlay.header.isVisible() and overlay.body.isVisible() and overlay._edge_pinned,
                                 f"{label}: resting on the arrow handle did not expand the panel")
                    native.pump(0.1)
                    steady(f"{label} (handle)")

            def drag(target, label, *, release=True, esc=False):
                """Press on the header, move in small steps to ``target`` (physical px), then release or press Esc."""
                x, y = heading_point()
                native.move_to(x, y)
                native.pump(0.1)
                if not appbar_mode:
                    # Touching the panel hides it; rest the pointer on the arrow handle (it expands, pinned), then
                    # reach the header, as a user does.
                    expand_through_handle(label)
                    x, y = heading_point()
                    native.move_to(x, y)
                    native.pump(0.2)
                    if not (overlay.header.isVisible() and overlay.body.isVisible()):
                        raise AssertionError(f"{label}: the pinned panel hid again under the pointer")
                start_header = native.rect(header_hwnd)
                native.send(native.mouse(0x0002))
                steps =max(8, max(abs(target[0] - x), abs(target[1] - y)) // 25)
                for step in range(1, steps + 1):
                    native.move_to(x + (target[0] - x) * step // steps, y + (target[1] - y) * step // steps)
                    native.pump(0.03)
                    if step >= 2 and overlay._drag is None:
                        raise AssertionError(f"{label}: drag did not start")
                steady(f"{label} (dragging)")
                ghost = overlay._ghost
                evidence = {"heading": overlay._heading.text(), "work_area_during": native.work_area(),
                            "start_header": start_header, "ghost_visible": bool(ghost is not None and ghost.isVisible())}
                if ghost is not None and ghost.isVisible():
                    evidence["ghost_geometry"] = list(ghost.geometry().getRect())
                    evidence["ghost_ws_ex_noactivate"] = bool(user.GetWindowLongW(int(ghost.winId()), -20) & 0x08000000)
                    ghost.grab().save(str(root / f"{mode}-drag-{label}-ghost.png"))  # this app's window only
                overlay.header.grab().save(str(root / f"{mode}-drag-{label}-header.png"))
                if esc:
                    native.send(native.key(0x1B))
                    native.pump(0.12)
                    native.send(native.key(0x1B, up=True))
                    native.until(lambda: overlay._drag is None, f"{label}: Esc did not end the drag")
                    native.send(native.mouse(0x0004))
                elif release:
                    native.send(native.mouse(0x0004))
                    native.until(lambda: overlay._drag is None, f"{label}: drag did not end")
                native.pump(0.5)
                steady(f"{label} (done)")
                return evidence

            monitor = native.rect(header_hwnd)
            screen_left, screen_right = native.left, native.left + native.width
            mid_y = native.top + native.height // 2
            result: dict = {"baseline_work_area": list(baseline)}
            if appbar_mode:
                native.until(lambda: native.work_area() != baseline, "the AppBar did not reserve the right strip")
                right = native.work_area()
                strip = baseline[2] - right[2]
                if right[0] != baseline[0] or right[1] != baseline[1] or right[3] != baseline[3] or strip <= 0:
                    raise AssertionError(f"unexpected right reservation {baseline} -> {right}")
                result["reserved_right"] = {"work_area": list(right), "strip_width": strip}
                # 1) Esc during a drag toward the left edge: nothing changes.
                result["esc_drag"] = drag((screen_left + 150, mid_y), "esc", release=False, esc=True)
                if result["esc_drag"]["work_area_during"] != right or native.work_area() != right:
                    raise AssertionError("the work area changed while dragging or after Esc")
                if overlay._preferences.side != "right":
                    raise AssertionError("Esc changed the stored side")
                # 2) Drag to the left edge and drop.
                result["left_drag"] = drag((screen_left + 150, mid_y), "left")
                if "왼쪽 자리 확보" not in result["left_drag"]["heading"] or not result["left_drag"]["ghost_visible"]:
                    raise AssertionError(f"no left candidate shown: {result['left_drag']}")
                native.until(lambda: native.work_area()[0] != baseline[0], "the left strip was not reserved")
                native.pump(0.4)
                left = native.work_area()
                if (left[0] - baseline[0] != strip or left[2] != baseline[2] or left[1] != baseline[1]
                        or left[3] != baseline[3]):
                    raise AssertionError(f"left reservation wrong or the right strip was not released: {baseline} -> {left}")
                header = native.rect(header_hwnd)
                if abs(header[0] - baseline[0]) > 1 or abs(header[2] - header[0] - strip) > 2:
                    raise AssertionError(f"header is not on the left strip: {header}")
                if overlay._preferences.side != "left":
                    raise AssertionError("the dropped side was not stored")
                result["reserved_left"] = {"work_area": list(left), "header": list(header)}
                # 3) Drag back to the right.
                result["right_drag"] = drag((screen_right - 150, mid_y), "right")
                native.until(lambda: native.work_area() == right, "the right strip was not reserved again", 6)
                result["reserved_right_again"] = list(native.work_area())
                # 4) Leaving the mode and closing restore the work area.
                overlay.configure(OverlaySettings(placement=0, anchor="top-right"))
                native.until(lambda: native.work_area() == baseline, "floating did not restore the work area", 6)
                result["after_floating_work_area"] = list(native.work_area())
                overlay.configure(OverlaySettings(placement=2, anchor="top-right"))
                native.until(lambda: native.work_area() == right, "reserving again failed", 6)
                steady("end")
                overlay.close()
                native.until(lambda: native.work_area() == baseline, "closing did not restore the work area", 6)
                result["after_close_work_area"] = list(native.work_area())
            else:
                result["start_header"] = list(monitor)
                result["drag_left_down"] = drag((screen_left + 120, mid_y + 120), "left-down")
                header = native.rect(header_hwnd)
                if abs(header[0] - native.work_area()[0]) > 1:
                    raise AssertionError(f"the header is not flush with the left edge: {header}")
                if header[1] - monitor[1] < 100:
                    raise AssertionError(f"the header did not follow the pointer down: {monitor} -> {header}")
                if overlay._preferences.side != "left" or overlay._preferences.offset[0] != 0:
                    raise AssertionError(f"stored {overlay._preferences}")
                result["stored"] = {"anchor": overlay._preferences.anchor, "offset": list(overlay._preferences.offset)}
                result["header_after_drop"] = list(header)
                if native.work_area() != baseline:
                    raise AssertionError("edge-hide dragging changed the work area")
                # The pointer is still over the dropped header: the drop pins the panel, so it stays expanded.
                native.pump(0.6)
                if not (overlay.header.isVisible() and overlay.body.isVisible() and overlay._edge_pinned):
                    raise AssertionError("the dropped panel did not stay open under the pointer")
                # Far away the pin goes and the panel stays expanded, flush under the header.
                native.move_to(screen_right - 100, native.top + 60)
                native.pump(0.8)
                if not (overlay.body.isVisible() and overlay.header.isVisible()) or overlay._edge_pinned:
                    raise AssertionError("the panel did not stay expanded (unpinned) away from the pointer")
                header = native.rect(header_hwnd)
                body = native.rect(body_hwnd)
                if abs(body[0] - header[0]) > 1 or abs(body[1] - header[3]) > 1:
                    raise AssertionError(f"expanded body is not under the header: {header} {body}")
                # Back over the panel: both windows hide and the handle shows at the new (left) edge.
                native.move_to(header[0] + 60, header[1] + 14)
                native.until(lambda: not overlay.header.isVisible() and not overlay.body.isVisible()
                             and overlay._edge_handle.isVisible(), "the panel did not hide under the pointer")
                handle = native.rect(int(overlay._edge_handle.winId()))
                if abs(handle[0] - native.work_area()[0]) > 1 or overlay._edge_handle.glyph != "›":
                    raise AssertionError(f"the arrow handle is not at the left edge: {handle}")
                result["hide_under_pointer"] = {"handle": list(handle)}
                native.pump(0.3)
                steady("handle shown")
                expanded_before = overlay._edge_rect.getRect()
                result["esc_drag"] = drag((screen_right - 150, mid_y - 150), "esc", release=False, esc=True)
                # Esc: the panel is back where it was, expanded (the pointer is far away: the pin is already gone).
                before, after = result["esc_drag"]["start_header"], native.rect(header_hwnd)
                if overlay._edge_rect.getRect() != expanded_before:
                    raise AssertionError(f"Esc did not restore the panel: {expanded_before} -> {overlay._edge_rect}")
                if not overlay.body.isVisible() or max(abs(a - b) for a, b in zip(before, after)) > 1:
                    raise AssertionError(f"Esc did not restore the expanded panel: {before} -> {after}")
                result["drag_right"] = drag((screen_right - 150, mid_y - 150), "right")
                header = native.rect(header_hwnd)
                if abs(header[2] - native.work_area()[2]) > 1 or overlay._preferences.side != "right":
                    raise AssertionError(f"the header is not flush with the right edge: {header}")
                result["header_after_right_drop"] = list(header)
                # Far away it stays expanded; back over it hides again and the handle stands at the new edge.
                native.move_to(screen_left + 400, native.top + 60)
                native.pump(0.8)
                if not overlay.body.isVisible():
                    raise AssertionError("the dropped panel hid away from the pointer")
                native.move_to(header[0] + 60, header[1] + 14)
                native.until(lambda: not overlay.header.isVisible() and overlay._edge_handle.isVisible(),
                             "the panel did not hide under the pointer at the right edge")
                handle = native.rect(int(overlay._edge_handle.winId()))
                if abs(handle[2] - native.work_area()[2]) > 1 or overlay._edge_handle.glyph != "‹":
                    raise AssertionError(f"the arrow handle is not at the right edge: {handle}")
                result["handle_after_right_drop"] = list(handle)
                steady("end")
        finally:
            user.UnhookWinEvent(hook)
        unexpected = [handle for handle in events if handle != editor_hwnd]
        if unexpected:
            raise AssertionError(f"foreground activation events reached other windows: {unexpected}")
        result.update({"foreground_unchanged": True, "foreground_events_for_other_windows": 0,
                       "focus_losses_in_text_window": len(losses), "escape_reached_text_window": bool(escapes),
                       "not_run": ["multi-monitor AppBar moves", "mixed DPI", "Explorer restart during a drag", "RDP"]})
        print(f"PASS Windows {mode} mode drag keeps foreground and focus and the work area follows the move", flush=True)
        return result
    finally:
        overlay.close()
        editor.close()
        store.close()
        user.SetCursorPos(original_pointer.x, original_pointer.y)
        overlay._windows.restore(original_foreground, original_identity)
        if native.work_area() != baseline:
            print(f"WARNING work area not restored: {baseline} -> {native.work_area()}", flush=True)


def resize_probe(root: Path, mode: str) -> dict:
    """Phases "resize-floating", "resize-appbar" and "resize-edge" (PANEL-RESIZE.md RS-01, RS-02, RS-06, RS-08).

    A text window made by this phase has the keyboard. The panel is entered into 조작 모드 with a real click on its
    header, its inner vertical edge (and, floating and edge, the outer horizontal edge) is dragged with real pointer
    input, and Esc leaves the mode. Checked: the size follows the pointer natively, the corner point stays, the
    size is stored per monitor, in 자리 확보 the work area (SPI_GETWORKAREA) follows the new width and is given
    back at the end, and afterwards the text window has the foreground and its text field the keyboard again. While
    the panel is in 조작 모드 it holds the foreground, as always; no other window may receive it. Single monitor only.
    """
    if sys.platform != "win32":
        raise RuntimeError("The resize phases need Windows.")
    placement = {"floating": "0", "appbar": "2", "edge": "1"}[mode]
    root.mkdir(parents=True, exist_ok=True)
    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    if app.platformName() != "windows":
        raise RuntimeError("The resize phases need the Qt Windows platform.")
    native = _Native(app)
    user = native.user
    losses, escapes = [], []
    editor = QWidget(None, Qt.WindowType.Window)
    editor.setWindowTitle("ScheduleHelper resize test text window")
    line = QLineEdit()
    line.setText("한글 입력 중")
    QVBoxLayout(editor).addWidget(line)
    recorder = _Recorder(losses, escapes)
    editor.installEventFilter(recorder)
    line.installEventFilter(recorder)
    from schedule_helper.desktop_store import DesktopStore
    store = DesktopStore(Path(tempfile.mkdtemp(prefix="schedule-resize-")) / "resize.db")  # a throwaway database
    store.set_setting("overlay_placement", placement)
    store.set_setting("overlay_anchor", "top-right")
    overlay = OverlayController(lambda: None, lambda: None, lambda _: None, settings=store)
    original_foreground = int(user.GetForegroundWindow() or 0)
    original_identity = overlay._windows.identity(original_foreground) if original_foreground else None
    original_pointer = wintypes.POINT()
    user.GetCursorPos(ctypes.byref(original_pointer))
    baseline = native.work_area()
    result: dict = {"baseline_work_area": list(baseline)}
    try:
        work = app.primaryScreen().availableGeometry()
        editor.setGeometry(work.x() + 60, work.y() + 300, 420, 120)
        editor.show()
        native.pump(0.3)
        box = native.rect(int(editor.winId()))
        native.move_to((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
        native.pump(0.1)
        native.send(native.mouse(0x0002), native.mouse(0x0004))
        editor_hwnd = int(editor.winId())
        native.until(lambda: native.foreground() == editor_hwnd and line.hasFocus(), "text window did not get focus")
        overlay.update([{"id": 1, "title": "크기 조절 테스트", "due": "2030-01-01", "status": "할 일"}])
        overlay.show()
        native.until(overlay.header.isVisible, "panel did not appear")
        header_hwnd, body_hwnd = overlay._hotkey_window, overlay._body_hwnd
        events: list[int] = []
        callback_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                          wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
        user.SetWinEventHook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, callback_type,
                                        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
        user.SetWinEventHook.restype = wintypes.HANDLE
        user.UnhookWinEvent.argtypes = (wintypes.HANDLE,)

        @callback_type
        def record(_hook, _event, hwnd, _object, _child, _thread, _when):
            events.append(int(hwnd or 0))

        hook = user.SetWinEventHook(3, 3, None, record, 0, 0, 0)  # EVENT_SYSTEM_FOREGROUND
        try:
            native.pump(0.5)
            if native.foreground() != editor_hwnd:
                raise AssertionError("showing the panel took the foreground")
            if mode == "edge":
                native.until(lambda: overlay.body.isVisible(), "the edge panel did not start expanded")
            if mode == "appbar":
                native.until(lambda: native.work_area() != baseline, "the AppBar did not reserve the right strip")
            reserved = native.work_area()
            ratio = app.primaryScreen().devicePixelRatio()
            screen_left, screen_top = app.primaryScreen().geometry().x(), app.primaryScreen().geometry().y()

            def physical(point):
                return (screen_left + round((point.x() - screen_left) * ratio), screen_top + round((point.y() - screen_top) * ratio))

            def heading_point():
                header = native.rect(header_hwnd)
                local = overlay._heading.mapTo(overlay.header, overlay._heading.rect().center())
                return (header[0] + round(local.x() * (header[2] - header[0]) / overlay.header.width()),
                        header[1] + round(local.y() * (header[3] - header[1]) / overlay.header.height()))

            # Enter 조작 모드 with a real click on the header (in the edge mode the panel hides under the pointer first:
            # rest on the arrow handle until it is back, pinned, then reach the header).
            x, y = heading_point()
            native.move_to(x, y)
            native.pump(0.3)
            if mode == "edge":
                native.until(lambda: not overlay.header.isVisible() and overlay._edge_handle is not None
                             and overlay._edge_handle.isVisible(), "the edge panel did not hide under the pointer")
                handle = native.rect(int(overlay._edge_handle.winId()))
                native.move_to((handle[0] + handle[2]) // 2, (handle[1] + handle[3]) // 2)
                native.until(lambda: overlay.body.isVisible() and overlay._edge_pinned,
                             "resting on the arrow handle did not expand the panel")
                x, y = heading_point()
                native.move_to(x, y)
                native.pump(0.2)
            native.send(native.mouse(0x0002), native.mouse(0x0004))
            native.until(lambda: overlay._editing, "the click did not start 조작 모드")
            native.until(lambda: overlay.body.isVisible() and overlay._handles["bw"].isVisible(),
                         "the handles did not appear in 조작 모드")
            native.until(lambda: native.foreground() == body_hwnd, "the panel did not take the keyboard in 조작 모드")
            handles = {key: handle for key, handle in overlay._handles.items() if handle.isVisible()}
            result["handles"] = sorted(handles)
            if mode == "appbar" and any(key in handles for key in ("bh", "bc", "hh", "hc")):
                raise AssertionError(f"자리 확보 offers a height handle: {sorted(handles)}")
            if mode != "appbar" and "bh" not in handles:
                raise AssertionError(f"no height handle: {sorted(handles)}")

            def grab(handle, dx, dy, label):
                """Press on the handle's middle, move by (dx, dy) physical px in steps and release."""
                start = physical(handle.mapToGlobal(handle.rect().center()))
                native.move_to(*start)
                native.pump(0.15)
                native.send(native.mouse(0x0002))
                steps = max(6, max(abs(dx), abs(dy)) // 20)
                for step in range(1, steps + 1):
                    native.move_to(start[0] + dx * step // steps, start[1] + dy * step // steps)
                    native.pump(0.03)
                    if step == 2 and overlay._resize is None:
                        raise AssertionError(f"{label}: the resize did not start")
                native.send(native.mouse(0x0004))
                native.until(lambda: overlay._resize is None, f"{label}: the resize did not end")
                native.pump(0.4)

            before_header, before_body = native.rect(header_hwnd), native.rect(body_hwnd)
            grab(overlay._handles["bw"], -120, 0, "width")
            header, body = native.rect(header_hwnd), native.rect(body_hwnd)
            grown = (body[2] - body[0]) - (before_body[2] - before_body[0])
            if abs(grown - 120) > 4 or abs(body[2] - before_body[2]) > 1 or header[0] != body[0]:
                raise AssertionError(f"the width did not follow the pointer: {before_body} -> {body}")
            result["width_growth_px"] = grown
            if mode == "appbar":
                area = native.work_area()
                if abs((reserved[2] - area[2]) - 120) > 6 or area[1] != reserved[1]:
                    raise AssertionError(f"the work area did not follow the width: {reserved} -> {area}")
                result["work_area_follows"] = [list(reserved), list(area)]
            else:
                grab(overlay._handles["bh"], 0, 90, "height")
                header, body = native.rect(header_hwnd), native.rect(body_hwnd)
                taller = (body[3] - body[1]) - (before_body[3] - before_body[1])
                if abs(taller - 90) > 4 or header[1] != before_header[1]:
                    raise AssertionError(f"the height did not follow the pointer: {before_body} -> {body}")
                result["height_growth_px"] = taller
                if native.work_area() != baseline:
                    raise AssertionError("resizing a floating panel changed the work area")
            stored = overlay._preferences.custom_sizes
            if len(stored) != 1:
                raise AssertionError(f"the dragged size is not stored for the monitor: {stored}")
            result["stored"] = [list(item) for item in stored]
            if store.get_setting("overlay_custom_size") is None:
                raise AssertionError("the dragged size was not written to the settings")
            if any(handle not in (editor_hwnd, body_hwnd, header_hwnd) for handle in events):
                raise AssertionError(f"foreground activation reached other windows: {events}")
            # Esc ends 조작 모드; the text window gets the keyboard back.
            native.send(native.key(0x1B))
            native.pump(0.12)
            native.send(native.key(0x1B, up=True))
            native.until(lambda: not overlay._editing, "Esc did not leave 조작 모드")
            native.until(lambda: native.foreground() == editor_hwnd and line.hasFocus(),
                         "the text window did not get the keyboard back", 6)
            if any(overlay._handles[key].isVisible() for key in overlay._handles):
                raise AssertionError("handles stay after 조작 모드")
            kept = native.rect(body_hwnd)
            native.pump(0.3)
            if native.rect(body_hwnd) != kept or (kept[2] - kept[0]) - (before_body[2] - before_body[0]) < 110:
                raise AssertionError(f"the new size was not kept after leaving: {before_body} -> {kept}")
            result["after_leaving"] = list(kept)
            if mode == "appbar":
                overlay.close()
                native.until(lambda: native.work_area() == baseline, "closing did not restore the work area", 6)
                result["after_close_work_area"] = list(native.work_area())
        finally:
            user.UnhookWinEvent(hook)
        result.update({"foreground_unchanged_at_end": True, "foreground_events": len(events),
                       "escape_reached_text_window": bool(escapes),
                       "not_run": ["multi-monitor sizes", "mixed DPI", "IME composition (focus only)"]})
        print(f"PASS Windows {mode} mode resize by pointer keeps the anchor, stores the size and returns the keyboard", flush=True)
        return result
    finally:
        overlay.close()
        editor.close()
        store.close()
        user.SetCursorPos(original_pointer.x, original_pointer.y)
        overlay._windows.restore(original_foreground, original_identity)
        if native.work_area() != baseline:
            print(f"WARNING work area not restored: {baseline} -> {native.work_area()}", flush=True)


def edge_rest_probe(root: Path) -> dict:
    """Phase "edge-rest": 가장자리로 비키기 with 평소 상태 · 숨겨 두기, driven by the real mouse (SendInput).

    A text window made by this phase keeps the foreground throughout. The panel starts hidden (arrow handle only);
    the pointer resting on the handle for 1 s changes nothing; a real click on the handle opens the panel without
    activating it; moving onto the panel and then far away closes it after the delay; a real click on the test window
    (far from the panel) closes it; the header's 패널 숨기기 button closes it. Single monitor only."""
    if sys.platform != "win32":
        raise RuntimeError("The edge-rest phase needs Windows.")
    root.mkdir(parents=True, exist_ok=True)
    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    if app.platformName() != "windows":
        raise RuntimeError("The edge-rest phase needs the Qt Windows platform.")
    native = _Native(app)
    user = native.user
    losses, escapes = [], []
    editor = QWidget(None, Qt.WindowType.Window)
    editor.setWindowTitle("ScheduleHelper edge rest test text window")
    line = QLineEdit()
    line.setText("한글 입력 중")
    QVBoxLayout(editor).addWidget(line)
    recorder = _Recorder(losses, escapes)
    editor.installEventFilter(recorder)
    line.installEventFilter(recorder)
    from schedule_helper.desktop_store import DesktopStore
    store = DesktopStore(Path(tempfile.mkdtemp(prefix="schedule-edge-rest-")) / "edge-rest.db")  # throwaway settings
    store.set_setting("overlay_placement", "1")
    store.set_setting("overlay_edge_rest", "hidden")
    store.set_setting("overlay_anchor", "top-right")
    overlay = OverlayController(lambda: None, lambda: None, lambda _: None, settings=store)
    original_foreground = int(user.GetForegroundWindow() or 0)
    original_identity = overlay._windows.identity(original_foreground) if original_foreground else None
    original_pointer = wintypes.POINT()
    user.GetCursorPos(ctypes.byref(original_pointer))
    result: dict = {}
    try:
        work = app.primaryScreen().availableGeometry()
        editor.setGeometry(work.x() + 60, work.y() + 300, 420, 120)
        editor.show()
        native.pump(0.3)
        box = native.rect(int(editor.winId()))
        editor_centre = ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
        native.move_to(*editor_centre)
        native.pump(0.1)
        native.send(native.mouse(0x0002), native.mouse(0x0004))
        editor_hwnd = int(editor.winId())
        native.until(lambda: native.foreground() == editor_hwnd and line.hasFocus(), "text window did not get focus")
        losses.clear()
        overlay.update([{"id": 1, "title": "평소 숨김 테스트", "due": "2030-01-01", "status": "할 일"}])
        overlay.show()
        native.pump(0.5)

        def hidden_state():
            return (not overlay.header.isVisible() and not overlay.body.isVisible()
                    and overlay._edge_handle is not None and overlay._edge_handle.isVisible())

        def open_state():
            return overlay.header.isVisible() and overlay.body.isVisible()

        def steady(label):
            if native.foreground() != editor_hwnd or losses:
                raise AssertionError(f"{label}: focus left the text window (foreground {native.foreground()}, losses {losses})")
            if not line.hasFocus() or app.activeWindow() is not editor:
                raise AssertionError(f"{label}: the text field lost keyboard focus")

        def centre_of(hwnd):
            rect = native.rect(hwnd)
            return (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2

        def point_in_header(widget):
            """Physical screen point of ``widget`` (a child of the header), scaled like the header window."""
            header = native.rect(overlay._hotkey_window)
            local = widget.mapTo(overlay.header, widget.rect().center())
            return (header[0] + round(local.x() * (header[2] - header[0]) / overlay.header.width()),
                    header[1] + round(local.y() * (header[3] - header[1]) / overlay.header.height()))

        def click_handle_open(label):
            native.move_to(*centre_of(int(overlay._edge_handle.winId())))
            native.pump(0.2)
            native.send(native.mouse(0x0002), native.mouse(0x0004))
            native.until(open_state, f"{label}: a click on the arrow handle did not open the panel")
            native.pump(0.2)
            steady(label)

        native.until(hidden_state, "the panel did not start hidden with only the arrow handle")
        steady("start")
        # 1. Resting on the handle for a second: it only highlights.
        native.move_to(*centre_of(int(overlay._edge_handle.winId())))
        native.pump(1.0)
        if not hidden_state():
            raise AssertionError("resting the pointer on the arrow handle opened the panel")
        steady("rest on handle")
        result["rest_on_handle_stays_hidden"] = True
        # 2. A real click opens; the foreground and the text field's focus stay.
        click_handle_open("click handle")
        result["click_opens"] = True
        # 3. Onto the panel, then far away: closed after the delay.
        native.move_to(*point_in_header(overlay._heading))
        native.pump(0.6)
        if not open_state():
            raise AssertionError("the opened panel closed under the pointer")
        native.move_to(editor_centre[0], editor_centre[1] + 200)
        native.until(hidden_state, "the pointer far from the opened panel did not close it", seconds=3)
        steady("far away closes")
        result["leave_closes"] = True
        # 4. A real left click on the test window, far from the panel, closes it.
        click_handle_open("reopen for outside click")
        native.move_to(*editor_centre)
        native.pump(0.1)
        native.send(native.mouse(0x0002), native.mouse(0x0004))
        native.until(hidden_state, "a click on the test window did not close the opened panel", seconds=3)
        steady("outside click closes")
        result["outside_click_closes"] = True
        # 5. The header's 패널 숨기기 button.
        click_handle_open("reopen for the collapse button")
        collapse = overlay._collapse
        if not collapse.isVisibleTo(overlay.header) or collapse.accessibleName() != "패널 숨기기":
            raise AssertionError("the header has no 패널 숨기기 button")
        native.move_to(*point_in_header(collapse))
        native.pump(0.2)
        native.send(native.mouse(0x0002), native.mouse(0x0004))
        native.until(hidden_state, "the 패널 숨기기 button did not close the panel", seconds=3)
        steady("collapse button closes")
        result["collapse_button_closes"] = True
        if losses:
            raise AssertionError(f"the text window lost focus {len(losses)} times")
        result.update({"foreground_unchanged": True, "focus_losses_in_text_window": len(losses),
                       "not_run": ["multi-monitor", "mixed DPI", "RDP"]})
        print("PASS Windows 숨겨 두기 opens by click only, closes by leaving, outside click and the collapse button, "
              "and never takes the foreground", flush=True)
        return result
    finally:
        overlay.close()
        editor.close()
        store.close()
        user.SetCursorPos(original_pointer.x, original_pointer.y)
        overlay._windows.restore(original_foreground, original_identity)


def main(root: Path) -> None:
    evidence = _probe(root)
    # A dashboard owns additional top-level Qt windows. Its destruction must
    # not run inside the Shell/monitor test's QApplication lifetime.
    with tempfile.TemporaryDirectory(prefix="schedule-placement-yield-") as isolated:
        path = Path(isolated).resolve()
        subprocess.run([sys.executable, "-m", "windows_python.placement_smoke", "--workspace-yield", str(path)],
                       check=True, timeout=75)
        evidence["foreground"]["workspace_yield"] = json.loads((path / "workspace-yield-result.json").read_text(
            encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="schedule-placement-drag-") as isolated:
        path = Path(isolated).resolve()
        subprocess.run([sys.executable, "-m", "windows_python.placement_smoke", "--drag", str(path)],
                       check=True, timeout=90)
        evidence["drag"] = json.loads((path / "drag-result.json").read_text(encoding="utf-8"))
        for image in path.glob("drag-*.png"):  # screenshots of the panel header only
            (root / image.name).write_bytes(image.read_bytes())
    for phase in ("appbar-drag", "edge-drag"):
        with tempfile.TemporaryDirectory(prefix=f"schedule-placement-{phase}-") as isolated:
            path = Path(isolated).resolve()
            subprocess.run([sys.executable, "-m", "windows_python.placement_smoke", f"--{phase}", str(path)],
                           check=True, timeout=120)
            evidence[phase] = json.loads((path / f"{phase}-result.json").read_text(encoding="utf-8"))
            for image in path.glob("*-drag-*.png"):
                (root / image.name).write_bytes(image.read_bytes())
    with tempfile.TemporaryDirectory(prefix="schedule-placement-edge-rest-") as isolated:
        path = Path(isolated).resolve()
        subprocess.run([sys.executable, "-m", "windows_python.placement_smoke", "--edge-rest", str(path)],
                       check=True, timeout=120)
        evidence["edge-rest"] = json.loads((path / "edge-rest-result.json").read_text(encoding="utf-8"))
    for phase in ("resize-floating", "resize-appbar", "resize-edge"):
        with tempfile.TemporaryDirectory(prefix=f"schedule-placement-{phase}-") as isolated:
            path = Path(isolated).resolve()
            subprocess.run([sys.executable, "-m", "windows_python.placement_smoke", f"--{phase}", str(path)],
                           check=True, timeout=120)
            evidence[phase] = json.loads((path / f"{phase}-result.json").read_text(encoding="utf-8"))
    (root / "placement-result.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--external":
        sys.exit(external(Path(sys.argv[2]).resolve()))
    if len(sys.argv) == 3 and sys.argv[1] == "--workspace-yield":
        root = Path(sys.argv[2]).resolve()
        result = _probe(root, workspace_only=True)
        (root / "workspace-yield-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print("PASS Windows dashboard yields its panel and a genuine external click restores it without focus theft",
              flush=True)
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] == "--drag":
        root = Path(sys.argv[2]).resolve()
        result = drag_probe(root)
        (root / "drag-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] in ("--appbar-drag", "--edge-drag"):
        root = Path(sys.argv[2]).resolve()
        phase = sys.argv[1][2:]
        result = mode_drag_probe(root, phase.split("-")[0])
        (root / f"{phase}-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] == "--edge-rest":
        root = Path(sys.argv[2]).resolve()
        result = edge_rest_probe(root)
        (root / "edge-rest-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] in ("--resize-floating", "--resize-appbar", "--resize-edge"):
        root = Path(sys.argv[2]).resolve()
        phase = sys.argv[1][2:]
        result = resize_probe(root, phase.split("-")[1])
        (root / f"{phase}-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        sys.exit(0)
    if len(sys.argv) == 2:
        main(Path(sys.argv[1]).resolve())
    else:
        with tempfile.TemporaryDirectory(prefix="schedule-placement-") as location:
            main(Path(location))
