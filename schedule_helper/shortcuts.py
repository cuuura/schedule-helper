"""The shortcut registry: every keyboard shortcut of the app in one list (Qt-free, so the settings, the windows and the tests agree).

Each entry names the action, its default key, where it works (``global``: over other programs, ``window``: anywhere in the main
window, ``view``: only on one screen) and whether the user may change it. A changed key is stored as the setting
``shortcut:<id>`` (absent = default). The two global keys keep their older settings (``overlay_hotkey``, ``overlay_quick_hotkey``;
``storage``), so nothing is stored twice.
"""
from __future__ import annotations

from dataclasses import dataclass

from .overlay_placement import DEFAULT_HOTKEY, DEFAULT_QUICK_HOTKEY, OverlaySettings, hotkey_text

SETTING_PREFIX = "shortcut:"
GLOBAL, WINDOW, VIEW = "global", "window", "view"
SCOPE_LABELS = {GLOBAL: "전역", WINDOW: "창", VIEW: "화면"}


@dataclass(frozen=True)
class Shortcut:
    id: str
    label: str
    default: str  # shown text; for a fixed entry with several keys, the keys are in ``keys``
    scope: str
    configurable: bool = False
    view: str = ""  # the screen a ``view`` shortcut works on
    storage: str = ""  # an older setting that already holds this key (global keys)
    keys: tuple[str, ...] = ()  # the single keys a fixed entry occupies (for conflict checks)

    @property
    def where(self) -> str:
        return {GLOBAL: "전역 · 다른 프로그램 위에서도", WINDOW: "창 · 업무 비서 창 안", VIEW: f"{self.view} 화면"}[self.scope]


TABS = (("통합 현황", "dashboard"), ("달력", "calendar"), ("업무 진행판", "board"), ("일자별 업무", "daily"),
        ("브리핑", "briefing"), ("연간 업무", "annual"), ("업무 기록", "records"), ("학사 일정", "academic"))
TAB_IDS = {name: f"tab.{key}" for name, key in TABS}
SETTINGS_ID, DAY_PREV, DAY_NEXT = "settings.open", "day.prev", "day.next"
HIDE_PANEL, QUICK_INPUT = "panel.hide", "input.quick"

ENTRIES: tuple[Shortcut, ...] = (
    Shortcut(HIDE_PANEL, "패널 숨김·표시", hotkey_text(DEFAULT_HOTKEY), GLOBAL, True, storage="overlay_hotkey"),
    Shortcut(QUICK_INPUT, "빠른 입력 열기", hotkey_text(DEFAULT_QUICK_HOTKEY), GLOBAL, True, storage="overlay_quick_hotkey"),
    *(Shortcut(TAB_IDS[name], f"{name} 열기", f"Ctrl+{number}", WINDOW, True)
      for number, (name, _) in enumerate(TABS, 1)),
    Shortcut(SETTINGS_ID, "설정 열기", "Ctrl+,", WINDOW, True),
    Shortcut(DAY_PREV, "이전 날", "Alt+Left", VIEW, True, view="일자별 업무"),
    Shortcut(DAY_NEXT, "다음 날", "Alt+Right", VIEW, True, view="일자별 업무"),
    # Fixed: standard or accessibility keys, listed so a changed key never collides with them.
    Shortcut("undo", "방금 변경 되돌리기 (변경 취소가 보이는 동안)", "Ctrl+Z", WINDOW, keys=("Ctrl+Z",)),
    Shortcut("paste", "붙여넣기 (입력 창·붙여넣기 창)", "Ctrl+V", WINDOW, keys=("Ctrl+V",)),
    Shortcut("voice.toggle", "음성 입력 시작·종료 (음성 입력을 켠 경우)", "Ctrl+Shift+F9", GLOBAL, keys=("Ctrl+Shift+F9",)),
    Shortcut("voice.talk", "음성 입력 누르고 말하기 (음성 입력을 켠 경우)", "Ctrl+Shift+F10", GLOBAL, keys=("Ctrl+Shift+F10",)),
    Shortcut("day.escape", "달력으로 돌아가기", "Esc", VIEW, view="일자별 업무", keys=("Esc",)),
    Shortcut("calendar.move", "날짜 칸 이동", "방향키", VIEW, view="달력", keys=("Left", "Right", "Up", "Down")),
    Shortcut("calendar.month", "이전·다음 달", "PageUp / PageDown", VIEW, view="달력", keys=("PageUp", "PageDown")),
    Shortcut("calendar.today", "오늘로 이동", "Home", VIEW, view="달력", keys=("Home",)),
    Shortcut("calendar.open", "선택한 날 열기", "Enter", VIEW, view="달력", keys=("Enter",)),
    Shortcut("board.open", "업무 상세 열기", "Enter", VIEW, view="업무 진행판", keys=("Enter",)),
    Shortcut("task.menu", "업무 메뉴 열기", "Menu / Shift+F10", WINDOW, keys=("Menu", "Shift+F10")),
    Shortcut("academic.delete", "선택한 학사 일정 삭제", "Delete", VIEW, view="학사 일정", keys=("Delete",)),
    Shortcut("input.send", "빠른 입력 전송", "Enter", VIEW, view="빠른 입력", keys=("Enter",)),
    Shortcut("panel.operate", "상시 패널 조작 모드", "Esc, 방향키, Enter", VIEW, view="상시 패널", keys=("Esc",)),
)
BY_ID = {item.id: item for item in ENTRIES}
CONFIGURABLE = tuple(item for item in ENTRIES if item.configurable)

