"""ES categories through the real settings panel with scripted dialogs."""
from common import *
from ui_ids import *
from PySide6.QtWidgets import (QPushButton, QLabel, QLineEdit, QDialogButtonBox, QDialog, QSpinBox, QComboBox,
                               QCheckBox, QListWidget)
patch_dialogs()
FILL = {}
LAST = {}


def fake_exec(self):
    title = self.windowTitle()
    LAST["title"] = title
    if title in FILL:
        FILL[title](self)
    box = self.findChild(QDialogButtonBox)
    if box is None:
        return QDialog.Rejected
    box.button(QDialogButtonBox.Save).click()
    pump()
    LAST["status"] = [l.text() for l in self.findChildren(QLabel) if l.text()]
    if self.result() != QDialog.Accepted:
        self.reject()
        return QDialog.Rejected
    return QDialog.Accepted


QDialog.exec = fake_exec
store, ws = make()
nav_action(ws, "settings").trigger(); pump()
show_settings_category(ws, "categories"); pump()
m = ws.metadata_settings


def click(name):
    ws.findChild(QPushButton, name).click(); pump()


def sel(listing, text):
    for i in range(listing.count()):
        if listing.item(i).text().startswith(text):
            listing.setCurrentRow(i); return True
    return False


def rows():
    return [m.category_rows.item(i).text() for i in range(m.category_rows.count())]


def set_cat(name=None, color=None, notice_idx=None):
    def f(d):
        edits = d.findChildren(QLineEdit)
        if name is not None: edits[0].setText(name)
        if color is not None: edits[1].setText(color)
        if notice_idx is not None:
            d.findChildren(QComboBox)[0].setCurrentIndex(notice_idx)
    return f


def add_cat(name, **k):
    FILL["업무 구분 편집"] = set_cat(name, **k); LAST.clear(); click("meta.categoryAdd")
    return LAST.get("status"), m.category_notice.text(), rows()


def edit_cat(sel_text, name, **k):
    sel(m.category_rows, sel_text)
    FILL["업무 구분 편집"] = set_cat(name, **k); LAST.clear(); click("meta.categoryEdit")
    return LAST.get("status"), m.category_notice.text(), rows()


print("existing", rows())
for label, nm in [("dup", "사업/예산"), ("dup-case-width", "사업／예산 "), ("blank", "   "), ("200", "가" * 200),
                  ("101", "가" * 101), ("emoji", "🎉회식"), ("emoji-many", "😀" * 60), ("ctrl", "a\tb"), ("newline", "a\nb")]:
    r = add_cat(nm)
    print("ADD", label, r[0], "| tail:", r[2][-2:])
# rename existing to another's name / blank
print("RENAME->dup", edit_cat("사업/예산", "시설/서무")[:2])
print("RENAME->blank", edit_cat("사업/예산", "")[:2])
# in use delete / archive
t1 = store.add_manual("보고서 작성", "2026-12-20", category="시설/서무")
sel(m.category_rows, "시설/서무")
click("meta.categoryDelete"); print("DELETE in use ->", repr(m.category_notice.text()), "dialogs", DIALOGS[-1:])
click("meta.categoryArchive"); print("ARCHIVE in use ->", repr(m.category_notice.text()), rows())
# task category after archive
print("task cat after archive", store._connection.execute("SELECT category FROM task_board WHERE task_id=?", (t1,)).fetchone()[0])
# archive twice / restore not archived
click("meta.categoryArchive"); print("ARCHIVE twice ->", repr(m.category_notice.text()))
click("meta.categoryRestore"); print("RESTORE ->", repr(m.category_notice.text()), rows())
click("meta.categoryRestore"); print("RESTORE twice ->", repr(m.category_notice.text()))
# delete in use dup name after rename; archive all categories
for c in store.categories():
    try: store.delete_category(c["id"], archive=True)
    except Exception as e: print("archive all err", e)
print("active cats after archive all:", store.categories())
# add task with no active category
try:
    tid = store.add_manual("분류 없는 업무", None, category="시설/서무")
    print("add_manual w/ archived cat OK", tid)
except Exception as e:
    print("add_manual archived cat ->", e)
# 30 limit
n = len(store.categories(include_archived=True))
for i in range(40):
    try: store.save_category(f"c{i}")
    except Exception as e: print("limit hit at", n + i, e); break
print("count", len(store.categories(include_archived=True)))
store.close()
