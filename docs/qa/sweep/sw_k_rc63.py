"""K (RC63): SW-03 / SW-10 on the real windows platform: horizontal scroll at 900 px and at the minimum width."""
import sw_harness as H
from sw_harness import *
from PySide6.QtWidgets import QScrollArea
from ui_ids import show_settings_category

env = H.build()
w = env.win
w.show(); flush()
w.resize(100, 600); flush()
note("INFO", f"minimumSizeHint={w.minimumSizeHint()} width={w.width()}")


def overflow():
    return [(a.objectName(), a.horizontalScrollBar().maximum()) for a in w.findChildren(QScrollArea)
            if a.isVisible() and a.horizontalScrollBar().maximum() > 0]


for key in ("dashboard", "calendar", "board", "daily"):
    nav(env, key)
    note("RESULT", f"min-width {key}: overflow={overflow()}")
nav(env, "settings")
for width in (900, w.minimumSizeHint().width()):
    w.resize(width, 744); flush()
    for cat in ("general", "categories", "habits", "ai", "backup"):
        show_settings_category(w, cat); flush()
        note("RESULT", f"settings {cat} @{w.width()}: overflow={overflow()}")
        grab(w, f"rc63-set-{cat}-{w.width()}")
H.finish()
