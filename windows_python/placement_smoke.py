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

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QPushButton, QSizePolicy, QVBoxLayout, QWidget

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
        temporary.replace(root / "external-click.txt")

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
        try:
            return int((root / "external-hwnd.txt").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return 0

    def click_count() -> int:
        try:
            return int((root / "external-click.txt").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return 0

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
    if len(sys.argv) == 2:
        main(Path(sys.argv[1]).resolve())
    else:
        with tempfile.TemporaryDirectory(prefix="schedule-placement-") as location:
            main(Path(location))
