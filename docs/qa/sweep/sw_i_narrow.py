"""I: narrowest window (minimum size) captures for board / calendar / settings pages."""
import sw_harness as H
from sw_harness import *
from ui_ids import show_settings_category

env = H.build()
w = env.win
w.resize(520, 600); flush()
note("INFO", f"size={w.size()} min={w.minimumSize()} hint={w.minimumSizeHint()}")
for key in ("dashboard", "board", "daily", "materials"):
    nav(env, key)
    note("INFO", f"{key}: window {w.width()}x{w.height()}")
    grab(w, f"narrow-{key}")
    if key == "board":
        note("INFO", f"lane widths={[r.parentWidget().width() for r in w._dashboard_board_rows.values()]} hscroll={[r.horizontalScrollBar().maximum() for r in w._dashboard_board_rows.values()]}")
nav(env, "settings")
for cat in ("categories", "habits", "ai", "backup"):
    show_settings_category(w, cat); flush()
    grab(w, f"narrow-set-{cat}")
w.show_day_tasks(TODAY); flush()
w.day_popup.resize(380, 300); flush()
grab(w.day_popup, "narrow-daypopup")
H.finish()
