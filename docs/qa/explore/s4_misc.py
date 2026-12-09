import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from harness import *
from PySide6.QtWidgets import QLabel, QComboBox, QToolButton, QCalendarWidget, QStatusBar
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtCore import QDate
from datetime import date, timedelta
from unittest.mock import patch
import schedule_helper.qt_common as qc

def popup(w, **k):
    w.open_quick_entry(**k); app.processEvents(); return w.entry
def name(e): return child(e, "manual.name")
def due(e): return child(e, "manual.due")
store, w = make()

# IME composition + Enter
e = popup(w); n = name(e); n.setFocus()
n.setText("회의")
ev = QInputMethodEvent("ㅈ", []); app.sendEvent(n, ev)
log("a1 composing", n.composing, repr(n.text()))
QTest.keyClick(n, Qt.Key_Return); app.processEvents()
log("a2 Enter during composition -> popup visible", e.isVisible(), titles(store), "composing", n.composing, repr(n.text()))
e.reject()

# Enter on chip / combo
e = popup(w); name(e).setText("칩엔터")
chip = next(c for c in e.findChildren(QPushButton) if c.objectName() == "manual.chip")
chip.setFocus(); QTest.keyClick(chip, Qt.Key_Return); app.processEvents()
log("b1 Enter on chip: registered?", [t for t in titles(store) if t[0] == "칩엔터"], "popup visible", e.isVisible(), "due field", due(e).text())
if e.isVisible(): e.reject()
e = popup(w); name(e).setText("콤보엔터"); c = child(e, "manual.importance"); c.setFocus(); QTest.keyClick(c, Qt.Key_Return); app.processEvents()
log("b2 Enter on importance combo: registered", [t for t in titles(store) if t[0] == "콤보엔터"], e.isVisible())
if e.isVisible(): e.reject()
# Tab order from the title
e = popup(w); order = []
name(e).setFocus()
for _ in range(14):
    f = app.focusWidget(); order.append((f.objectName() or f.accessibleName() or f.text() if hasattr(f, "text") else type(f).__name__) if f else None)
    QTest.keyClick(f or e, Qt.Key_Tab); app.processEvents()
log("c1 tab order:", order)
e.reject()

# calendar picker with garbage in date field
e = popup(w); due(e).setText("엉뚱한 글")
picker = next(b for b in e.findChildren(QToolButton) if b.accessibleName() == "마감일 달력 열기")
try:
    picker.menu().aboutToShow.emit(); log("d1 calendar selected", picker.menu().findChild(QCalendarWidget).selectedDate().toString())
except Exception as x: log("d1 ERR", x)
e.reject()

# paste newline into date then submit
e = popup(w); name(e).setText("개행날짜"); due(e).setText("2027-01-05\n"); save_btn(e).click()
log("d2 date with trailing newline ->", [t for t in titles(store) if t[0] == "개행날짜"], e.isVisible())
if e.isVisible(): e.reject()
e = popup(w); name(e).setText("전각날짜"); due(e).setText("２０２７-０１-０５"); save_btn(e).click()
log("d3 full-width digits ->", [t for t in titles(store) if t[0] == "전각날짜"], e.isVisible())
if e.isVisible(): e.reject()
e = popup(w); name(e).setText("한글날짜"); due(e).setText("2027년 1월 5일"); save_btn(e).click()
log("d4 2027년 1월 5일 ->", [t for t in titles(store) if t[0] == "한글날짜"])
e = popup(w); name(e).setText("점날짜"); due(e).setText("2027.1.5"); save_btn(e).click()
log("d5 2027.1.5 ->", [t for t in titles(store) if t[0] == "점날짜"], e.isVisible())
if e.isVisible(): e.reject()
e = popup(w); name(e).setText("제목\n줄바꿈"); save_btn(e).click()
log("d6 title w/ newline ->", [t[0] for t in titles(store) if "줄바꿈" in t[0]])
e = popup(w); name(e).setText("탭\t포함 ​제로폭"); save_btn(e).click()
log("d7 tab/zero-width ->", [repr(t[0]) for t in titles(store) if "포함" in t[0]])
e = popup(w); name(e).setText("<b>html</b> & '따옴표' \"; DROP TABLE tasks;--"); save_btn(e).click()
log("d8 markup/sql ->", [t[0] for t in titles(store) if "html" in t[0]])

# memo limits
e = popup(w); name(e).setText("메모제한"); child(e, "manual.memoToggle").click(); m = child(e, "manual.memo")
m.setText("메" * 5000); log("e1 memo len kept", len(m.text()), "maxLength", m.maxLength()); save_btn(e).click()
log("e1 saved memo len", [len(t.get("memo") or "") for t in store.tasks() if t["title"] == "메모제한"])
# memo toggled off with text: still saved?
e = popup(w); name(e).setText("메모접기"); tg = child(e, "manual.memoToggle"); tg.click(); child(e, "manual.memo").setText("숨겨진 메모"); tg.click()
log("e2 memo hidden:", child(e, "manual.memo").isHidden()); save_btn(e).click()
log("e2 memo saved though collapsed:", [t.get("memo") for t in store.tasks() if t["title"] == "메모접기"])

# undo behaviours
e = popup(w); name(e).setText("취소대상"); save_btn(e).click()
tid = next(t["id"] for t in store.tasks() if t["title"] == "취소대상")
from schedule_helper.command_store import CommandService
tx = CommandService(store).recent_task_change(tid)["transaction"]
store.update_task(tid, title="사용자가 고친 제목") if hasattr(store, "update_task") else log("no update_task")
w.undo_task_change(tx); app.processEvents()
log("f1 undo after edit ->", [t["title"] for t in store.tasks() if t["id"] == tid], "dialogs", DIALOGS[-1:])
w.undo_task_change(tx); log("f2 second undo -> dialogs", DIALOGS[-1:], len(store.tasks()))
# register 2 in a row: undo of first no longer reachable
e = popup(w); name(e).setText("연속1"); save_btn(e).click(); b1 = w.task_undo_button
e = popup(w); name(e).setText("연속2"); save_btn(e).click(); b2 = w.task_undo_button
log("f3 consecutive: old button replaced", b1 is not b2)
# hidden main -> any feedback?
w.hide(); app.processEvents()
e = popup(w); name(e).setText("숨은메인"); save_btn(e).click(); app.processEvents()
log("g1 main hidden, overlay none: statusbar visible", w.statusBar().isVisible(), "undo btn visible", w.task_undo_button.isVisible() if w.task_undo_button else None, "tray/overlay", w.overlay)
w.show()
# bar auto-hide: statusbar message of other thing?
QTest.qWait(5300); app.processEvents()
log("g2 after 5s undo btn", w.task_undo_button, "statusbar visible", w.statusBar().isVisible())

# chips staleness across midnight
e = popup(w)
chips = {c.text(): c for c in e.findChildren(QPushButton) if c.objectName() == "manual.chip"}
with patch("schedule_helper.qt_common.current_day", return_value=date.today() + timedelta(days=1)):
    pass
log("h1 chips fixed at popup creation (오늘 tooltip)", chips["오늘"].toolTip(), "today is", date.today())
e.reject()
log("DIALOGS", DIALOGS)
