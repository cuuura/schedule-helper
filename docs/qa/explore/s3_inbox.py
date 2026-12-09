import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from harness import *
from PySide6.QtWidgets import QLabel
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtCore import QMimeData, QUrl, QPointF
import schedule_helper.qt_input as qi
from schedule_helper.qt_common import ManualFields

def popup(w, **k):
    w.open_quick_entry(**k); app.processEvents(); return w.entry
def name(e): return child(e, "manual.name")
def due(e): return child(e, "manual.due")
store, w = make()

def fake_fields(title, due_=None):
    f = ManualFields((title, due_)); f.extra = {}; return f

# --- popup title lost when paste window already has text
e = popup(w); name(e).setText("먼저 쓴 제목"); child(e, "quick.pasteLink").click(); app.processEvents()
d = w.dialog; d.typed.setText("원문창에 이미 있는 글")
e2 = popup(w); name(e2).setText("두번째 팝업 제목"); child(e2, "quick.pasteLink").click(); app.processEvents()
log("Q1 paste window typed after 2nd link:", repr(w.dialog.typed.text()), "(popup title '두번째 팝업 제목' lost?)", "popup visible", e2.isVisible())
w.dialog.reject(); app.processEvents()

# --- inbox flow: source then exclude then 직접 등록 from already-open dialog
sid = store.create_source("교육청 공문 제출 12/20까지", [], "")
w.process_inbox_source(sid); app.processEvents()
d = w.dialog
log("R0 dialog source", d.source_id == sid, d.isVisible())
store.dismiss_source(sid); w.refresh(); app.processEvents()      # excluded from elsewhere (inbox list)
log("R1 dialog after external exclude: visible", d.isVisible(), "manual enabled", d.manual.isEnabled(), "dismiss enabled", d.dismiss_button.isEnabled())
qi.manual_fields = lambda *a, **k: fake_fields("제외된 자료 등록", "2026-12-20")
d.message.setText("")
d.manual.click(); app.processEvents()
log("R2 직접 등록 on excluded source: tasks", titles(store), "msg:", repr(d.message.text()), "dialog visible", d.isVisible(), "dialogs", DIALOGS[-1:])
print("   source state:", store.source(sid)["state"])
if d.isVisible(): d.reject()

# register the same source twice from two dialogs
sid2 = store.create_source("두 번 등록할 자료", [], "")
w.process_inbox_source(sid2); app.processEvents(); d = w.dialog
d.manual.click(); app.processEvents()
first = titles(store)
log("S1 first register tasks:", [t for t in first if "제외" not in t[0]], "dialog visible", d.isVisible())
d.manual.click(); app.processEvents()      # second click (dialog hidden but button reachable via keyboard repeat)
log("S2 second register tasks:", titles(store), "msg", repr(d.message.text()))
# open the same source again from the inbox
w.process_inbox_source(sid2); app.processEvents()
log("S3 reopen finished source: dialog", w.dialog.isVisible(), "state", store.source(sid2)["state"], "manual enabled", w.dialog.manual.isEnabled())
dd = w.dialog
if dd.isVisible():
    n = len(store.tasks()); dd.manual.click(); app.processEvents()
    log("S3b register from finished source -> tasks +", len(store.tasks()) - n, repr(dd.message.text()))
    if dd.isVisible(): dd.reject()

# --- empty-title etc in paste window
w.open_input(); app.processEvents(); d = w.dialog
d.store_button.click(); app.processEvents()
log("T1 store with empty:", d.store_button.isEnabled(), repr(d.message.text()), d.isVisible())
d.manual.click(); app.processEvents()
log("T2 직접 등록 with nothing typed -> tasks", len(store.tasks()), "dialog visible", d.isVisible())
# unsupported attach
import pathlib, tempfile
tmp = pathlib.Path(tempfile.mkdtemp(dir=TMP))
bad = tmp / "a.exe"; bad.write_bytes(b"MZ"); bad2 = tmp / "noext"; bad2.write_text("hi")
d._attach_paths([bad, bad2]); app.processEvents()
log("U1 unsupported attach msg:", repr(d.message.text()), "source_id", d.source_id)
zero = tmp / "empty.pdf"; zero.write_bytes(b""); fake = tmp / "fake.png"; fake.write_text("not a png")
d._attach_paths([zero, fake]);
for _ in range(50): app.processEvents(); QTest.qWait(20)
log("U2 broken pdf/png msg:", repr(d.message.text()), "job", d.attachment_job)
txt = tmp / "memo.txt"; txt.write_text("텍스트 파일 12/25")
d._attach_paths([txt]);
for _ in range(50): app.processEvents(); QTest.qWait(20)
log("U3 txt:", repr(d.message.text()))
# drop a file on the popup (quick manual popup): no drop handler?
e = popup(w)
log("V0 popup acceptDrops:", e.acceptDrops())
mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(str(txt))])
ev = QDragEnterEvent(QPoint(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
app.sendEvent(e, ev); log("V1 dragEnter on popup accepted:", ev.isAccepted())
ev2 = QDragEnterEvent(QPoint(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
app.sendEvent(name(e), ev2); log("V2 dragEnter on title field:", ev2.isAccepted(), "text now", repr(name(e).text()))
drop = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
app.sendEvent(name(e), drop); app.processEvents(); log("V3 drop file on title field -> title:", repr(name(e).text()))
m2 = QMimeData(); m2.setText("끌어온 텍스트\n둘째줄")
drop = QDropEvent(QPointF(10, 10), Qt.CopyAction, m2, Qt.LeftButton, Qt.NoModifier)
app.sendEvent(name(e), drop); app.processEvents(); log("V4 drop multi-line text on title -> title:", repr(name(e).text()))
e.reject()

# --- resize tiny / screens
e = popup(w); e.resize(50, 50); app.processEvents()
log("W1 resized tiny:", e.size().width(), e.size().height(), "min", e.minimumSizeHint().width(), e.minimumSizeHint().height())
grab(e, "W1-tiny.png")
e.resize(5000, 5000); app.processEvents(); log("W2 huge:", e.size().width(), e.size().height(), "screen", e.screen().availableGeometry().getRect())
e.move(-3000, -3000); app.processEvents(); log("W3 offscreen pos:", e.pos().x(), e.pos().y())
e.reject()
# fake small available geometry
from PySide6.QtCore import QRect
sc = QGuiApplication.primaryScreen()
orig = type(sc).availableGeometry
type(sc).availableGeometry = lambda self: QRect(0, 0, 400, 300)
try:
    e = popup(w); app.processEvents()
    g = e.frameGeometry()
    log("X1 400x300 area: popup frame", g.getRect(), "fits", g.width() <= 400 and g.height() <= 300, "min size", e.minimumSizeHint().width(), e.minimumSizeHint().height())
    grab(e, "X1-small-screen.png"); e.reject()
    type(sc).availableGeometry = lambda self: QRect(0, 0, 1920, 1040)
finally:
    type(sc).availableGeometry = orig

# --- main window hide/close with popup open
e = popup(w); name(e).setText("메인 숨김"); w.hide(); app.processEvents()
log("Y1 main hidden -> popup visible:", e.isVisible())
w.show(); app.processEvents(); log("Y2 main shown again -> popup visible:", e.isVisible(), repr(name(e).text()))
w.showMinimized(); app.processEvents(); log("Y3 main minimized -> popup visible", e.isVisible()); w.showNormal()
w.close(); app.processEvents()
log("Y4 main closed (X) -> popup visible:", e.isVisible(), "window visible", w.isVisible())
log("DIALOGS", DIALOGS)
log("FINDINGS", FINDINGS)
