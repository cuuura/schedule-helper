"""Color themes and light/dark mode.

Every color the UI uses comes from here, by token name. Screens never write a hex value of their own:
- Qt style sheets write ``@token@`` (lowercase) and go through ``css()`` / ``styled()``;
- painting code calls ``color("token")`` (a QColor) or ``hex_("token")`` each time it paints.
``tests/test_theme.py`` fails when a hex color appears in a screen module outside this file.

Themes: 기본(standard), 숲(forest), 노을(sunset) are shared by both editions; 초롱(chorong) exists only in the
Chorong Edition and is not even listed in the Standard Edition. Each theme has a light and a dark table with the
same keys. Mode is 밝게(light), 어둡게(dark) or Windows 따르기(system).

Choice is stored in the work DB (settings ``ui_theme``, ``ui_mode``, ``ui_sparkle``) and mirrored to QSettings so
the startup loading window, which shows before the DB opens, can read it.
"""

import re
import weakref

from . import edition as _edition

SHARED = ("standard", "forest", "sunset")
LABELS = {"standard": "기본", "forest": "숲", "sunset": "노을", "chorong": "초롱"}
DESCRIPTIONS = {"standard": "남색·파랑", "forest": "초록", "sunset": "주황", "chorong": "자두 보라·베리 분홍"}
EDITION_ONLY = {"chorong": _edition.CHORONG}
MODES = ("light", "dark", "system")
MODE_LABELS = {"light": "밝게", "dark": "어둡게", "system": "Windows 따르기"}
SETTING_THEME, SETTING_MODE, SETTING_SPARKLE = "ui_theme", "ui_mode", "ui_sparkle"
_QSETTINGS = ("ScheduleHelper", "ScheduleHelper")


def _mix(a, b, t):
    """a blended toward b by t (0..1), as #rrggbb."""
    a, b = a.lstrip("#"), b.lstrip("#")
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * (1 - t) + int(b[i:i + 2], 16) * t):02x}" for i in (0, 2, 4))


# Status families keep their meaning in every theme (late = red, due soon = amber, done = green, waiting/info = blue);
# only their brightness changes between light and dark.
_STATUS = {
    "light": {"danger_bg": "#fbe3e1", "danger_ink": "#962e28", "danger_line": "#b42318",
              "warning_bg": "#fff6e5", "warning_ink": "#794710", "warning_line": "#d08a00", "warning_border": "#f0d29a",
              "success_bg": "#e3f3ea", "success_ink": "#175a30", "success_line": "#1b6248",
              "info_bg": "#e8eff7", "info_ink": "#254769", "info_line": "#3d78b6",
              "holiday_bg": "#fdf0f0", "holiday_ink": "#b03a3a"},
    "dark": {"danger_bg": "#3a1c1f", "danger_ink": "#ff9e9e", "danger_line": "#e05555",
             "warning_bg": "#3a2c12", "warning_ink": "#ffcd7a", "warning_line": "#e0a030", "warning_border": "#6b5222",
             "success_bg": "#16301f", "success_ink": "#8fdcaa", "success_line": "#3fa068",
             "info_bg": "#1b2c40", "info_ink": "#9cc6f2", "info_line": "#5b9ad8",
             "holiday_bg": "#341c1f", "holiday_ink": "#ff9e9e"},
}

