"""C: Ctrl+Z / 변경 취소 / undo rows in odd situations."""
import sys
import sw_harness as H
from sw_harness import *
from PySide6.QtWidgets import QLineEdit, QPushButton, QStatusBar
from PySide6.QtGui import QKeySequence

which = sys.argv[1] if len(sys.argv) > 1 else "all"
env = H.build(seed=False)
w, s = env.win, env.store
w.activateWindow(); flush()
note("INFO", f"active={QApplication.activeWindow()} platform={app.platformName()}")


def titles():
    return sorted(t["title"] for t in s.tasks())


def ctrlz(widget=None):
    widget = widget or w
    QTest.keyClick(widget, Qt.Key_Z, Qt.ControlModifier)
    flush()


def reg(name, due=""):
    e = w.open_quick_entry(due=due) if due else w.open_quick_entry()
    flush()
    e.findChild(QLineEdit, "manual.name").setText(name)
    QTest.keyClick(e.findChild(QLineEdit, "manual.name"), Qt.Key_Return)
    flush()
    return e


def undo_visible():
    b = getattr(w, "task_undo_button", None)
    return b is not None


def c1():
    reg("A업무")
    note("INFO", f"after reg: titles={titles()} undoBtn={undo_visible()} entryVisible={w.entry.isVisible()}")
    w.setFocus(); flush()
    ctrlz()
    note("RESULT", f"C1 Ctrl+Z on main window (focus={QApplication.focusWidget()}): titles={titles()}")


def c2():
    reg("B업무")
    w.search.setFocus(); w.search.setText("x"); flush()
    ctrlz(w.search)
    note("RESULT", f"C2 Ctrl+Z in search field: titles={titles()} search={w.search.text()!r}")
    w.search.clear()
    w.setFocus(); w.search.clearFocus(); flush()
    ctrlz()
    note("RESULT", f"C2b Ctrl+Z after leaving field: titles={titles()}")


def c3():
    reg("첫째"); reg("둘째")
    note("INFO", f"two regs: {titles()}")
    ctrlz()
    note("RESULT", f"C3 Ctrl+Z #1: {titles()} undoBtn={undo_visible()}")
    ctrlz()
    note("RESULT", f"C3 Ctrl+Z #2: {titles()} undoBtn={undo_visible()} (first change can no longer be undone)")


def c4():
    reg("만료")
    QTest.qWait(12300)
    note("RESULT", f"C4 after 12.3s: undoBtn={undo_visible()} status visible={w.statusBar().isVisible()}")
    ctrlz()
    note("RESULT", f"C4 Ctrl+Z after expiry: {titles()}")


def c5():
    reg("앞선 등록")
    e = w.open_quick_entry(); flush()
    name = e.findChild(QLineEdit, "manual.name")
    note("INFO", f"popup open, name empty focus={QApplication.focusWidget()}")
    ctrlz(name)
    note("RESULT", f"C5 Ctrl+Z in EMPTY new popup field: titles={titles()} popupVisible={e.isVisible()}")
    # typing then Ctrl+Z in a non-empty field
    reg("앞선 등록2")
    e = w.open_quick_entry(); flush()
    name = e.findChild(QLineEdit, "manual.name")
    QTest.keyClicks(name, "새 제목"); flush()
    ctrlz(name)
    note("RESULT", f"C5b Ctrl+Z in typed field: titles={titles()} text={name.text()!r}")
    ctrlz(name)
    note("RESULT", f"C5c second Ctrl+Z in now-empty field: titles={titles()} text={name.text()!r}")
    # Ctrl+Z with focus on due field / a chip
    d = e.findChild(QLineEdit, "manual.due")
    d.setFocus(); flush(); ctrlz(d)
    note("RESULT", f"C5d Ctrl+Z in empty due field: titles={titles()}")
    e.reject(); flush()


