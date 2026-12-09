import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from harness import *
from PySide6.QtWidgets import QLabel
store, w = make()
def errs(e): return [l.text() for l in e.findChildren(QLabel) if l.text() and ("확인" in l.text() or "하세요" in l.text() or "입력" in l.text())]
for label, text in [("newline", "제목\n줄바꿈"), ("tab", "탭\t포함"), ("zwsp", "제로​폭"), ("nbsp", "비 공백"), ("bom", "﻿BOM시작"),
                    ("ctrl", "제어\x07문자"), ("bidi", "RTL‮뒤집기"), ("lone-surrogate-ish", "이모\U0001F600"), ("only-emoji", "😀"), ("dots", "..."), ("slash", "a/b\\c"),
                    ("fullwidth-space", "　　전각공백제목　"), ("rtl", "שלום")]:
    w.open_quick_entry(); app.processEvents(); e = w.entry
    child(e, "manual.name").setText(text); save_btn(e).click(); app.processEvents()
    got = [t["title"] for t in store.tasks()]
    log(label, "popup open:", e.isVisible(), "errs:", errs(e) if e.isVisible() else "-", "stored:", [repr(g) for g in got[-1:]] if not e.isVisible() else "-")
    if e.isVisible(): e.reject()
# 200 char limit by typing
w.open_quick_entry(); e = w.entry; n = child(e, "manual.name"); n.setFocus()
QTest.keyClicks(n, "가" * 210); log("typed 210 -> len", len(n.text()), "any notice:", errs(e))
# whitespace title shown trimmed? exact 200 chars + trailing spaces
n.setText("나" * 199 + " "); save_btn(e).click(); log("199+space stored len", [len(t["title"]) for t in store.tasks()][-1:])