# Seeds per theme and mode; the full table is derived in _build so every theme has the same keys.
_SEEDS = {
    "standard": {
        "light": dict(bg="#f3f6fa", surface="#ffffff", ink="#20334c", ink_strong="#172b43", ink_muted="#54667b",
                      line="#d0dae5", primary="#2563a6", accent="#245c97", focus="#3d78b6", rail="#172c47",
                      rail_end="#172c47", nav_active="#1f5fa8", today_bg="#e8f4ee", today_pill="#1f6b4a"),
        "dark": dict(bg="#121a24", surface="#1a2533", ink="#e3eaf3", ink_strong="#f2f6fa", ink_muted="#9aabbf",
                     line="#2c3a4c", primary="#336fb0", accent="#336fb0", focus="#6fa8e8", rail="#0c141e",
                     rail_end="#0c141e", nav_active="#8fbdf0", today_bg="#17352a", today_pill="#267550"),
    },
    "forest": {
        "light": dict(bg="#f4f8f5", surface="#ffffff", ink="#1f3328", ink_strong="#183025", ink_muted="#5f6f66",
                      line="#d3e2d8", primary="#2f7a55", accent="#2f7a55", focus="#3d7a5a", rail="#1f4a36",
                      rail_end="#2f6b4f", nav_active="#2f7a55", today_bg="#e6f3fa", today_pill="#2f6b8a"),
        "dark": dict(bg="#111a15", surface="#18241e", ink="#e2efe7", ink_strong="#f1f8f3", ink_muted="#9fb5a8",
                     line="#2a3a31", primary="#2f7a55", accent="#2f7a55", focus="#7fcca2", rail="#0d1a13",
                     rail_end="#163024", nav_active="#a8d9bd", today_bg="#183040", today_pill="#2f7a9a"),
    },
    "sunset": {
        "light": dict(bg="#fbf6f1", surface="#ffffff", ink="#3a2618", ink_strong="#33200f", ink_muted="#8a5a3c",
                      line="#ecdccd", primary="#a14d1c", accent="#a14d1c", focus="#c06a2a", rail="#6b2e14",
                      rail_end="#a14d1c", nav_active="#a14d1c", today_bg="#fff3df", today_pill="#a14d1c"),
        "dark": dict(bg="#1b130e", surface="#241a13", ink="#f5e8dc", ink_strong="#fff6ee", ink_muted="#c4a58c",
                     line="#3b2c20", primary="#a14d1c", accent="#a14d1c", focus="#ffb37a", rail="#2a140a",
                     rail_end="#4f2410", nav_active="#ffc08f", today_bg="#3a2a12", today_pill="#a85320"),
    },
    "chorong": {
        "light": dict(bg="#faf5fc", surface="#ffffff", ink="#3b2453", ink_strong="#3b2453", ink_muted="#7a5a93",
                      line="#e6d3ec", primary="#a8448f", accent="#8a4fc8", focus="#8a4fc8", rail="#5a3486",
                      rail_end="#a8448f", nav_active="#8a3c86", today_bg="#fdeef6", today_pill="#a8448f"),
        "dark": dict(bg="#1a1222", surface="#231830", ink="#f1e6f6", ink_strong="#fbf3ff", ink_muted="#b9a2c9",
                     line="#3a2a48", primary="#b14e98", accent="#8a4fc8", focus="#d9a6ff", rail="#3a2058",
                     rail_end="#6a2a5c", nav_active="#e6b3ff", today_bg="#3a1d33", today_pill="#a8448f"),
    },
}

# The Standard light table reproduces the look before themes existed, value for value where it had one.
_STANDARD_LIGHT = {
    "surface_alt": "#f7f9fc", "surface_header": "#eef3f8", "surface_hover": "#f2f6fb", "surface_pressed": "#e4ecf5",
    "line_strong": "#aebfd2", "line_soft": "#e3e9f0", "ink_soft": "#263f5b", "ink_disabled": "#566881",
    "disabled_bg": "#edf2f7", "primary_hover": "#1f5490", "primary_pressed": "#1a4878", "selection_bg": "#e1edfa",
    "selection_ink": "#173e69", "selection_line": "#b6cde6", "link": "#205889", "tooltip_bg": "#fffaf0",
    "weekend_bg": "#f4f7fb", "rail_sub": "#d8e4f1", "chip_bg": "#e1e8f1", "chip_ink": "#33475e",
}

# Decorative sparkle colors (Chorong only; other themes never paint sparkles).
SPARKLE = ("#ff8fb7", "#ffcf6b", "#8fd0ff", "#b48cff")


