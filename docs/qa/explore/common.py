import os, sys, tempfile, faulthandler
from pathlib import Path
REPO = r"C:\Users\agent\work\sh-verify-20261206\repo\.claude\worktrees\agent-a1e92991c9145ac86"
TMP = Path(tempfile.mkdtemp(prefix="es_"))
for k in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "CODEX_HOME", "HOME"):
    d = TMP / k
    d.mkdir(exist_ok=True)
    os.environ[k] = str(d)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, REPO)
sys.path.insert(0, REPO + r"\tests")
faulthandler.dump_traceback_later(60, exit=True)
from PySide6.QtWidgets import QApplication, QMessageBox, QDialog, QFileDialog, QInputDialog
app = QApplication.instance() or QApplication(["x", "-platform", "offscreen"])
from schedule_helper.desktop import Workspace, apply_theme
from schedule_helper.desktop_store import DesktopStore
apply_theme(app)
DIALOGS = []


def patch_dialogs(answer=QMessageBox.Yes):
    def mk(name):
        def f(*a, **k):
            txt = [x for x in a if isinstance(x, str)]
            DIALOGS.append((name, txt[:2]))
            return answer if name == "question" else QMessageBox.Ok
        return f
    for n in ("question", "warning", "information", "critical"):
        setattr(QMessageBox, n, staticmethod(mk(n)))
    QMessageBox.exec = lambda self: (DIALOGS.append(("exec", [self.text()])), QMessageBox.Ok)[1]
    QInputDialog.getText = staticmethod(lambda *a, **k: ("", False))


def pump(n=5):
    for _ in range(n):
        app.processEvents()


def make(db=None):
    path = Path(db) if db else TMP / "w.sqlite"
    store = DesktopStore(path)
    ws = Workspace(store)
    ws.clock.stop()
    ws.resize(900, 800)
    ws.show()
    pump()
    return store, ws


def grab(w, name):
    out = Path(__file__).parent / "shots"
    out.mkdir(exist_ok=True)
    w.grab().save(str(out / (name + ".png")))
