"""F: naive-user flows on quick popup / day popup / detail / panel / board / settings."""
import os, sys
from datetime import timedelta
import sw_harness as H
from sw_harness import *
from PySide6.QtWidgets import QLineEdit, QPushButton, QLabel, QComboBox, QToolButton, QDialog
from PySide6.QtGui import QKeySequence

which = sys.argv[1] if len(sys.argv) > 1 else "f1"
env = H.build()
w, s = env.win, env.store
w.activateWindow(); flush()
d = lambda n: (TODAY + timedelta(days=n)).isoformat()  # noqa
ids = env.ids


def fld(e, n): return e.findChild(QLineEdit, n)
def names(): return sorted((t["title"], t["due"], t.get("due_time") or "") for t in s.tasks())


def preview(e):
    lab = e.findChild(QLabel, "manual.duePreview")
    return lab.text() if lab else None


def errtext(e):
    lab = e.findChild(QLabel, "manual.error")
    return lab.text() if lab else None


def f1():
    cases = ["내일", "모레", "오늘", "글피", "다음 주 금요일", "다음주 금요일", "다음주 금", "이번 주 금요일", "이번주 금요일", "금요일",
             "담주 수요일", "내일 3시", "12월 25일", "12/25", "12.25", "1/5", "12/8", "12/1", "11/1", "3/1", "2026-12-9",
             "20261225", "내일모레", "3일 뒤", "일주일 뒤", "다음 달", "이번 달 말", "월말", "12월말", "오늘+3", "ㄴㅇ", "  내일  ", "내일\t", "２０２６-１２-２５", "2026/12/25", "12-25",
             "26-12-25", "2027-1-5", "31일", "25일"]
    for c in cases:
        e = w.open_quick_entry(); flush()
        fld(e, "manual.name").setText("T " + c)
        fld(e, "manual.due").setText(c); flush()
        pv = preview(e)
        H.POPUPS.clear()
        QTest.keyClick(fld(e, "manual.name"), Qt.Key_Return); flush()
        reg = [t for t in s.tasks() if t["title"] == "T " + c.strip()]
        note("DATE", f"{c!r:22} preview={pv!r:28} -> registered={reg[0]['due'] if reg else None} popup={e.isVisible()} dlg={[p[2][:40] for p in H.POPUPS]} err={errtext(e)!r}")
        if e.isVisible():
            e.reject(); flush()


def f2():
    # chip Enter
    e = w.open_quick_entry(); flush()
    fld(e, "manual.name").setText("칩엔터")
    chip = [b for b in e.findChildren(QPushButton) if b.objectName() == "manual.chip"][1]
    chip.setFocus(); flush()
    QTest.keyClick(chip, Qt.Key_Return); flush()
    note("RESULT", f"chip Enter: due={fld(e,'manual.due').text()!r} visible={e.isVisible()} tasks={names()}")
    # Space on chip
    chip3 = [b for b in e.findChildren(QPushButton) if b.objectName() == "manual.chip"][2]
    chip3.setFocus(); QTest.keyClick(chip3, Qt.Key_Space); flush()
    note("RESULT", f"chip Space: due={fld(e,'manual.due').text()!r}")
    # Tab order
    order = []
    e.activateWindow(); fld(e, "manual.name").setFocus(); flush()
    for _ in range(14):
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab); flush()
        fw = QApplication.focusWidget()
        order.append((fw.objectName() or type(fw).__name__) + ":" + (getattr(fw, "text", lambda: "")() if hasattr(fw, "text") else "")[:8])
    note("INFO", f"tab order from name: {order}")
    # Esc while a combo popup is open etc skipped. Escape closes popup w/ typed text -> lost?
    fld(e, "manual.name").setText("쓰던 글")
    QTest.keyClick(fld(e, "manual.name"), Qt.Key_Escape); flush()
    note("RESULT", f"Esc with typed text: popup visible={e.isVisible()} (text lost silently?)")
    e2 = w.open_quick_entry(); flush()
    note("RESULT", f"reopen: name={fld(e2,'manual.name').text()!r}")
    e2.reject()
    # past date dialogs
    for ans, label in ((QMessageBox.Yes, "Yes"), (QMessageBox.No, "No"), (QMessageBox.Cancel, "Cancel")):
        H.ANSWERS["question"] = ans
        H.POPUPS.clear()
        e = w.open_quick_entry(); flush()
        fld(e, "manual.name").setText("지난날짜 " + label); fld(e, "manual.due").setText("12/5")
        QTest.keyClick(fld(e, "manual.name"), Qt.Key_Return); flush()
        reg = [t for t in s.tasks() if t["title"] == "지난날짜 " + label]
        note("RESULT", f"12/5 answer={label}: due={reg[0]['due'] if reg else None} visible={e.isVisible()} dlg={[p[2].replace(chr(10),' / ')[:150] for p in H.POPUPS]}")
        if e.isVisible(): e.reject(); flush()
    H.ANSWERS["question"] = QMessageBox.Yes
    # full past date
    H.POPUPS.clear()
    e = w.open_quick_entry(); flush()
    fld(e, "manual.name").setText("완전지난"); fld(e, "manual.due").setText("2026-12-01")
    QTest.keyClick(fld(e, "manual.name"), Qt.Key_Return); flush()
    note("RESULT", f"2026-12-01: dlg={[p[2][:60] for p in H.POPUPS]} reg={[t['due'] for t in s.tasks() if t['title']=='완전지난']}")