def _build(key, mode):
    s = _SEEDS[key][mode]
    dark = mode == "dark"
    t = dict(s)
    t.update({
        "surface_alt": _mix(s["surface"], s["bg"], 0.6),
        "surface_header": _mix(s["bg"], s["line"], 0.35 if dark else 0.25),
        "surface_hover": _mix(s["surface"], s["primary"], 0.10 if dark else 0.05),
        "surface_pressed": _mix(s["surface"], s["primary"], 0.18 if dark else 0.10),
        "line_strong": _mix(s["line"], s["ink_muted"], 0.45),
        "line_soft": _mix(s["line"], s["surface"], 0.4),
        "ink_soft": _mix(s["ink"], s["ink_strong"], 0.5),
        "ink_disabled": _mix(s["ink_muted"], s["surface"], 0.08),
        "disabled_bg": _mix(s["surface"], s["bg"], 0.5) if dark else _mix(s["bg"], s["line"], 0.2),
        "primary_hover": _mix(s["primary"], "#000000", 0.12 if not dark else 0.08),
        "primary_pressed": _mix(s["primary"], "#000000", 0.24) if not dark else _mix(s["primary"], "#000000", 0.15),
        "primary_ink": "#ffffff",
        "selection_bg": _mix(s["surface"], s["accent"], 0.28 if dark else 0.13),
        "selection_ink": _mix(s["ink_strong"], s["accent"], 0.15) if dark else _mix(s["accent"], "#000000", 0.35),
        "selection_line": _mix(s["surface"], s["accent"], 0.5 if dark else 0.35),
        "link": s["nav_active"],
        "tooltip_bg": _mix(s["surface"], "#fff3d0", 0.0 if dark else 0.35),
        "weekend_bg": _mix(s["surface"], s["bg"], 0.8) if not dark else _mix(s["bg"], s["surface"], 0.4),
        "rail_ink": "#ffffff",
        "rail_sub": _mix("#ffffff", s["rail_end"], 0.12),
        "chip_bg": _mix(s["surface"], s["accent"], 0.22 if dark else 0.10),
        "chip_ink": s["ink_soft"] if "ink_soft" in s else _mix(s["ink"], s["ink_strong"], 0.5),
        "shadow": "#000000",
        "overlay_bg": s["surface"],
        "scrim": "#000000",
    })
    t.update(_STATUS[mode])
    if key == "standard" and mode == "light":
        t.update(_STANDARD_LIGHT)
    return t


TABLES = {key: {mode: _build(key, mode) for mode in ("light", "dark")} for key in _SEEDS}
TOKENS = tuple(sorted(TABLES["standard"]["light"]))


def available(edition=None):
    """Themes the user can pick in this edition, in menu order (Chorong's own theme only in that edition)."""
    edition = edition or _edition.current()
    return SHARED + tuple(k for k, only in EDITION_ONLY.items() if only == edition)


def default_theme(edition=None):
    return "chorong" if (edition or _edition.current()) == _edition.CHORONG else "standard"


def usable(key, edition=None):
    """A stored theme this edition cannot show (Chorong theme in Standard) falls back to 기본 without being erased."""
    return key if key in available(edition) else "standard"


# ---- current state ----------------------------------------------------------------------------------------------
_state = {"theme": None, "mode": "light", "pref_mode": "light", "sparkle": True}
_styled = []  # (weakref to widget, template)
_bus = None


def current_key():
    return _state["theme"] or usable(default_theme())


def current_mode():
    """Resolved mode: 'light' or 'dark' (system already looked up)."""
    return _state["mode"]


def preferred_mode():
    return _state["pref_mode"]


def sparkle_enabled():
    return current_key() == "chorong" and _state["sparkle"]


def table():
    return TABLES[current_key()][current_mode()]


def hex_(name):
    return table()[name]


def color(name, alpha=None):
    from PySide6.QtGui import QColor

    value = QColor(table()[name])
    if alpha is not None:
        value.setAlpha(alpha)
    return value


def mix(a, b, t):
    """Blend two tokens (or a token and a #hex) for in-between shades; returns #rrggbb."""
    look = table()
    return _mix(look.get(a, a), look.get(b, b), t)


_TOKEN = re.compile(r"@([a-z][a-z0-9_]*)(?:~([a-z][a-z0-9_]*)~(\d{1,3})|%(\d{1,3}))?@")


def _rgba(value, percent):
    value = value.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{round(int(percent) * 255 / 100)})"


def css(template):
    """Fill placeholders in a style sheet. Unknown lowercase names raise, so typos fail tests.

    ``@primary@`` the token; ``@surface~primary~12@`` surface blended 12% toward primary;
    ``@shadow%30@`` the token at 30% opacity (rgba)."""
    look = table()

    def fill(match):
        name, toward, amount, alpha = match.groups()
        value = look[name]
        if toward:
            return _mix(value, look[toward], int(amount) / 100)
        if alpha:
            return _rgba(value, alpha)
        return value

    return _TOKEN.sub(fill, template)


