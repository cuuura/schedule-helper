import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from harness import *
from PySide6.QtWidgets import QLabel
from datetime import date

def popup(w, **k):
    w.open_quick_entry(**k); app.processEvents(); return w.entry
def name(e): return child(e, "manual.name")
def due(e): return child(e, "manual.due")
def errs(e): return [l.text() for l in e.findChildren(QLabel) if l.text() and ("입력" in l.text() or "확인" in l.text() or "하세요" in l.text())]

store, w = make()
# --- relative / assumed-year thresholds
for c in ["12/1", "12/8", "11/30", "6/1", "3/1"]:
    e = popup(w); name(e).setText("연도추정" + c); due(e).setText(c); DIALOGS.clear(); save_btn(e).click()
    t = [x for x in store.tasks() if x["title"] == "연도추정" + c]
    log(f"J {c} -> {t[0]['due'] if t else None} dialogs={[d[2] for d in DIALOGS]}")
    if e.isVisible(): e.reject()

# --- error label stale after fix?
e = popup(w); name(e).setText("오류잔상"); child(e, "manual.dueTime").setText("3시"); save_btn(e).click()
log("K1 err after bad time:", errs(e))
child(e, "manual.dueTime").setText(""); name(e).setText("오류잔상2")
log("K2 err still shown after editing fields:", errs(e))
grab(e, "K2-stale-error.png")
e.reject()

# --- second press / hotkey while open, type then click main window
e = popup(w); name(e).setText("임시 입력중")
w.activateWindow(); w.raise_(); app.processEvents()
QTest.mouseClick(w.quick_button, Qt.LeftButton); app.processEvents()
log("L1 same popup kept text:", w.entry is e, name(e).text(), "visible", e.isVisible(), "focus in name:", name(e).hasFocus())
w.quick_menu.actions()[0].trigger(); w.quick_menu.actions()[0].trigger(); app.processEvents()
log("L2 still single", w.entry is e)
# close with X (reject via close event)
e.close(); app.processEvents()
log("L3 X close hides, nothing stored:", not e.isVisible(), [t for t in titles(store) if t[0] == "임시 입력중"])
# reopen: is typed text gone?
e2 = popup(w); log("L4 reopen text:", repr(name(e2).text()), "new object", e2 is not e)
e2.reject()

# --- 이 날짜로 등록 while popup already open with other date
e = popup(w); due(e).setText("2027-02-01")
w.register_on_day(date(2026, 12, 20)); app.processEvents()
log("M1 day-popup register while popup open: due now", due(e).text(), "(expected 2026-12-20?)")
e.reject()
e = popup(w, due="2026-12-20"); log("M2 new popup due:", due(e).text(), "name focus", name(e).hasFocus()); e.reject()
# past date from day popup
e = popup(w, due="2026-11-01"); name(e).setText("과거날짜칸"); DIALOGS.clear(); save_btn(e).click()
log("M3 past via day popup dialogs:", [d[2] for d in DIALOGS], [t for t in titles(store) if t[0] == "과거날짜칸"])

# --- habit: pick category then type matching title
ids = {r["name"]: str(r["id"]) for r in store.categories()}
cats = list(ids)
log("N0 categories", cats)
store.save_habit("category", "공문", ids[cats[0]])
e = popup(w)
combo = child(e, "manual.category")
combo.setCurrentIndex(2); combo.activated.emit(2)   # user picks via UI
name(e).setText("공문 처리")
log("N1 user-picked category kept:", combo.currentIndex() == 2, combo.currentData())
# programmatic mouse-less pick (setCurrentIndex only, e.g. keyboard wheel => activated is emitted by real UI; check wheel/keys)
e.reject()
e = popup(w); combo = child(e, "manual.category"); name(e).setText("공문 처리")
log("N2 habit applied:", combo.currentData(), child(e, "manual.categoryNote").text())
name(e).setText("공문"); name(e).setText("공");
log("N3 title shortened -> category resets:", repr(combo.currentData()))
# keyboard change of combo via QTest keys
combo.setFocus(); name(e).setText("공문 처리"); QTest.keyClick(combo, Qt.Key_Down); app.processEvents()
log("N4 keyboard Down changes combo ->", combo.currentData())
name(e).setText("공문 처리 2")
log("N5 after typing more, category:", combo.currentData(), "(user key-picked; overwritten?)")
e.reject()

