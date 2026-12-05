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

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from schedule_helper.overlay_placement import OverlaySettings, _MonitorInfo
from schedule_helper.qt_overlay import OverlayController


def external(root: Path) -> int:
    app = QApplication([sys.argv[0]])
    screen = QWidget()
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


def main(root: Path) -> None:
    if sys.platform != "win32":
        raise RuntimeError("The placement regression needs an interactive Windows Shell.")
    root.mkdir(parents=True, exist_ok=True)
    for name in ("external-hwnd.txt", "external-click.txt", "placement-result.json"):
        (root / name).unlink(missing_ok=True)
    app = QApplication([sys.argv[0]])
    if app.platformName() != "windows":
        raise RuntimeError("The placement regression needs the Qt Windows platform.")
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    user.GetWindowRect.restype = wintypes.BOOL
    user.GetForegroundWindow.argtypes = ()
    user.GetForegroundWindow.restype = wintypes.HWND
    user.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
    user.SetCursorPos.restype = wintypes.BOOL
    user.mouse_event.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t)
    user.mouse_event.restype = None
    user.keybd_event.argtypes = (wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t)
    user.keybd_event.restype = None

    overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
    child = subprocess.Popen([sys.executable, "-m", "windows_python.placement_smoke", "--external", str(root)])

    def tick_until(condition, label: str, seconds: float = 5):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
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

    def measure(monitor):
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if not overlay._windows.win.GetMonitorInfoW(monitor, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return info.work.left, info.work.top, info.work.right, info.work.bottom

    try:
        external_hwnd = tick_until(read_hwnd, "external Qt window did not appear", 20)
        bounds = rect(external_hwnd)
        click_at((bounds.left + bounds.right) // 2, (bounds.top + bounds.bottom) // 2)
        tick_until(lambda: (foreground() == external_hwnd and click_count() >= 1),
                   "could not give the external test window real foreground input")

        overlay.update([{"id": 1, "title": "작업 영역 테스트", "due": "2030-01-01", "status": "할 일"}])
        overlay.show()
        tick_until(lambda: overlay.body.isVisible(), "floating body did not appear")
        if foreground() != external_hwnd:
            raise AssertionError("passive overlay took focus from the external window")
        body = rect(overlay._body_hwnd)
        if not overlay._windows.win.SetWindowPos(external_hwnd, None, body.left - 180, body.top - 15,
                                                body.right - body.left + 210, body.bottom - body.top + 55, 0x0014):
            raise ctypes.WinError(ctypes.get_last_error())
        before_click = click_count()
        click_at((body.left + body.right) // 2, (body.top + body.bottom) // 2)
        tick_until(lambda: (click_count() == before_click + 1 and foreground() == external_hwnd),
                   "click over the passive body did not reach the separate Windows process")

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

        monitor = overlay._windows.win.MonitorFromWindow(overlay._hotkey_window, 2)
        baseline = measure(monitor)
        overlay.configure(OverlaySettings(placement=2))
        reserved = tick_until(lambda: (area if (area := measure(monitor))[2] < baseline[2] else None),
                              "AppBar did not reserve right-side Windows work area")
        if not overlay._appbar.registered or reserved[0] != baseline[0]:
            raise AssertionError("AppBar registered on the wrong side")
        overlay.close()
        tick_until(lambda: measure(monitor) == baseline, "closing Python AppBar did not release work area")
        evidence = {"baseline": baseline, "reserved": reserved, "released": measure(monitor),
                    "external_clicks": click_count(), "foreground_restored": True}
        (root / "placement-result.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        print("PASS Windows native AppBar work-area reservation/release, passive click-through and focus restoration", flush=True)
    finally:
        overlay.close()
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=10)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--external":
        sys.exit(external(Path(sys.argv[2]).resolve()))
    if len(sys.argv) == 2:
        main(Path(sys.argv[1]).resolve())
    else:
        with tempfile.TemporaryDirectory(prefix="schedule-placement-") as location:
            main(Path(location))
