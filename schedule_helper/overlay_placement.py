"""Native AppBar layout and cross-version settings for the desktop panel."""

from __future__ import annotations

import ctypes
import json
import re
from collections.abc import Sequence
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any

DEFAULT_HOTKEY = 0x00060048  # Windows Forms Ctrl+Alt+H.
DEFAULT_QUICK_HOTKEY = 0x00020020  # Windows Forms Ctrl+Space.
PLACEMENTS = ("화면 위에 띄우기", "가장자리로 비키기", "자리 확보")
PLACEMENT_EFFECTS = ("항상 펼쳐 두고, 마우스를 올리면 반투명해집니다.",
                     "화면 가장자리에 붙여 둡니다. 마우스를 올리거나 평소 상태에 따라 화면 밖으로 숨고, 가장자리의 화살표로 다시 펼칩니다.",
                     "Windows 작업 영역을 줄여 패널 자리를 확보합니다.")
EDGE_RESTS = ("open", "hidden")  # 가장자리로 비키기: 평소 상태 (펼쳐 두기 / 숨겨 두기)
EDGE_REST_LABELS = ("펼쳐 두기", "숨겨 두기")
EDGE_REST_EFFECTS = ("평소에는 펼쳐 두고, 마우스를 올리면 화면 밖으로 숨습니다.",
                     "평소에는 화면 밖에 숨겨 두고, 가장자리의 화살표를 눌러야 펼쳐집니다.")
FILTERS = ("마감만", "전체", "우선순위", "혼합")
FILTER_EFFECTS = ("마감일이 있는 업무를 모두 보입니다. 임박·초과 업무가 먼저, 그다음 마감 순입니다.",
                  "미완료 업무를 모두 보입니다.",
                  "임박·초과 업무와, 중요도·마감·권장일이 있는 업무를 일정 수만큼 보입니다.",
                  "임박·초과 업무와, 그 밖의 업무를 일정 수만큼 보입니다.")
MAX_HOVER_TRANSPARENCY = 90  # the panel stays at least 10 % visible under the pointer

_CTRLS = (("Ctrl", 0x20000, 2), ("Alt", 0x40000, 1), ("Shift", 0x10000, 4))
_KEYS = {**{chr(key): key for key in (*range(48, 58), *range(65, 91))},
         **{f"F{number}": 0x6F + number for number in range(1, 25)},
         "Space": 0x20, "Tab": 0x09, "Esc": 0x1B, "Escape": 0x1B, "Return": 0x0D, "Enter": 0x0D,
         "Up": 0x26, "Down": 0x28, "Left": 0x25, "Right": 0x27, "Home": 0x24,
         "End": 0x23, "PgUp": 0x21, "PgDown": 0x22, "Ins": 0x2D, "Del": 0x2E,
         "Backspace": 0x08, "Pause": 0x13, "Print": 0x2C}


def parse_hotkey(sequence: str, other: int | None = None, other_name: str = "") -> int:
    """Translate a single Qt PortableText shortcut into the v7 Keys integer; ``other`` is the key it must differ from."""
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
    if modifier and key is None and sequence:
        raise ValueError(f"‘{sequence}’은 단축키로 쓸 수 없는 키입니다. 문자, 숫자 또는 기능 키(F1~F24)를 입력하세요.")
    if modifier == 0 or key is None:
        raise ValueError("Ctrl, Alt, Shift 중 둘 이상과 문자, 숫자 또는 기능 키를 입력하세요.")
    if problem := hotkey_rule_problem(modifier | key):
        raise ValueError(problem)
    if other is not None and modifier | key == other:
        raise ValueError(f"{other_name}({hotkey_text(other)})와 같은 키입니다. 다른 키를 입력하세요.")
    return modifier | key


# Keys that other programs use all the time: a global hot key on them would swallow copy, paste, close ...
_COMMON_KEYS = {"Ctrl": ("C", "V", "X", "Z", "S", "A"), "Alt": ("F4", "Tab", "Space")}


