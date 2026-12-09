"""Capture every main screen + settings category at 3 sizes (widget.grab, windows platform)."""
import sw_harness as H
from sw_harness import *
from ui_ids import SETTINGS_CATEGORIES, show_settings_category

env = H.build()
w = env.win
SIZES = [(1240, 760), (900, 760), (1240, 620)]
for sz in SIZES:
    w.resize(*sz); flush()
    note("INFO", f"size {sz} -> {w.size().width()}x{w.size().height()}  min={w.minimumSizeHint().width()}x{w.minimumSizeHint().height()}")
    tag = f"{sz[0]}x{sz[1]}"
    for key in ("dashboard", "calendar", "board", "daily", "briefing", "annual", "records", "review", "materials"):
        nav(env, key)
        H.grab(w, f"scr-{key}-{tag}")
    nav(env, "settings")
    for cat in SETTINGS_CATEGORIES:
        show_settings_category(w, cat); flush()
        H.grab(w, f"set-{cat}-{tag}")
H.finish()