def f3():
    """closing main window mid-flow"""
    e = w.open_quick_entry(); flush()
    fld(e, "manual.name").setText("작성 중")
    fld(e, "manual.due").setText("내일")
    w.show_day_tasks(TODAY + timedelta(days=4)); flush()
    note("INFO", f"before close: quick={e.isVisible()} day={w.day_popup.isVisible()}")
    w.close(); flush()
    note("RESULT", f"after X: main={w.isVisible()} quick={e.isVisible()} day={w.day_popup.isVisible()} hidden_with_window={len(w._hidden_with_window)}")
    # now show main again (no hotkey in between)
    w.show(); flush()
    note("RESULT", f"main shown again: quick={e.isVisible()} day={w.day_popup.isVisible()} name={fld(e,'manual.name').text()!r}")
    w.close(); flush()
    e2 = w.open_quick_entry(); flush()
    note("RESULT", f"hotkey/tray 빠른 입력 while main hidden with draft: same popup={e2 is e} visible={e2.isVisible()} name={fld(e2,'manual.name').text()!r}")
    w.show(); flush()
    try:
        note("RESULT", f"main shown: old draft popup visible={e.isVisible()}")
    except RuntimeError:
        note("RESULT", "old draft popup was deleted (typed text '작성 중' lost)")
    e = e2
    # close with day popup only, then hotkey popup, then main show
    w.close(); flush()
    note("INFO", f"after 2nd X: quick={e.isVisible()} day={w.day_popup.isVisible()}")
    w.show_day_tasks(TODAY); flush()
    note("RESULT", f"show_day_tasks while main hidden: main={w.isVisible()} day={w.day_popup.isVisible()}")
    # register via quick while hidden -> tray
    class Tray:
        msgs = []
        def showMessage(self, *a): Tray.msgs.append(a)
    w.tray = Tray()
    e3 = w.open_quick_entry(); flush()
    fld(e3, "manual.name").setText("숨김중등록"); QTest.keyClick(fld(e3, "manual.name"), Qt.Key_Return); flush()
    note("RESULT", f"register while hidden: tray msgs={Tray.msgs} _tray_undo={getattr(w,'_tray_undo',None) is not None}")
    # day popup is visible and window hidden; registered via 'register' button
    w.show(); flush()


def f4():
    """settings change while popup open"""
    e = w.open_quick_entry(); flush()
    fld(e, "manual.name").setText("공문 접수 확인"); fld(e, "manual.due").setText("내일"); flush()
    cat = e.findChild(QComboBox, "manual.category")
    s.save_category("학사연구")
    flush(); QTest.qWait(300); flush()
    note("RESULT", f"category added while open: items={[cat.itemText(i) for i in range(cat.count())]}")
    cat.setCurrentIndex(cat.findData("학사연구")); cat.activated.emit(cat.currentIndex()); flush()
    # remove category used
    from schedule_helper.workspace_metadata import archive_category  # may not exist
    return


def f4b():
    if os.environ.get("SW_SETTINGS"):
        nav(env, "settings")
    e = w.open_quick_entry(); flush()
    fld(e, "manual.name").setText("공문 접수 확인"); fld(e, "manual.due").setText("내일"); flush()
    cat = e.findChild(QComboBox, "manual.category")
    cats = {c["name"]: c["id"] for c in s.categories()}
    note("INFO", f"cats={cats}")
    s.save_habit("category", "공문", str(cats["행정"])); s.save_habit("reminder_start", "공문", "3")
    w.refresh(); flush(); QTest.qWait(200); flush()
    note("RESULT", f"habit added: category={cat.currentData()!r} note={e.findChild(QLabel,'manual.categoryNote').text()!r} summary={e.findChild(QLabel,'manual.habitSummary').text()!r}")
    cat.setCurrentIndex(cat.findData("연구")); cat.activated.emit(cat.currentIndex()); flush()
    # archive that category while open
    s.delete_category(cats["연구"], archive=True)
    from schedule_helper import metadata_bus
    note("INFO", f"bus module: {[n for n in dir(metadata_bus) if not n.startswith('_')]}")
    w.refresh(); flush(); QTest.qWait(200); flush()
    note("RESULT", f"category archived while selected: current={cat.currentData()!r} note={e.findChild(QLabel,'manual.categoryNote').text()!r}")
    QTest.keyClick(fld(e, "manual.name"), Qt.Key_Return); flush()
    note("RESULT", f"registered: {[(t['title'], t['category']) for t in s.tasks() if t['title']=='공문 접수 확인']} err={errtext(e)!r} visible={e.isVisible()} popups={H.POPUPS[-2:]}")