def hotkey_rule_problem(encoded: int) -> str | None:
    """Why a global key is not allowed (None when it is): two or more of Ctrl/Alt/Shift, or a safe single-modifier key."""
    names = [name for name, flag, _ in _CTRLS if encoded & flag]
    key = next((name for name, value in _KEYS.items() if value == encoded & 0xFFFF), "")
    text = "+".join((*names, key))
    if len(names) == 1 and key in _COMMON_KEYS.get(names[0], ()):
        return f"{text}는 다른 프로그램이 쓰는 키입니다. Ctrl+Alt+H처럼 수정키를 둘 이상 함께 쓰세요."
    if len(names) >= 2 or text == "Ctrl+Space" or (len(names) == 1 and key[:1] == "F" and key[1:].isdigit()):
        return None
    return ("수정키(Ctrl, Alt, Shift)를 둘 이상 함께 쓰세요. 예: Ctrl+Alt+H. "
            "하나만 쓸 수 있는 것은 Ctrl+Space와 기능 키(F1~F24) 조합뿐입니다.")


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


Rect = tuple[int, int, int, int]  # x, y, width, height in logical (Qt) pixels

ANCHORS = ("top-right", "bottom-right", "top-left", "bottom-left")
ANCHOR_LABELS = {"top-right": "오른쪽 위", "bottom-right": "오른쪽 아래", "top-left": "왼쪽 위", "bottom-left": "왼쪽 아래"}
SCREEN_RULES = ("last", "primary", "fixed")
SCREEN_RULE_LABELS = {"last": "마지막에 둔 화면", "primary": "항상 주 모니터", "fixed": "특정 모니터 고정"}
DEFAULT_ANCHOR = "top-right"
DEFAULT_OFFSET = (16, 16)
_MAX_OFFSET = 10000

# Panel size steps (logical px). 자동 is what the panel always did: 352 wide, 420 high body below the 48 px header.
PANEL_WIDTH = 352
PANEL_BODY_HEIGHT = 420
PANEL_HEADER_HEIGHT = 48
HEIGHT_STEPS = ("auto", "small", "normal", "large")
HEIGHT_LABELS = {"auto": "자동", "small": "작게", "normal": "보통", "large": "크게"}
HEIGHT_BODY_PX = {"auto": PANEL_BODY_HEIGHT, "small": 300, "normal": 520, "large": 700}
WIDTH_STEPS = ("default", "wide")
WIDTH_LABELS = {"default": "기본", "wide": "넓게"}
WIDTH_PX = {"default": PANEL_WIDTH, "wide": 480}
SIZE_KEYS = ("overlay_height", "overlay_width", "overlay_custom_size")
# Sizes set by dragging an edge (PANEL-RESIZE.md): per monitor, stored as JSON {monitor name: [width, body height]}.
MIN_PANEL_WIDTH, MAX_PANEL_WIDTH, MIN_BODY_HEIGHT = 280, 640, 200
CUSTOM_SIZE_KEY = "overlay_custom_size"


def decode_custom_sizes(raw: str | None) -> tuple[tuple[str, int, int], ...]:
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return ()
    if not isinstance(data, dict):
        return ()
    found = []
    for name, value in sorted(data.items()):
        if (isinstance(name, str) and isinstance(value, list) and len(value) == 2
                and all(isinstance(item, int) and not isinstance(item, bool) and 0 < item <= 20000 for item in value)):
            found.append((name, value[0], value[1]))
    return tuple(found)


def encode_custom_sizes(sizes: Sequence[tuple[str, int, int]]) -> str | None:
    return json.dumps({name: [width, height] for name, width, height in sorted(sizes)}, ensure_ascii=False,
                      separators=(",", ":")) if sizes else None


def custom_size_values(settings: "OverlaySettings", name: str, size: tuple[int, int] | None) -> dict[str, str | None]:
    """Settings rows that set (or, with ``size`` None, drop) one monitor's dragged size."""
    others = [item for item in settings.custom_sizes if item[0] != name]
    if size is not None:
        others.append((name, size[0], size[1]))
    return {CUSTOM_SIZE_KEY: encode_custom_sizes(others)}


