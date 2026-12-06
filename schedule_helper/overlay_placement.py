"""Native AppBar layout and cross-version settings for the desktop panel."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

DEFAULT_HOTKEY = 0x00060048  # Windows Forms Ctrl+Alt+H.
PLACEMENTS = ("화면 위에 띄우기", "가장자리 접힘", "자리 확보")
FILTERS = ("마감만", "전체", "우선순위", "혼합")

_CTRLS = (("Ctrl", 0x20000, 2), ("Alt", 0x40000, 1), ("Shift", 0x10000, 4))
_KEYS = {**{chr(key): key for key in (*range(48, 58), *range(65, 91))},
         **{f"F{number}": 0x6F + number for number in range(1, 25)},
         "Space": 0x20, "Tab": 0x09, "Escape": 0x1B, "Return": 0x0D,
         "Up": 0x26, "Down": 0x28, "Left": 0x25, "Right": 0x27, "Home": 0x24,
         "End": 0x23, "PgUp": 0x21, "PgDown": 0x22, "Ins": 0x2D, "Del": 0x2E,
         "Backspace": 0x08, "Pause": 0x13, "Print": 0x2C}


def parse_hotkey(sequence: str) -> int:
    """Translate a single Qt PortableText shortcut into the v7 Keys integer."""
    sequence = sequence.strip()
    modifier = 0
    while "+" in sequence:
        component, tail = sequence.split("+", 1)
        found = next((flag for name, flag, _ in _CTRLS if name.casefold() == component.casefold()), None)
        if found is None or modifier & found:
            raise ValueError("Ctrl, Alt, Shift 조합과 키 하나를 입력하세요.")
        modifier |= found
        sequence = tail
    key = next((code for name, code in _KEYS.items() if sequence.casefold() == name.casefold()), None)
    if modifier == 0 or key is None:
        raise ValueError("Ctrl, Alt, Shift 중 하나와 문자, 숫자 또는 기능 키를 입력하세요.")
    if modifier | key == 0x20020:
        raise ValueError("Ctrl+Space는 빠른 입력에서 사용합니다.")
    return modifier | key


def hotkey_text(encoded: int) -> str:
    modifier_names = [name for name, flag, _ in _CTRLS if encoded & flag]
    key = next((name for name, value in _KEYS.items() if value == encoded & 0xFFFF), "")
    return "+".join((*modifier_names, key)) if key else ""


def hotkey_native(encoded: int) -> tuple[int, int]:
    modifiers = 0x4000  # MOD_NOREPEAT
    for _, flag, native in _CTRLS:
        if encoded & flag:
            modifiers |= native
    return modifiers, encoded & 0xFFFF


@dataclass(frozen=True)
class OverlaySettings:
    placement: int = 0
    content: int = 3
    side: str = "right"
    hotkey: int = DEFAULT_HOTKEY
    hover_transparency: int = 85
    preparation_limit: int = 5

    @classmethod
    def read(cls, store):
        if store is None:
            return cls()
        placement = store.get_setting("overlay_placement", "0")
        content = store.get_setting("overlay_content", "3")
        side = store.get_setting("overlay_side", "right")
        raw = store.get_setting("overlay_hotkey", str(DEFAULT_HOTKEY))
        try:
            hotkey = int(raw)
            if hotkey & ~0x7FFFF or not hotkey & 0x70000 or not 0 < hotkey & 0xFFFF <= 0xFE or hotkey == 0x20020:
                hotkey = DEFAULT_HOTKEY
        except (ValueError, TypeError):
            hotkey = DEFAULT_HOTKEY
        raw_transparency = store.get_setting("overlay_hover_transparency", "85")
        try:
            transparency = int(raw_transparency)
        except (TypeError, ValueError):
            transparency = 85
        limit = store.get_setting("overlay_preparation_limit", "5")
        limit = int(limit) if limit.isascii() and limit.isdigit() and len(limit) <= 2 else 5
        return cls(int(placement) if placement in ("0", "1", "2") else 0,
                   int(content) if content in ("0", "1", "2", "3") else 3,
                   side if side in ("left", "right") else "right", hotkey,
                   transparency if 0 <= transparency <= 100 else 85, limit)


def select_tasks(tasks: tuple, mode: int, group, preparation_limit=5) -> list:
    def due_group(task):
        return group(task[2], task[3])

    ordered = sorted(tasks, key=lambda task: (due_group(task), task[2] or "9999", -task[4], task[0]))
    urgent = [task for task in ordered if due_group(task) <= 2]
    if mode == 0:
        return urgent
    if mode == 1:
        return ordered
    regular = [task for task in ordered if due_group(task) > 2]
    def planning_day(task):
        start = task[5] if len(task) > 5 else ""
        finish = task[8] if len(task) > 8 else ""
        return start or finish

    def preparation_key(task):
        return (planning_day(task) or "9999", -task[4], task[2] or "9999", task[0])
    if mode == 2:
        regular = [task for task in regular if task[4] > 0 or task[2] or planning_day(task)]
        regular.sort(key=preparation_key)
    else:
        regular.sort(key=lambda task: (due_group(task), preparation_key(task)))
    return urgent + regular[:preparation_limit]


class _MonitorInfo(ctypes.Structure):
    _fields_ = (("cbSize", wintypes.DWORD), ("monitor", wintypes.RECT),
                ("work", wintypes.RECT), ("flags", wintypes.DWORD))


class _AppBarData(ctypes.Structure):
    _fields_ = (("size", wintypes.DWORD), ("hwnd", wintypes.HWND), ("callback", wintypes.UINT),
                ("edge", wintypes.UINT), ("rect", wintypes.RECT), ("parameter", wintypes.LPARAM))


class WindowsAppBar:
    """Reserve a vertical Windows Shell strip on the monitor nearest the header."""

    def __init__(self, user32):
        self.user32 = user32
        self.shell = ctypes.WinDLL("shell32", use_last_error=True)
        self.shell.SHAppBarMessage.argtypes = (wintypes.DWORD, ctypes.POINTER(_AppBarData))
        self.shell.SHAppBarMessage.restype = ctypes.c_size_t
        user32.RegisterWindowMessageW.argtypes = (wintypes.LPCWSTR,)
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(_MonitorInfo))
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        self.callback = user32.RegisterWindowMessageW("ScheduleHelper.Python.AppBar.Position")
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self._hwnd = 0
        self._area = None

    @property
    def registered(self):
        return bool(self._hwnd)

    def _data(self, hwnd, side="right"):
        return _AppBarData(ctypes.sizeof(_AppBarData), hwnd, self.callback, 0 if side == "left" else 2)

    def forget(self):
        self._hwnd = 0
        self._area = None

    def remove(self):
        if self._hwnd:
            data = self._data(self._hwnd)
            try:
                self.shell.SHAppBarMessage(1, ctypes.byref(data))
            finally:
                self.forget()

    def reserve(self, hwnd: int, side: str, width: int) -> tuple[int, int, int, int] | None:
        if not self.callback or not hwnd:
            return None
        monitor = self.user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if not monitor or not self.user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            self.remove()
            return None
        data = self._data(hwnd, side)
        if self._hwnd != hwnd:
            self.remove()
            if not self.shell.SHAppBarMessage(0, ctypes.byref(data)):  # ABM_NEW
                return None
            self._hwnd = hwnd
        data.rect = info.monitor
        if not self.shell.SHAppBarMessage(2, ctypes.byref(data)):  # ABM_QUERYPOS
            self.remove()
            return None
        width = min(width, info.monitor.right - info.monitor.left)
        if side == "left":
            data.rect.right = data.rect.left + width
        else:
            data.rect.left = data.rect.right - width
        desired = (data.rect.left, data.rect.top, data.rect.right, data.rect.bottom)
        if desired != self._area:
            if not self.shell.SHAppBarMessage(3, ctypes.byref(data)):  # ABM_SETPOS
                self.remove()
                return None
            desired = (data.rect.left, data.rect.top, data.rect.right, data.rect.bottom)
        self._area = desired
        left, top, right, bottom = desired
        if right <= left or bottom <= top:
            self.remove()
            return None
        return left, top, right - left, bottom - top

    def place(self, hwnd: int, x: int, y: int, width: int, height: int) -> bool:
        # Explicit native pixel rectangles avoid mixing Qt DIPs and AppBar physical bounds.
        return bool(self.user32.SetWindowPos(hwnd, None, x, y, width, height, 0x0214))
