"""G: inbox menus/exclude, detail cancel undo, day popup wording, quick entry points, hidden-window undo."""
import os, sys
from datetime import timedelta
import sw_harness as H
from sw_harness import *
from PySide6.QtWidgets import QLineEdit, QPushButton, QLabel, QMenu, QToolButton, QCheckBox
from PySide6.QtGui import QAction

which = sys.argv[1] if len(sys.argv) > 1 else "g1"
env = H.build()
w, s = env.win, env.store
w.activateWindow(); flush()
ids = env.ids


def g1():
    """inbox: right-click menu, 처리 제외, 제외함, 처리 제외 with window open, restore"""
    a = s.create_source("공문 가 내용"); b = s.create_source("공문 나 내용"); c = s.create_source("공문 다 내용")
    nav(env, "materials"); w.refresh(); flush()
    inbox = w.inbox
    inbox.rows.setCurrentRow(0); flush()
    m = inbox.build_menu(inbox.selected_id()); m.show(); flush()
    note("INFO", f"menu: {[x.text() for x in m.actions()]}")
    grab(m, "inbox-menu"); m.close()
    # open processing window on source b, then exclude b from the list
    w.process_inbox_source(b); flush()
    dlg = w.dialog
    note("INFO", f"processing window for b visible={dlg.isVisible()} dismiss btn={[x.text() for x in dlg.findChildren(QPushButton) if '제외' in x.text()]}")
    grab(dlg, "input-window")
    s.dismiss_source(b); w.refresh(); flush()
    note("RESULT", f"after b excluded elsewhere: window visible={dlg.isVisible()} state={s.source(b)['state']}")
    btns = [x for x in dlg.findChildren(QPushButton) if '제외' in x.text()]
    for x in btns:
        note("INFO", f"btn {x.text()!r} enabled={x.isEnabled()} visible={x.isVisible()}")
    grab(dlg, "input-window-after-exclude")
    # click 처리 제외 in the window
    for x in btns:
        if x.isEnabled():
            H.POPUPS.clear(); x.click(); flush()
            note("RESULT", f"clicked {x.text()!r}: popups={[(p[0], p[2][:80]) for p in H.POPUPS]} window visible={dlg.isVisible()}")
    dlg.reject(); flush()
    # exclude via list while processing window for c open
    w.process_inbox_source(c); flush()
    dlg = w.dialog
    inbox.rows.setCurrentRow(0); flush()
    # find row of a
    for i in range(inbox.rows.count()):
        if inbox.rows.item(i).data(Qt.UserRole) == a:
            inbox.rows.setCurrentRow(i)
    inbox.dismiss_selected(); flush()
    note("RESULT", f"dismiss a while c window open: window visible={dlg.isVisible()} states={[s.source(x)['state'] for x in (a,b,c)]}")
    dlg.reject(); flush()
    # excluded tab
    inbox.filters.setCurrentIndex(1); flush()
    grab(w, "inbox-excluded-tab")
    note("INFO", f"excluded rows={inbox.rows.count()}")
    inbox.rows.setCurrentRow(0); flush()
    m = inbox.build_menu(inbox.selected_id()); note("INFO", f"excluded menu: {[x.text() for x in m.actions()]}")


def g2():
    """detail: cancel task + undo; hidden main window"""
    from schedule_helper import qt_details
    tid = ids["nocat"]
    t = task(env, tid)
    dlg = qt_details.build_task_dialog(w, s, t, None); dlg.show(); flush()
    btn = dlg.findChild(QPushButton, "task.detail.cancelTask")
    H.ANSWERS["question"] = QMessageBox.Yes
    btn.click(); flush()
    note("RESULT", f"cancel via detail: state={state(env,tid)} undoBtn={getattr(w,'task_undo_button',None) is not None} dialogVisible={dlg.isVisible()}")
    w.task_undo_button.click(); flush()
    note("RESULT", f"undo: state={state(env,tid)}")
    # while main window hidden
    w.hide(); flush()
    t = task(env, tid)
    dlg = qt_details.build_task_dialog(w, s, t, None); dlg.show(); flush()
    dlg.findChild(QPushButton, "task.detail.cancelTask").click(); flush()
    note("RESULT", f"cancel via detail with main hidden: state={state(env,tid)} undo button exists={getattr(w,'task_undo_button',None) is not None} main visible={w.isVisible()} panel rows={len(env.overlay._done_rows)} statusbar visible={w.statusBar().isVisible()}")
    # complete from panel with main hidden
    env.overlay._complete_from_card(ids["today"], "오늘 마감 업무", QCheckBox()); flush()
    note("RESULT", f"complete from panel w/ main hidden: panel rows={len(env.overlay._done_rows)} (visible undo in panel)")