def f5():
    """same task in day popup + detail + panel"""
    from schedule_helper import qt_details
    tid = ids["tomorrow"]
    day = TODAY + timedelta(days=1)
    w.show_day_tasks(day); flush()
    dp = w.day_popup
    note("INFO", f"day popup rows={dp.rows.count()}")
    t = task(env, tid)
    dlg = qt_details.build_task_dialog(w, s, t, None); dlg.show(); flush()
    # complete via panel while detail open
    from PySide6.QtWidgets import QCheckBox
    env.overlay._complete_from_card(tid, "내일 회의 자료", QCheckBox()); flush()
    note("RESULT", f"completed via panel; day popup still lists it? rows={[dp.rows.item(i).text().splitlines()[0] for i in range(dp.rows.count())]} subtitle={[dp.rows.item(i).text().splitlines()[1] for i in range(dp.rows.count()) if tid==dp.rows.item(i).data(Qt.UserRole)]}")
    # detail: change title and save -> stale?
    for edit in dlg.findChildren(QLineEdit):
        if edit.objectName().endswith("title") or edit.text() == "내일 회의 자료":
            edit.setText("내일 회의 자료 (수정)")
            break
    saves = [b for b in dlg.findChildren(QPushButton) if b.text() == "변경 저장"]
    H.POPUPS.clear()
    saves[0].click(); flush()
    note("RESULT", f"detail save after external complete: popups={[(p[0], p[2][:90]) for p in H.POPUPS]} title now={task(env, tid) and task(env, tid)['title']} state={state(env, tid)} dialogVisible={dlg.isVisible()}")
    note("INFO", f"undo button after save: {getattr(w,'task_undo_button',None) is not None}")
    # undo the complete via panel row after the title changed
    rows = list(env.overlay._done_rows)
    note("INFO", f"panel done rows={[r['title'] for r in rows]}")
    if rows:
        H.POPUPS.clear()
        env.overlay._undo_done(rows[0]); flush()
        note("RESULT", f"panel 되돌리기 after later edit: popups={[(p[0], p[2][:120]) for p in H.POPUPS]} state={state(env, tid)} rows_left={len(env.overlay._done_rows)}")
    dlg.close()


def f6():
    """panel row vs main window undo button, double undo"""
    tid = ids["today"]
    from PySide6.QtWidgets import QCheckBox
    env.overlay._complete_from_card(tid, "오늘 마감 업무", QCheckBox()); flush()
    note("INFO", f"state={state(env,tid)} rows={[r['title'] for r in env.overlay._done_rows]} btn={getattr(w,'task_undo_button',None) is not None}")
    # complete second task -> main button replaced
    tid2 = ids["nocat"]
    env.overlay._complete_from_card(tid2, "분류 없는 업무", QCheckBox()); flush()
    note("INFO", f"2nd complete rows={[r['title'] for r in env.overlay._done_rows]}")
    # press main button: undoes 2nd only
    w.task_undo_button.click(); flush()
    note("RESULT", f"main 변경 취소: s1={state(env,tid)} s2={state(env,tid2)} panel rows={[r['title'] for r in env.overlay._done_rows]} (row of undone task still offered?)")
    # click stale panel row of 2nd
    stale = [r for r in env.overlay._done_rows if r["id"] == tid2]
    if stale:
        H.POPUPS.clear()
        env.overlay._undo_done(stale[0]); flush()
        note("RESULT", f"stale row 되돌리기: s2={state(env,tid2)} popups={H.POPUPS}")
    # undo row 1 (older) via row
    r1 = [r for r in env.overlay._done_rows if r["id"] == tid]
    if r1:
        env.overlay._undo_done(r1[0]); flush()
        note("RESULT", f"older row undo: s1={state(env,tid)}")
    # complete → manual reopen via status menu → undo row
    env.overlay._complete_from_card(tid, "오늘 마감 업무", QCheckBox()); flush()
    from schedule_helper.qt_task_menu import move_task
    move_task(w, tid, "할 일"); flush()
    rows = [r for r in env.overlay._done_rows if r["id"] == tid]
    note("INFO", f"after complete+reopen via menu: rows for task={len(rows)}")
    if rows:
        H.POPUPS.clear()
        env.overlay._undo_done(rows[0]); flush()
        note("RESULT", f"row undo after reopen: popups={[(p[0], p[2][:100]) for p in H.POPUPS]} state={state(env,tid)}")


