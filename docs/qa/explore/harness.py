"""Shared harness for the 입력·등록 exploratory driver scripts. Run with the py312direct python (never a venv)."""
import faulthandler, os, sys, tempfile
from pathlib import Path
faulthandler.dump_traceback_later(240, exit=True)
TMP = tempfile.mkdtemp(prefix="sh-explore-")
os.environ["LOCALAPPDATA"] = TMP + "/local"; os.environ["APPDATA"] = TMP + "/roaming"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
CAP = Path(os.environ.get("EXPLORE_CAPTURES", TMP + "/cap")); CAP.mkdir(parents=True, exist_ok=True)

from PySide6.QtCore import Qt, QMimeData, QUrl, QPoint, QTimer
from PySide6.QtGui import QImage, QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget, QLineEdit, QFileDialog, QDialog

DIALOGS = []   # every modal question that would have blocked
ANSWER = {"q": QMessageBox.Yes}
def _q(parent, title, text, *a, **k):
    DIALOGS.append(("question", title, text)); return ANSWER["q"]
def _i(parent, title, text, *a, **k):
    DIALOGS.append(("info/warn", title, text)); return QMessageBox.Ok
QMessageBox.question = staticmethod(_q)
QMessageBox.information = staticmethod(_i)
QMessageBox.warning = staticmethod(_i)
QMessageBox.critical = staticmethod(_i)
def _exec(self):
    DIALOGS.append(("exec", self.windowTitle(), self.text())); return 0
QMessageBox.exec = _exec
QFileDialog.getOpenFileNames = staticmethod(lambda *a, **k: ([], ""))

from schedule_helper.desktop import apply_theme, Workspace
from schedule_helper.desktop_store import DesktopStore
app = QApplication.instance() or QApplication(["explore", "-platform", "offscreen"])
apply_theme(app)

def make():
    d = tempfile.mkdtemp(dir=TMP)
    store = DesktopStore(Path(d) / "x.sqlite3", product_profile=True)
    w = Workspace(store); w.clock.stop(); w.show(); app.processEvents()
    return store, w

def child(root, name):
    return root.findChild(QWidget, name)
def save_btn(e):
    return next(b for b in e.findChildren(QPushButton) if b.text() == "등록")
def titles(store): return [(t["title"], t["due"], t.get("due_time")) for t in store.tasks()]
def grab(widget, name):
    p = CAP / name; widget.grab().save(str(p)); return str(p)
FINDINGS = []
def log(*a):
    print(*a, flush=True)
def check(id_, label, cond, detail=""):
    log(("OK   " if cond else "FAIL ") + f"{id_} {label} {detail}")
    if not cond: FINDINGS.append((id_, label, detail))
def typ(widget, text):
    widget.setFocus(); QTest.keyClicks(widget, text); app.processEvents()