# --- paste variants
def clip_text(t): app.clipboard().setText(t)
e = popup(w); clip_text("한 줄 제목"); QTest.keyClick(name(e), Qt.Key_V, Qt.ControlModifier)
log("O1 short paste:", name(e).text(), e.isVisible()); e.reject()
e = popup(w); clip_text("x" * 250); QTest.keyClick(name(e), Qt.Key_V, Qt.ControlModifier)
log("O2 250-char paste: popup visible", e.isVisible(), "dialog", w.dialog.isVisible() if w.dialog else None)
if w.dialog: log("   paste window typed:", len(w.dialog.typed.text()), "msg", w.dialog.message.text()); w.dialog.reject()
e = popup(w); clip_text("  \n  "); QTest.keyClick(name(e), Qt.Key_V, Qt.ControlModifier)
log("O3 whitespace-only paste: popup visible", e.isVisible(), repr(name(e).text()));
if e.isVisible(): e.reject()
# paste into date field (multi-line / image)
e = popup(w); clip_text("2027-01-05\n"); due(e).setFocus(); QTest.keyClick(due(e), Qt.Key_V, Qt.ControlModifier)
log("O4 paste with newline into date: popup", e.isVisible(), repr(due(e).text()))
if e.isVisible(): e.reject()
e = popup(w); img = QImage(40, 30, QImage.Format_RGB32); img.fill(Qt.red); app.clipboard().setImage(img)
child(e, "manual.dueTime").setFocus(); QTest.keyClick(child(e, "manual.dueTime"), Qt.Key_V, Qt.ControlModifier)
log("O5 image paste into time field: popup visible", e.isVisible(), "dialog", w.dialog.isVisible() if w.dialog else None)
if w.dialog and w.dialog.isVisible(): w.dialog.reject()
if e.isVisible(): e.reject()
# Ctrl+V from non-focus (chip focused / combo)
e = popup(w); app.clipboard().setImage(img); child(e, "manual.category").setFocus(); QTest.keyClick(child(e, "manual.category"), Qt.Key_V, Qt.ControlModifier)
log("O6 image paste with category focused: popup visible", e.isVisible(), "dialog", w.dialog.isVisible() if w.dialog else None)
if w.dialog and w.dialog.isVisible(): w.dialog.reject()
if e.isVisible(): e.reject()

# --- switch to paste window and back
e = popup(w); name(e).setText("원문으로"); child(e, "quick.pasteLink").click(); app.processEvents()
d1 = w.dialog
log("P1 paste window visible", d1.isVisible(), "typed", d1.typed.text(), "popup hidden", not e.isVisible(), "entry still set", w.entry is e)
w.open_quick_entry(); app.processEvents()
log("P2 popup opened over paste window: both visible", w.entry.isVisible(), d1.isVisible(), "same entry obj", w.entry is e)
child(w.entry, "quick.pasteLink").click(); app.processEvents()
log("P3 link again -> same dialog", w.dialog is d1, d1.isVisible(), "typed:", repr(d1.typed.text()))
# unsaved text in paste window, close
d1.typed.setText("저장 안 한 글"); DIALOGS.clear(); d1.close(); app.processEvents()
log("P4 close w/ typed text: visible", d1.isVisible(), "dialogs", DIALOGS, "sources:", [(s["id"], (s["input"] or "")[:20], s["state"]) for s in store.sources(include_dismissed=True)])
d1.typed.setText("Esc로 닫기");
if d1.isVisible(): QTest.keyClick(d1, Qt.Key_Escape)
log("P5 Esc ->", d1.isVisible(), [(s["input"] or "")[:20] for s in store.sources(include_dismissed=True)])
grab(w, "P-main.png")
log("FINDINGS", FINDINGS)