def clamp_size(area: Rect, width: int, body_height: int) -> tuple[int, int]:
    """(width, body height) kept inside the limits and the work area."""
    header_height = min(PANEL_HEADER_HEIGHT, max(1, area[3] // 4))
    most_width = max(1, min(MAX_PANEL_WIDTH, area[2]))
    most_body = max(1, area[3] - header_height - 24)
    return (max(min(MIN_PANEL_WIDTH, most_width), min(width, most_width)),
            max(min(MIN_BODY_HEIGHT, most_body), min(body_height, most_body)))


@dataclass(frozen=True)
class ScreenInfo:
    """One monitor as the placement math sees it. ``handle`` is the QScreen when there is one."""

    name: str
    geometry: Rect
    available: Rect
    ratio: float = 1.0
    primary: bool = False
    handle: Any = field(default=None, compare=False, hash=False, repr=False)


@dataclass(frozen=True)
class MonitorRef:
    """A remembered monitor: its device name, and its position and size for when the name is not found."""

    name: str
    geometry: Rect

    def encode(self) -> str:
        return ",".join(map(str, self.geometry)) + "|" + self.name

    @classmethod
    def of(cls, screen: ScreenInfo) -> "MonitorRef":
        return cls(screen.name, screen.geometry)

    @classmethod
    def decode(cls, raw: str | None) -> "MonitorRef | None":
        if not raw or "|" not in raw:
            return None
        numbers, name = raw.split("|", 1)
        try:
            geometry = tuple(int(part) for part in numbers.split(","))
        except ValueError:
            return None
        if len(geometry) != 4 or geometry[2] <= 0 or geometry[3] <= 0 or not name:
            return None
        return cls(name, geometry)


def _decode_offset(raw: str | None) -> tuple[int, int]:
    parts = (raw or "").split(",")
    if len(parts) == 2 and all(part.isascii() and part.isdigit() and len(part) <= 5 for part in parts):
        offset = int(parts[0]), int(parts[1])
        if max(offset) <= _MAX_OFFSET:
            return offset
    return DEFAULT_OFFSET


def _stored_hotkey(raw, default: int) -> int:
    try:
        value = int(raw)
    except (ValueError, TypeError):
        return default
    return default if value & ~0x7FFFF or not value & 0x70000 or not 0 < value & 0xFFFF <= 0xFE else value


@dataclass(frozen=True)
class OverlaySettings:
    """``side`` is kept for older readers and is always the left/right half of ``anchor``."""

    placement: int = 0
    content: int = 3
    side: str = "right"
    hotkey: int = DEFAULT_HOTKEY
    quick_hotkey: int = DEFAULT_QUICK_HOTKEY
    hover_transparency: int = 85
    preparation_limit: int = 5
    anchor: str = ""
    offset: tuple[int, int] = DEFAULT_OFFSET
    screen_rule: str = "last"
    monitor: MonitorRef | None = None
    return_original: bool = True
    height_step: str = "auto"
    width_step: str = "default"
    custom_sizes: tuple[tuple[str, int, int], ...] = ()  # (monitor name, width, body height) set by dragging an edge
    edge_rest: str = "open"  # 가장자리로 비키기: "open" (펼쳐 두기) or "hidden" (숨겨 두기); not part of position_key

    def custom_size(self, name: str | None) -> tuple[int, int] | None:
        return next(((width, height) for item, width, height in self.custom_sizes if item == name), None)

    def __post_init__(self):
        side = self.side if self.side in ("left", "right") else "right"
        anchor = self.anchor if self.anchor in ANCHORS else f"top-{side}"
        object.__setattr__(self, "anchor", anchor)
        object.__setattr__(self, "side", anchor.rsplit("-", 1)[1])
        if self.edge_rest not in EDGE_RESTS:
            object.__setattr__(self, "edge_rest", "open")
        if self.height_step not in HEIGHT_STEPS:
            object.__setattr__(self, "height_step", "auto")
        if self.width_step not in WIDTH_STEPS:
            object.__setattr__(self, "width_step", "default")

    @classmethod
    def read(cls, store):
        if store is None:
            return cls()
        placement = store.get_setting("overlay_placement", "0")
        content = store.get_setting("overlay_content", "3")
        side = store.get_setting("overlay_side", "right")
        hotkey = _stored_hotkey(store.get_setting("overlay_hotkey", str(DEFAULT_HOTKEY)), DEFAULT_HOTKEY)
        quick_hotkey = _stored_hotkey(store.get_setting("overlay_quick_hotkey", str(DEFAULT_QUICK_HOTKEY)),
                                      DEFAULT_QUICK_HOTKEY)
        if hotkey == quick_hotkey:  # two actions on one key cannot both be registered: the defaults win
            hotkey, quick_hotkey = DEFAULT_HOTKEY, DEFAULT_QUICK_HOTKEY
        raw_transparency = store.get_setting("overlay_hover_transparency", "85")
        try:
            transparency = int(raw_transparency)
        except (TypeError, ValueError):
            transparency = 85
        limit = store.get_setting("overlay_preparation_limit", "5")
        limit = int(limit) if limit.isascii() and limit.isdigit() and len(limit) <= 2 else 5
        # Migration: without overlay_anchor the old left/right choice is the matching top corner.
        anchor = store.get_setting("overlay_anchor", "")
        rule = store.get_setting("overlay_screen_rule", "last")
        return cls(placement=int(placement) if placement in ("0", "1", "2") else 0,
                   content=int(content) if content in ("0", "1", "2", "3") else 3,
                   side=side if side in ("left", "right") else "right", hotkey=hotkey, quick_hotkey=quick_hotkey,
                   hover_transparency=min(transparency, MAX_HOVER_TRANSPARENCY) if 0 <= transparency <= 100 else 85,
                   preparation_limit=max(1, limit),
                   anchor=anchor if anchor in ANCHORS else "",
                   offset=_decode_offset(store.get_setting("overlay_offset")),
                   screen_rule=rule if rule in SCREEN_RULES else "last",
                   monitor=MonitorRef.decode(store.get_setting("overlay_monitor")),
                   return_original=store.get_setting("overlay_return_original", "1") != "0",
                   height_step=store.get_setting("overlay_height", "auto"),
                   width_step=store.get_setting("overlay_width", "default"),
                   custom_sizes=decode_custom_sizes(store.get_setting(CUSTOM_SIZE_KEY)),
                   edge_rest=store.get_setting("overlay_edge_rest", "open"))

    @property
    def position_key(self) -> tuple:
        """Everything that decides where the panel goes."""
        return (self.placement, self.anchor, self.offset, self.screen_rule, self.monitor, self.return_original,
                self.height_step, self.width_step, self.custom_sizes)


def anchor_values(anchor: str) -> dict[str, str]:
    """Settings rows that store a corner (``overlay_side`` is written too so that older builds still read it)."""
    return {"overlay_anchor": anchor, "overlay_side": anchor.rsplit("-", 1)[1]}


POSITION_KEYS = ("overlay_anchor", "overlay_side", "overlay_offset", "overlay_screen_rule", "overlay_monitor",
                 "overlay_return_original")


def position_text(settings: OverlaySettings) -> str:
    """Short description of the placement settings other than the monitor memory (for 기본값 복원)."""
    text = ANCHOR_LABELS[settings.anchor]
    if settings.offset != DEFAULT_OFFSET:
        text += f" · 간격 {settings.offset[0]}, {settings.offset[1]}px"
    if settings.screen_rule != "last":
        text += " · " + SCREEN_RULE_LABELS[settings.screen_rule]
    if not settings.return_original:
        text += " · 원래 화면으로 복귀 끔"
    if settings.monitor is not None:
        text += " · 기억한 화면 있음"
    if settings.height_step != "auto":
        text += f" · 높이 {HEIGHT_LABELS[settings.height_step]}"
    if settings.width_step != "default":
        text += f" · 너비 {WIDTH_LABELS[settings.width_step]}"
    if settings.custom_sizes:
        text += " · 크기 직접 지정"
    return text


def size_text(settings: OverlaySettings) -> str:
    text = f"높이 {HEIGHT_LABELS[settings.height_step]} · 너비 {WIDTH_LABELS[settings.width_step]}"
    return text + " · 직접 지정 있음" if settings.custom_sizes else text


def panel_size(area: Rect, settings: OverlaySettings | None = None, screen_name: str | None = None) -> tuple[int, int, int]:
    """(width, header height, body height) in logical pixels for a work area; never larger than the area.

    ``screen_name`` selects that monitor's dragged size, which replaces the size steps there.
    """
    settings = settings or OverlaySettings()
    header_height = min(PANEL_HEADER_HEIGHT, max(1, area[3] // 4))
    custom = settings.custom_size(screen_name)
    if custom is not None:
        width, body = clamp_size(area, *custom)
        return width, header_height, body
    width = min(WIDTH_PX[settings.width_step], area[2])
    return width, header_height, min(HEIGHT_BODY_PX[settings.height_step], max(1, area[3] - header_height - 24))


def screen_values(settings: OverlaySettings, screen: ScreenInfo) -> dict[str, str | None]:
    """Settings rows for "show the panel on this screen" (menu, settings picture)."""
    values: dict[str, str | None] = {"overlay_monitor": MonitorRef.of(screen).encode()}
    if settings.screen_rule == "primary":
        values["overlay_screen_rule"] = None  # picking a screen means "last used" again
    return values


# -- screen choice and placement math (pure: no Qt, so that monitor layouts can be faked in tests) ----------------
def _primary(screens: Sequence[ScreenInfo]) -> ScreenInfo:
    return next((screen for screen in screens if screen.primary), screens[0])


def find_monitor(screens: Sequence[ScreenInfo], ref: MonitorRef | None) -> ScreenInfo | None:
    """The remembered monitor by device name, else by exact position and size."""
    if ref is None:
        return None
    return (next((screen for screen in screens if screen.name == ref.name), None)
            or next((screen for screen in screens if screen.geometry == ref.geometry), None))


def screen_at(screens: Sequence[ScreenInfo], x: int, y: int) -> ScreenInfo | None:
    return next((screen for screen in screens
                 if screen.geometry[0] <= x < screen.geometry[0] + screen.geometry[2]
                 and screen.geometry[1] <= y < screen.geometry[1] + screen.geometry[3]), None)


def resolve_screen(screens: Sequence[ScreenInfo], rule: str, monitor: MonitorRef | None, *,
                   current: ScreenInfo | None = None, point: tuple[int, int] | None = None) -> ScreenInfo:
    """Pick the screen for the panel.

    last: the remembered monitor if present, else the primary one. Before anything is remembered, the screen the
    panel already stands on, else the one under ``point`` (today's behaviour), else the primary one.
    primary: always the primary monitor. fixed: the chosen monitor if present, else the primary one.
    """
    primary = _primary(screens)
    if rule == "primary":
        return primary
    found = find_monitor(screens, monitor)
    if rule == "fixed" or monitor is not None:
        return found or primary
    if current is not None:
        kept = find_monitor(screens, MonitorRef.of(current))
        if kept is not None:
            return kept
    return (screen_at(screens, *point) if point else None) or primary


def place_panel(area: Rect, size: tuple[int, int], anchor: str, offset: tuple[int, int]) -> tuple[int, int]:
    """Top-left of a panel of ``size`` placed ``offset`` from the anchor corner, always fully inside ``area``.

    The clamp never touches the stored offsets: a work area that shrinks and grows back gives the same spot again.
    """
    left, top, width, height = area
    panel_width, panel_height = size
    x = left + offset[0] if anchor.endswith("left") else left + width - panel_width - offset[0]
    y = top + offset[1] if anchor.startswith("top") else top + height - panel_height - offset[1]
    return (max(left, min(x, left + width - panel_width)), max(top, min(y, top + height - panel_height)))


def screen_number(screens: Sequence[ScreenInfo], screen: ScreenInfo) -> int:
    """The N of "화면 N": the Windows display number when every screen has a unique one, else the list position."""
    matches = [re.search(r"DISPLAY(\d+)\s*$", item.name, re.IGNORECASE) for item in screens]
    if all(matches) and len({int(match.group(1)) for match in matches}) == len(screens):
        return int(matches[list(screens).index(screen)].group(1))
    return list(screens).index(screen) + 1


def screen_label(screens: Sequence[ScreenInfo], screen: ScreenInfo) -> str:
    width, height = round(screen.geometry[2] * screen.ratio), round(screen.geometry[3] * screen.ratio)
    text = f"화면 {screen_number(screens, screen)} · {width}×{height}"
    return text + " · 주 모니터" if screen.primary else text


def placement_summary(screens: Sequence[ScreenInfo], screen: ScreenInfo | None, anchor: str) -> str:
    where = ANCHOR_LABELS[anchor]
    return f"화면 {screen_number(screens, screen)} · {where}" if screen is not None and screen in screens else where


def select_tasks(tasks: tuple, mode: int, group, preparation_limit=5) -> list:
    def due_group(task):
        return group(task[2], task[3])

    ordered = sorted(tasks, key=lambda task: (due_group(task), task[2] or "9999", -task[4], task[0]))
    urgent = [task for task in ordered if due_group(task) <= 2]
    if mode == 0:
        return [task for task in ordered if due_group(task) <= 2 or task[2]]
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

    def home(self, hwnd: int) -> None:
        """Put the registered header back onto its strip (a dragged preview may be on another monitor).

        ``reserve`` finds the monitor from the header window, so it must stand on the reserved one first.
        """
        if self._hwnd == hwnd and self._area:
            left, top, right, bottom = self._area
            self.user32.SetWindowPos(hwnd, None, left, top, right - left, max(1, bottom - top), 0x0214)

    def place(self, hwnd: int, x: int, y: int, width: int, height: int) -> bool:
        # Explicit native pixel rectangles avoid mixing Qt DIPs and AppBar physical bounds.
        return bool(self.user32.SetWindowPos(hwnd, None, x, y, width, height, 0x0214))