_MODIFIERS = ("Ctrl", "Alt", "Shift", "Meta")
_ALIASES = {"control": "Ctrl", "ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "meta": "Meta", "win": "Meta",
            "escape": "Esc", "esc": "Esc", "return": "Enter", "enter": "Enter", "del": "Delete", "delete": "Delete",
            "pgup": "PageUp", "pageup": "PageUp", "pgdown": "PageDown", "pagedown": "PageDown"}
# Keys other programs and Windows own; a window shortcut on them would swallow copy, paste, closing ...
FORBIDDEN = ("Ctrl+C", "Ctrl+X", "Ctrl+A", "Ctrl+S", "Ctrl+Z", "Ctrl+V", "Ctrl+Y", "Alt+F4", "Alt+Tab", "Alt+Space",
             "Ctrl+Alt+Delete", "Ctrl+Shift+Esc", "Meta+L")


def normalize(text: str) -> str:
    """One spelling for a key: modifiers in Ctrl, Alt, Shift, Meta order, key names like Qt's PortableText ('' when empty)."""
    parts = [part.strip() for part in (text or "").split("+") if part.strip()]
    if not parts:
        return ""
    names = [_ALIASES.get(part.casefold(), part) for part in parts]
    modifiers = [name for name in _MODIFIERS if name in names[:-1]]
    key = names[-1]
    if len(key) == 1:
        key = key.upper()
    elif key.casefold() not in {value.casefold() for value in _ALIASES.values()}:
        key = key[:1].upper() + key[1:]
    return "+".join((*modifiers, key))


def display(text: str) -> str:
    """The key as people read it in a tooltip: arrow keys as arrows."""
    return normalize(text).replace("Left", "←").replace("Right", "→")


def stored_key(store, shortcut: Shortcut) -> str | None:
    """The user's key for a window shortcut when one is saved and still allowed, else None (the default applies)."""
    if not shortcut.configurable or shortcut.storage:
        return None
    value = normalize(store.get_setting(SETTING_PREFIX + shortcut.id) or "")
    return value if value and not window_key_problem(value) else None


def key_of(store, identifier: str) -> str:
    """The key now in force for ``identifier`` (normalized)."""
    shortcut = BY_ID[identifier]
    if shortcut.storage:
        settings = OverlaySettings.read(store)
        return normalize(hotkey_text(settings.hotkey if identifier == HIDE_PANEL else settings.quick_hotkey))
    return stored_key(store, shortcut) or normalize(shortcut.default)


def all_keys(store) -> dict[str, str]:
    return {item.id: key_of(store, item.id) for item in ENTRIES}


def window_key_problem(key: str) -> str | None:
    """Why ``key`` cannot be a window or screen shortcut (None when it can): one key, a modifier or an F key, nothing reserved."""
    key = normalize(key)
    if not key:
        return "키를 입력하세요."
    parts = key.split("+")
    last, modifiers = parts[-1], parts[:-1]
    if any(part not in _MODIFIERS for part in modifiers) or last in _MODIFIERS:
        return "수정키(Ctrl, Alt, Shift)와 키 하나를 입력하세요."
    is_function = len(last) > 1 and last[0] == "F" and last[1:].isdigit()
    if not is_function and not ({"Ctrl", "Alt", "Meta"} & set(modifiers)):
        return "Ctrl 또는 Alt와 함께 쓰세요. 글자·숫자 한 키만 쓰면 입력을 방해합니다. 기능 키(F1~F24)는 단독으로 쓸 수 있습니다."
    if key in FORBIDDEN:
        return f"{key}는 Windows나 다른 기능이 쓰는 키입니다. 다른 키를 입력하세요."
    return None


def conflict(identifier: str, key: str, keys: dict[str, str]) -> Shortcut | None:
    """The other shortcut that already holds ``key``: any shortcut, except two ``view`` shortcuts of different screens."""
    me, wanted = BY_ID[identifier], normalize(key)
    for other in ENTRIES:
        if other.id == identifier:
            continue
        if me.scope == VIEW and other.scope == VIEW and me.view != other.view:
            continue
        held = {normalize(item) for item in other.keys} if other.keys else {keys.get(other.id, normalize(other.default))}
        if wanted in held:
            return other
    return None


def problem(identifier: str, key: str, keys: dict[str, str]) -> str | None:
    """Why ``key`` cannot be saved for the window or screen shortcut ``identifier`` (None when it can)."""
    reason = window_key_problem(key)
    if reason:
        return reason
    other = conflict(identifier, key, keys)
    if other is not None:
        return f"{display(key)}은(는) ‘{other.label}’({other.where})에서 이미 씁니다. 다른 키를 입력하세요."
    return None


def tooltip(keys: dict[str, str], identifier: str, text: str) -> str:
    """``text (key)`` with the key now in force (``keys`` is :func:`all_keys`)."""
    return f"{text} ({display(keys[identifier])})"