def styled(widget, template):
    """Set a style sheet built from tokens and redo it whenever the theme changes."""
    widget.setStyleSheet(css(template))
    _styled[:] = [(ref, tpl) for ref, tpl in _styled if ref() is not None and ref() is not widget]
    _styled.append((weakref.ref(widget), template))
    return widget


def bus():
    """A QObject with ``changed`` (emitted after every switch); repaint or rebuild colors on it."""
    global _bus
    if _bus is None:
        from PySide6.QtCore import QObject, Signal

        class _Bus(QObject):
            changed = Signal()

        _bus = _Bus()
    return _bus


def _resolve_mode(pref, app=None):
    if pref in ("light", "dark"):
        return pref
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        app = app or QApplication.instance()
        return "dark" if app is not None and app.styleHints().colorScheme() == Qt.ColorScheme.Dark else "light"
    except Exception:
        return "light"


def read_preferences(store=None):
    """(theme, mode preference, sparkle) from the DB when given, else from QSettings, else edition defaults."""
    theme, mode, sparkle = None, None, None
    if store is not None:
        try:
            theme, mode, sparkle = (store.get_setting(SETTING_THEME), store.get_setting(SETTING_MODE),
                                    store.get_setting(SETTING_SPARKLE))
        except Exception:
            pass
    if theme is None or mode is None:
        try:
            from PySide6.QtCore import QSettings

            q = QSettings(*_QSETTINGS)
            theme = theme or q.value("ui/theme", None)
            mode = mode or q.value("ui/mode", None)
            sparkle = sparkle if sparkle is not None else q.value("ui/sparkle", None)
        except Exception:
            pass
    import os

    override = os.environ.get("SCHEDULEHELPER_THEME", "")  # development and snapshots: "chorong" or "forest:dark"
    if override:
        key, _, wanted = override.partition(":")
        theme, mode = (key or theme), (wanted or mode)
    theme = usable(theme if theme in TABLES else default_theme())
    mode = mode if mode in MODES else "light"
    sparkle = str(sparkle) != "0"
    return theme, mode, sparkle


def save_preferences(store, theme_key, mode, sparkle):
    """Write the choice to the DB (when given) and mirror it for the loading window."""
    if store is not None:
        store.set_setting(SETTING_THEME, theme_key)
        store.set_setting(SETTING_MODE, mode)
        store.set_setting(SETTING_SPARKLE, "1" if sparkle else "0")
    try:
        from PySide6.QtCore import QSettings

        q = QSettings(*_QSETTINGS)
        q.setValue("ui/theme", theme_key)
        q.setValue("ui/mode", mode)
        q.setValue("ui/sparkle", "1" if sparkle else "0")
    except Exception:
        pass


def select(theme_key=None, mode=None, sparkle=None, app=None):
    """Switch the live look. Missing arguments keep their current value. Returns True when anything changed."""
    before = (current_key(), _state["mode"], _state["sparkle"])
    if theme_key is not None:
        _state["theme"] = usable(theme_key)
    if mode is not None:
        _state["pref_mode"] = mode if mode in MODES else "light"
    if sparkle is not None:
        _state["sparkle"] = bool(sparkle)
    _state["mode"] = _resolve_mode(_state["pref_mode"], app)
    changed = before != (current_key(), _state["mode"], _state["sparkle"])
    if changed:  # restyling every live widget is slow; an unchanged look needs none of it
        _restyle()
        if _bus is not None:
            _bus.changed.emit()
    return changed


def _restyle():
    alive = []
    for ref, template in _styled:
        widget = ref()
        if widget is None:
            continue
        try:
            widget.setStyleSheet(css(template))
        except RuntimeError:  # the C++ object is gone
            continue
        alive.append((ref, template))
    _styled[:] = alive


def follow_system(app):
    """Re-resolve 'Windows 따르기' when Windows switches between light and dark apps."""
    def changed(*_):
        if _state["pref_mode"] == "system":
            select(app=app)

    app.styleHints().colorSchemeChanged.connect(changed)


def set_dark_title_bar(widget, dark=None):
    """Windows 10 1809+/11: dark caption for a top-level window. No-op elsewhere or on failure."""
    import sys

    if sys.platform != "win32":
        return False
    try:
        import ctypes

        hwnd = int(widget.winId())
        value = ctypes.c_int(1 if (current_mode() == "dark" if dark is None else dark) else 0)
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (20; 19 before Windows 10 20H1)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                return True
    except Exception:
        pass
    return False
