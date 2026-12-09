"""미처리 자료함: exclude/restore/purge, missing attachments, double actions."""
from harness import *
import os, glob
from PySide6.QtWidgets import QMessageBox
from schedule_helper.qt_inbox import MaterialsInbox
import schedule_helper.qt_inbox as qi

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")
store, ws = make()
a = store.create_source("공문 내용 첫 줄\n둘째 줄", [("image/png", PNG), ("image/png", PNG)], "메모")
b = store.create_source("두번째 자료")
c = store.create_source("", [("image/png", PNG)])
print("sources", [(s["id"], s["state"]) for s in store.sources()])
nav_action(ws, "materials").trigger(); pump()
inbox = ws.findChild(MaterialsInbox)
print("inbox", inbox, "rows", inbox.rows.count(), [inbox.rows.item(i).text().replace("\n", " | ") for i in range(inbox.rows.count())])
grab(inbox, "inbox-start")
# view source dialog without exec blocking
VIEWS = []
orig_view = qi.source_view


def fake_source_view(record, st):
    w = orig_view(record, st)
    VIEWS.append(w)
    return w


qi.source_view = fake_source_view
QDialog.exec = lambda self: (VIEWS.append(("dialog", self.windowTitle())), grab(self, "inbox-view-%d" % len(VIEWS)), 0)[2]
# missing attachment files
root = Path(store.path).parent
files = [p for p in glob.glob(str(root / "**" / "*"), recursive=True) if os.path.isfile(p)]
print("files near db:", [os.path.relpath(f, root) for f in files][:12])
objs = [f for f in files if not f.endswith((".sqlite", ".lock", "-wal", "-shm", ".sqlite-wal", ".sqlite-shm"))]
for f in objs:
    try: os.remove(f)
    except Exception as e: print("rm fail", e)
inbox.rows.setCurrentRow(0)
inbox.view_selected(); pump()
print("view with files removed ->", VIEWS[-3:], DIALOGS[-2:])
tex = [l.text() for v in VIEWS if hasattr(v, "findChildren") for l in v.findChildren(QLabel)]
print("labels in view:", tex[:12])
# dismiss via menu path, twice
inbox.rows.setCurrentRow(1)
inbox.dismiss_selected(); pump(); print("after dismiss:", [(s["id"], s["state"]) for s in store.sources(include_dismissed=True)])
inbox.dismiss_selected(); pump()
print("dismiss again on same row (stale selection)", [(s["id"], s["state"]) for s in store.sources(include_dismissed=True)])
ws.refresh(); pump()
inbox.filters.setCurrentIndex(1); pump()
print("excluded tab rows", inbox.rows.count(), [inbox.rows.item(i).text().split("\n")[0] for i in range(inbox.rows.count())])
inbox.rows.setCurrentRow(0)
inbox.restore_selected(); pump(); ws.refresh(); pump()
print("restored; tabs", [inbox.filters.tabText(i) for i in range(2)])
inbox.restore_selected(); pump()  # again, stale
# exclude -> purge -> view stale
inbox.filters.setCurrentIndex(0); pump()
inbox.rows.setCurrentRow(0); sid = inbox.selected_id(); inbox.dismiss_selected(); ws.refresh(); pump()
inbox.filters.setCurrentIndex(1); pump(); inbox.rows.setCurrentRow(0)
QMessageBox.exec = lambda self: 0
QMessageBox.clickedButton = lambda self: [b for b in self.buttons() if b.text() == "영구 삭제"][0]
sid = inbox.selected_id()
inbox.purge_selected(); pump(); ws.refresh(); pump()
print("purged", sid, "->", [(s["id"], s["state"]) for s in store.sources(include_dismissed=True)], "source():", store.source(sid) and "exists")
inbox.view_source(sid); pump(); print("view purged id ->", VIEWS[-1:])
# attachments gone check
print("process on item with missing files:")
ws2 = ws
inbox.filters.setCurrentIndex(0); pump()
inbox.rows.setCurrentRow(0)
try:
    ws.open_input(inbox.selected_id()); pump(); print("open_input ok", ws.dialog and ws.dialog.isVisible())
except Exception as e:
    import traceback; traceback.print_exc()
store.close()
