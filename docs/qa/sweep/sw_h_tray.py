"""H: tray 등록함 · 되돌리기 and other tray messages; reminder card undo."""
import sys, time
import sw_harness as H
from sw_harness import *
from PySide6.QtWidgets import QLineEdit

which = sys.argv[1] if len(sys.argv) > 1 else "h1"
env = H.build(seed=False)
w, s = env.win, env.store
w.activateWindow(); flush()
note("INFO", f"tray={w.tray} supported={__import__('PySide6.QtWidgets').QtWidgets.QSystemTrayIcon.isSystemTrayAvailable()}")


def h1():
    msgs = []
    from schedule_helper.desktop import install_tray
    install_tray(w, app)
    if w.tray is None:
        class T:
            def showMessage(self, *a): msgs.append(a)
            def setToolTip(self, *a): pass
            def setIcon(self, *a): pass
            def __getattr__(self, n): return lambda *a, **k: None
        w.tray = T()
    else:
        orig = w.tray.showMessage
        w.tray.showMessage = lambda *a, **k: msgs.append(a)
    env.overlay.hide(); w.hide(); flush()
    note("INFO", f"panel visible={w._panel_visible()}")
    e = w.open_quick_entry(); flush()
    e.findChild(QLineEdit, "manual.name").setText("트레이로 등록")
    QTest.keyClick(e.findChild(QLineEdit, "manual.name"), Qt.Key_Return); flush()
    note("RESULT", f"hidden register: tray msgs={[m[:2] for m in msgs]} tasks={[t['title'] for t in s.tasks()]}")
    # a different message (reminder) is shown later; the user clicks THAT one
    msgs.clear()
    w.tray.showMessage("알림", "다른 업무 마감 1시간 전")
    note("INFO", "reminder tray message shown 7 s after the registration (registration toast is long gone)")
    w._tray_undo = (w._tray_undo[0], w._tray_undo[1], time.monotonic() - 7)
    w.tray_message_clicked(); flush()
    note("RESULT", f"click on the REMINDER message -> tasks={[t['title'] for t in s.tasks()]} (registration undone instead of opening the reminder?) main visible={w.isVisible()}")


def h2():
    """quick registration while main window visible: tray not used; panel hidden + main hidden: nothing visible"""
    env.overlay.hide(); w.hide(); flush()
    e = w.open_quick_entry(); flush()
    e.findChild(QLineEdit, "manual.name").setText("아무것도 안 보임")
    QTest.keyClick(e.findChild(QLineEdit, "manual.name"), Qt.Key_Return); flush()
    note("RESULT", f"tasks={[t['title'] for t in s.tasks()]} _tray_undo={getattr(w,'_tray_undo',None) is not None}")


{"h1": h1, "h2": h2}[which]()
H.finish()