def g3():
    """day popup wording for finished/archived/waiting"""
    s.set_status(ids["tomorrow"], "끝남")
    w.refresh()
    w.show_day_tasks(TODAY + timedelta(days=1)); flush()
    dp = w.day_popup
    for i in range(dp.rows.count()):
        note("INFO", f"row: {dp.rows.item(i).text()!r}")
    grab(dp, "day-finished")
    w.show_day_tasks(TODAY + timedelta(days=7)); flush()
    for i in range(dp.rows.count()):
        note("INFO", f"row(wait): {dp.rows.item(i).text()!r}")
    w.show_day_tasks(TODAY); flush()
    for i in range(dp.rows.count()):
        note("INFO", f"row(today): {dp.rows.item(i).text()!r}")
    grab(dp, "day-today")


def g4():
    """quick entry points"""
    seen = {}
    arrow = w.findChild(QToolButton, "masthead.quickMenu")
    note("INFO", f"quick menu actions: {[a.text() for a in arrow.menu().actions()] if arrow.menu() else None}")
    for a in (arrow.menu().actions() if arrow.menu() else []):
        if a.isSeparator(): continue
        w.entry = None
        a.trigger(); flush()
        cls = type(w.entry).__name__ if w.entry is not None else None
        dlg = w.dialog
        note("RESULT", f"menu '{a.text()}': entry={cls} entryName={w.entry.objectName() if w.entry else None} inputWindowVisible={bool(dlg and dlg.isVisible())}")
        if w.entry and w.entry.isVisible(): w.entry.reject()
        if dlg and dlg.isVisible(): dlg.reject()
        flush()
    # panel button
    ov = env.overlay
    from PySide6.QtWidgets import QPushButton as PB
    for wd in (ov.header, ov.body):
        for b in wd.findChildren(PB):
            if "빠른" in b.text():
                note("INFO", f"panel button {b.text()!r}")
                w.entry = None
                b.click(); flush()
                note("RESULT", f"panel 빠른 입력 -> entry={type(w.entry).__name__ if w.entry else None} manualEntry={w.entry.objectName() if w.entry else None} dialog={bool(w.dialog and w.dialog.isVisible())}")
                if w.entry and w.entry.isVisible(): w.entry.reject()
                if w.dialog and w.dialog.isVisible(): w.dialog.reject()
    # day popup register
    w.show_day_tasks(TODAY + timedelta(days=3)); flush()
    w.day_popup.register.click(); flush()
    note("RESULT", f"day popup 이 날짜로 등록 -> due={fld(w.entry,'manual.due').text()!r}")
    # now fill and register -> day popup list updates?
    fld(w.entry, "manual.name").setText("팝업등록"); QTest.keyClick(fld(w.entry, "manual.name"), Qt.Key_Return); flush()
    dp = w.day_popup
    note("RESULT", f"after registering from day popup: day popup visible={dp.isVisible()} rows={[dp.rows.item(i).text().splitlines()[0] for i in range(dp.rows.count())][-3:]} entry visible={w.entry.isVisible()}")
    # day popup + quick entry: which one is on top / tab out
    # drag tasks on popup disabled; double-click row opens detail modal
    # register via panel when hotkey failed etc skipped


def fld(e, n): return e.findChild(QLineEdit, n)


def g5():
    """rapid repeat: Enter twice, button double click, popup open 5 times"""
    for i in range(5):
        w.open_quick_entry(); flush()
    from PySide6.QtWidgets import QDialog
    n = len([d for d in w.findChildren(QDialog) if d.objectName() == "manualEntry" and d.isVisible()])
    note("RESULT", f"5x open_quick_entry -> visible popups={n}")
    e = w.entry
    fld(e, "manual.name").setText("연타")
    for _ in range(3):
        QTest.keyClick(fld(e, "manual.name"), Qt.Key_Return)
    flush()
    note("RESULT", f"3x Enter -> tasks named 연타: {len([t for t in s.tasks() if t['title']=='연타'])} dialogs={[p[2][:30] for p in H.POPUPS[-3:]]}")
    # register then immediately open again, type same title: duplicate question
    e = w.open_quick_entry(); flush()
    fld(e, "manual.name").setText("연타"); H.POPUPS.clear()
    QTest.keyClick(fld(e, "manual.name"), Qt.Key_Return); flush()
    note("RESULT", f"same title again no date: tasks={len([t for t in s.tasks() if t['title']=='연타'])} dlg={[p[2][:40] for p in H.POPUPS]}")


{"g1": g1, "g2": g2, "g3": g3, "g4": g4, "g5": g5}[which]()
H.finish()