def c6():
    reg("가나")
    tid = [t for t in s.tasks()][0]["id"]
    # a second kind of change on the same task made elsewhere (category via store), then Ctrl+Z
    s.save_category("행정")
    from schedule_helper.qt_task_menu import move_task
    move_task(w, tid, "하는 중"); flush()
    note("INFO", f"after move: status={[t['status'] for t in s.tasks()]} undoBtn={undo_visible()}")
    ctrlz()
    note("RESULT", f"C6 Ctrl+Z after status change: statuses={[ (t['title'],t['status']) for t in s.tasks()]} titles={titles()}")
    ctrlz()
    note("RESULT", f"C6b Ctrl+Z again: titles={titles()}")


def c7():
    """undo after restart: new Workspace on same DB"""
    reg("재시작전")
    w.close(); flush()
    w2 = Workspace(s); w2.clock.stop(); w2.show(); w2.activateWindow(); flush()
    QTest.keyClick(w2, Qt.Key_Z, Qt.ControlModifier); flush()
    note("RESULT", f"C7 Ctrl+Z after restart: titles={titles()} undoBtn={getattr(w2,'task_undo_button',None)}")
    w2.findChild(QStatusBar)
    from schedule_helper.command_store import CommandService
    hist = CommandService(s).task_change_history(limit=5)
    note("INFO", f"history after restart: {[(h['task_id'], h['closed']) for h in hist]}")


def c8():
    """Ctrl+Z ambiguity: how many shortcuts match"""
    from PySide6.QtGui import QShortcut
    sh = [x for x in w.findChildren(QShortcut) if x.key().matches(QKeySequence("Ctrl+Z")) == QKeySequence.ExactMatch]
    note("INFO", f"main window Ctrl+Z shortcuts: {len(sh)}")
    amb = []
    for x in sh:
        x.activatedAmbiguously.connect(lambda: amb.append(1))
    reg("모호")
    w.setFocus(); flush()
    ctrlz()
    note("RESULT", f"C8 ambiguous signals={len(amb)} titles={titles()}")


def c9():
    """quick popup closed -> main window hidden (tray) -> registration tray undo; also panel undo row"""
    w.hide(); flush()
    reg("트레이등록")
    note("INFO", f"hidden window reg: titles={titles()} _tray_undo={getattr(w,'_tray_undo',None)}")
    pend = getattr(w, "_tray_undo", None)
    ov = env.overlay
    note("INFO", f"overlay rows: {[k for k in dir(ov) if 'undo' in k.lower()]}")


def c10():
    """Ctrl+Z with focus on a non-text control of the new popup / main-window buttons"""
    reg("직전 등록")
    e = w.open_quick_entry(); flush()
    e.activateWindow(); flush()
    chip = [b for b in e.findChildren(QPushButton) if b.objectName() == "manual.chip"][0]
    chip.setFocus(); flush()
    note("INFO", f"active={QApplication.activeWindow().__class__.__name__} focus={QApplication.focusWidget().__class__.__name__}")
    ctrlz(chip)
    note("RESULT", f"C10 Ctrl+Z on chip in new popup: titles={titles()} undoBtn={undo_visible()}")
    e.reject(); flush()
    # main window: focus on quick button
    reg("직전 등록2")
    w.activateWindow(); w.quick_button.setFocus(); flush()
    ctrlz(w.quick_button)
    note("RESULT", f"C10b Ctrl+Z focus on masthead button: titles={titles()}")
    # click 변경 취소 by hand works?
    w.task_undo_button.click(); flush()
    note("RESULT", f"C10c click 변경 취소: titles={titles()}")


for fn in (c1, c2, c3, c4, c5, c6, c7, c8, c9, c10):
    if which in ("all", fn.__name__):
        note("SCEN", fn.__name__)
        try:
            fn()
        except Exception as e:  # noqa
            import traceback; traceback.print_exc()
            note("DEFECT?", f"{fn.__name__}: {type(e).__name__} {e}")
        if which == "all":
            break
H.finish()