def f7():
    """board drag & drop"""
    H.fake_drag_on()
    nav(env, "board")
    t = ids["tomorrow"]
    drag_card(env, "할 일", t, "끝남")
    note("RESULT", f"drag to 끝남: {state(env,t)} undoBtn={getattr(w,'task_undo_button',None) is not None}")
    drag_card(env, "끝남", t, "할 일")
    note("RESULT", f"drag back to 할 일: {state(env,t)}")
    drag_card(env, "할 일", t, "기다리는 중")
    note("RESULT", f"drag to 기다리는 중 (no wait dialog answer): {state(env,t)} popups={H.POPUPS[-2:]}")
    # drag during nav switch
    t2 = ids["nocat"]
    def deliver(drag):
        nav(env, "calendar")  # screen switched while the drag is in flight
        nav(env, "board")
    H.FakeDrag.deliver = None
    r = rows(env, "할 일")
    start = card_center(env, "할 일", t2)
    FakeDrag = H.FakeDrag
    FakeDrag.deliver = deliver
    FakeDrag.instances.clear()
    QTest.mousePress(r.viewport(), Qt.MouseButton.LeftButton, pos=start)
    vp = r.viewport()
    try:
        QTest.mouseMove(vp, start + QPoint(0, 30)); QTest.mouseMove(vp, start + QPoint(0, 60))
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=start + QPoint(0, 60))
    except RuntimeError as ex:
        note("INFO", f"(script) old viewport gone after nav: {ex}")
    flush()
    note("RESULT", f"drag with screen switch: state={state(env,t2)} lanes={ {k: len(v) for k, v in lane_ids(env).items()} } section={w.section}")
    # rapid double drop of same card
    t3 = ids["far"]
    drag_card(env, "할 일", t3, "끝남"); drag_card(env, "끝남", t3, "끝남")
    note("RESULT", f"drop on same lane: {state(env,t3)}")
    # undo after drag
    w.task_undo_button and w.task_undo_button.click(); flush()
    note("INFO", f"undo after drags: t3 {state(env,t3)}")
    for lane, ids_ in lane_ids(env).items():
        note("INFO", f"lane {lane}: {len(ids_)}")


def f8():
    """settings habit/category page deeper"""
    from ui_ids import show_settings_category
    nav(env, "settings")
    show_settings_category(w, "habits"); flush()
    w.resize(900, 744); flush()
    page = w.settings_page.currentWidget()
    from PySide6.QtWidgets import QScrollArea, QGroupBox
    note("INFO", f"habits: groups={[g.title() for g in page.findChildren(QGroupBox)]}")
    for sa in page.findChildren(QScrollArea):
        sb = sa.verticalScrollBar(); hb = sa.horizontalScrollBar()
        note("INFO", f"scrollarea {sa.objectName()!r} v={sb.maximum()} h={hb.maximum()} vis={sa.isVisible()}")
        sb.setValue(sb.maximum())
    flush(); grab(w, "set-habits-900-bottom")
    show_settings_category(w, "categories"); flush()
    page = w.settings_page.currentWidget()
    for sa in page.findChildren(QScrollArea):
        note("INFO", f"cat scrollarea {sa.objectName()!r} v={sa.verticalScrollBar().maximum()} h={sa.horizontalScrollBar().maximum()} widget={sa.widget().sizeHint()} viewport={sa.viewport().size()}")
    for wd in (800, 860, 900, 960, 1000, 1100):
        w.resize(wd, 744); flush()
        for sa in w.settings_page.currentWidget().findChildren(QScrollArea):
            note("INFO", f"width {wd}: hscroll max={sa.horizontalScrollBar().maximum()}")


def f9():
    """min widths"""
    w.resize(900, 744); flush()
    nav(env, "board")
    for key in ("board",):
        for wd in (700, 800, 900):
            w.resize(wd, 700); flush()
            lanes = list(w._dashboard_board_rows.values())
            note("INFO", f"board width {wd}: lane widths={[r.parentWidget().width() for r in lanes]} win={w.size()} min={w.minimumSizeHint()}")
            grab(w, f"board-{wd}")


{"f1": f1, "f2": f2, "f3": f3, "f4": f4, "f4b": f4b, "f5": f5, "f6": f6, "f7": f7, "f8": f8, "f9": f9}[which]()
H.finish()
