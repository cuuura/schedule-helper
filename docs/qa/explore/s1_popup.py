import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from harness import *
from datetime import timedelta
from schedule_helper.display_text import current_day

def popup(w, **k):
    w.open_quick_entry(**k); app.processEvents(); return w.entry
def name(e): return child(e, "manual.name")
def due(e): return child(e, "manual.due")

# 1 empty title + Enter, spaces only
store, w = make()
e = popup(w)
QTest.keyClick(name(e), Qt.Key_Return); app.processEvents()
check("A1", "empty Enter keeps popup open", e.isVisible())
err = [l.text() for l in e.findChildren(type(e.findChild(__import__('PySide6.QtWidgets').QtWidgets.QLabel))) if l.text()]
log("   errors:", err)
name(e).setText("     "); QTest.keyClick(name(e), Qt.Key_Return)
check("A2", "spaces only not registered", store.tasks() == [] and e.isVisible())
grab(e, "A2-spaces.png")

# 2 dates
cases = ["다음주", "12/32", "2025-02-30", "내일 3시", "내일", "모레", "다음주 월요일", "   ", "2026-12-9", "12/9", "2020-01-01", "2032-01-01", "12월 25일", "1/5"]
for c in cases:
    DIALOGS.clear()
    e = popup(w); name(e).setText("날짜 " + c); due(e).setText(c)
    QTest.keyClick(due(e), Qt.Key_Return); app.processEvents()
    t = [x for x in store.tasks() if x["title"] == "날짜 " + c]
    msg = [l.text() for l in e.findChildren(__import__('PySide6.QtWidgets').QtWidgets.QLabel) if "마감" in l.text() and l.text()]
    log(f"B  due={c!r} -> registered={bool(t)} due={t[0]['due'] if t else None} popupVisible={e.isVisible()} dialogs={DIALOGS} err={msg}")
    if e.isVisible(): e.reject()
    app.processEvents()

# 3 long title / emoji
e = popup(w)
long = "가" * 300
name(e).setText(long)
log("C1 len after setText", len(name(e).text()))
save_btn(e).click()
log("C1 registered titles len", [len(t["title"]) for t in store.tasks() if t["title"].startswith("가")])
e = popup(w); name(e).setText("😀🎉 이모지 업무 👨‍👩‍👧"); save_btn(e).click()
log("C2", [t["title"] for t in store.tasks() if "이모지" in t["title"]])

# 4 time without date
e = popup(w); name(e).setText("시각만"); child(e, "manual.dueTime").setText("3시"); save_btn(e).click()
log("D1 invalid time '3시' visible=", e.isVisible())
child(e, "manual.dueTime").setText("9:5"); save_btn(e).click(); log("D2 '9:5' visible=", e.isVisible())
child(e, "manual.dueTime").setText("25:00"); save_btn(e).click(); log("D3 '25:00' visible=", e.isVisible())
child(e, "manual.dueTime").setText("15:30"); save_btn(e).click(); log("D4 '15:30' without date visible=", e.isVisible())
if e.isVisible(): e.reject()

# 5 chips then clear
e = popup(w); name(e).setText("칩 해제")
chips = {c.text(): c for c in e.findChildren(QPushButton) if c.objectName() == "manual.chip"}
chips["내일"].click(); due(e).clear(); child(e, "manual.dueTime").setText("10:00")
save_btn(e).click(); log("E1 time kept after date cleared -> visible", e.isVisible())
child(e, "manual.dueTime").clear(); save_btn(e).click()
log("E2", [(t["title"], t["due"], t["due_time"]) for t in store.tasks() if t["title"] == "칩 해제"])

# 6 double click register fast
store2, w2 = make()
e = popup(w2); name(e).setText("더블클릭")
b = save_btn(e); b.click(); b.click(); QTest.mouseDClick(b, Qt.LeftButton); app.processEvents()
log("F1 double-click ->", titles(store2), DIALOGS[-2:])
# Enter then Enter again
e = popup(w2); name(e).setText("엔터연타")
QTest.keyClick(name(e), Qt.Key_Return); QTest.keyClick(name(e), Qt.Key_Return); app.processEvents()
log("F2 ->", [t for t in titles(store2) if t[0] == "엔터연타"])

# 7 register then undo twice
store3, w3 = make()
e = popup(w3); name(e).setText("취소테스트"); save_btn(e).click()
ub = w3.task_undo_button
log("G1 undo button present", ub is not None)
ub.click();
try: ub.click()
except RuntimeError as x: log("G1 second click on deleted", x)
app.processEvents()
log("G1 tasks after undo", titles(store3), "undo btn:", getattr(w3, "task_undo_button", None))
log("G1 dialogs", DIALOGS[-2:])
# register again and Ctrl+Z
e = popup(w3); name(e).setText("취소테스트2"); save_btn(e).click()
QTest.keyClick(w3, Qt.Key_Z, Qt.ControlModifier); app.processEvents()
log("G2 Ctrl+Z ->", titles(store3))

# 8 same task twice
DIALOGS.clear(); ANSWER["q"] = QMessageBox.No
for i in range(2):
    e = popup(w3); name(e).setText("같은업무"); due(e).setText("2027-01-05"); save_btn(e).click()
log("H1 dup answered No ->", [t for t in titles(store3) if t[0] == "같은업무"], DIALOGS[-2:], "popup visible", e.isVisible())
ANSWER["q"] = QMessageBox.Yes
if e.isVisible(): e.reject()
# dup with different whitespace/case
e = popup(w3); name(e).setText(" 같은업무  "); due(e).setText("2027-01-05"); DIALOGS.clear(); save_btn(e).click()
log("H2 dup with spaces dialogs", DIALOGS)
e = popup(w3); name(e).setText("같은 업무"); due(e).setText("2027-01-05"); DIALOGS.clear(); save_btn(e).click()
log("H3 '같은 업무' (space inside) dialogs", DIALOGS)

# 9 past date
e = popup(w3); name(e).setText("지난날"); due(e).setText("2026-12-01"); DIALOGS.clear(); save_btn(e).click()
log("I1 past date dialogs", DIALOGS, titles(store3)[-1])
e = popup(w3); name(e).setText("지난날연도"); due(e).setText("3/1"); DIALOGS.clear(); save_btn(e).click()
log("I2 3/1 (past) dialogs", DIALOGS, titles(store3)[-1])
e = popup(w3); name(e).setText("연말"); due(e).setText("1/5"); DIALOGS.clear(); save_btn(e).click()
log("I3 1/5 dialogs", DIALOGS, titles(store3)[-1])

log("FINDINGS", FINDINGS)
