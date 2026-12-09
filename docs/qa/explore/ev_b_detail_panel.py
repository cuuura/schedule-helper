"""B: detail dialog vs panel/undo/stale state."""
import sys
import ev_harness as H
from ev_harness import *  # noqa
from PySide6.QtWidgets import QCheckBox, QLineEdit, QPushButton, QComboBox

which = sys.argv[1]
H.fake_drag_on()
env = H.build()
w, ids, ov = env.win, env.ids, env.overlay


TITLES = {}


def dlg_fields(d, title=None):
    f = {}
    form = d.findChildren(QLineEdit)
    f["title"] = next(x for x in form if x.text() == (title or task(env, d.property("tid"))["title"]))
    f["status"] = next(c for c in d.findChildren(QComboBox) if c.count() == 4 and c.itemText(0) == "할 일")
    f["save"] = d.findChild(QPushButton, "task.detail.save")
    f["cancel"] = d.findChild(QPushButton, "task.detail.cancelTask")
    return f


def panel_box(title):
    return next(b for b in ov.body.findChildren(QCheckBox) if b.accessibleName() == f"{title} 완료")


def edit_on():
    w.refresh(); ov._toggle_edit(); flush()


def b_stale_complete_then_save():
    t = ids["tomorrow"]
    w.detail(t); flush()
    d = H.DETAILS[-1]
    f = dlg_fields(d, task(env, t)["title"])
    note("INFO", f"detail open for {t}; status combo={f['status'].currentText()}")
    edit_on()
    panel_box("내일 회의 자료").click(); flush()
    note("INFO", f"after panel complete: state={state(env, t)}")
    f["save"].click(); flush()
    note("INFO", f"after detail 변경 저장 (stale '할 일'): state={state(env, t)} popups={[p[1] for p in H.POPUPS]}")
    note("INFO", f"dialog still visible={d.isVisible()}")


def b_stale_title():
    t = ids["nocat"]
    w.detail(t); w.detail(t); flush()
    a, b = H.DETAILS[-2], H.DETAILS[-1]
    fa, fb = dlg_fields(a, "분류 없는 업무"), dlg_fields(b, "분류 없는 업무")
    fa["title"].setText("A에서 바꾼 제목")
    fa["save"].click(); flush()
    note("INFO", f"A saved: title={task(env, t)['title']}")
    fb["status"].setCurrentText("하는 중")
    fb["save"].click(); flush()
    note("INFO", f"B saved only status; title now={task(env, t)['title']} status={state(env, t)}  (expected A's title kept)")
    note("INFO", f"undo button={getattr(w, 'task_undo_button', None) is not None}")
    # undo B and see
    if getattr(w, "task_undo_button", None):
        w.task_undo_button.click(); flush()
        note("INFO", f"after undo of B: title={task(env, t)['title']} status={state(env, t)}")


def b_cancel_undo():
    t = ids["nocat"]
    w.detail(t); flush()
    d = H.DETAILS[-1]
    f = dlg_fields(d, task(env, t)["title"])
    f["cancel"].click(); flush()
    note("INFO", f"after cancel: state={state(env, t)} dialog visible={d.isVisible()} undo_btn={getattr(w, 'task_undo_button', None) is not None}")
    note("INFO", f"status bar msg='{w.statusBar().currentMessage()}'")
    # archive from menu then find
    t2 = ids["far"]
    qt_task_menu.archive(w, t2); flush()
    note("INFO", f"archive via menu: state={state(env, t2)} undo_btn={getattr(w, 'task_undo_button', None) is not None}")
    note("INFO", f"in lanes? {[t2 in v for v in lane_ids(env).values()]}")
    # cell search for archived
    nav(env, "records")
    note("INFO", f"records page text probe: {[w.plan_panel.findChildren(type(w.plan_panel))[:0]]}")


def b_panel_toggle():
    edit_on()
    t = ids["today"]
    box = panel_box("오늘 마감 업무")
    for i in range(7):
        box.click() if i == 0 else None
    flush()
    note("INFO", f"after click: state={state(env, t)} done rows={len(ov._done_rows)}")
    # undo
    undo = [b for b in ov.body.findChildren(QPushButton) if b.property("role") == "undo"]
    note("INFO", f"undo buttons in panel={len(undo)}")
    undo[0].click(); flush()
    note("INFO", f"after panel undo: state={state(env, t)} done rows={len(ov._done_rows)}")
    # complete, then edit task from main (reopen via menu), then panel undo => conflict?
    panel_box("오늘 마감 업무").click(); flush()
    undo = [b for b in ov.body.findChildren(QPushButton) if b.property("role") == "undo"]
    qt_task_menu.save_changes(w, t, status="하는 중"); flush()  # another view reopens it
    note("INFO", f"after other-view reopen: state={state(env, t)} (panel done rows={len(ov._done_rows)})")
    undo = [b for b in ov.body.findChildren(QPushButton) if b.property("role") == "undo"]
    note("INFO", f"panel undo rows still shown={len(undo)}")
    if undo:
        undo[0].click(); flush()
        note("INFO", f"clicked stale panel undo: state={state(env, t)}")
    # expiry
    panel_box("내일 회의 자료").click(); flush()
    n0 = len(ov._done_rows)
    import time
    end = time.time() + 7
    while time.time() < end:
        app.processEvents(); time.sleep(0.05)
    note("INFO", f"rows={[(e['title']) for e in ov._done_rows]} after 7s: done rows {n0}->{len(ov._done_rows)}; state={state(env, ids['tomorrow'])}; main undo btn={getattr(w, 'task_undo_button', None) is not None}")
    note("INFO", f"after 7s: where is undo? Task is finished; the only way back is the main window 업무 기록/menu 완료 취소")


def b_reminder():
    t = ids["tomorrow"]
    ov.show_reminder("내일 회의 자료", "마감 1일 전\n기한 12/10", mode="persistent", task_id=t); flush()
    a = ov._alert
    btn = lambda text: next(b for b in a.findChildren(QPushButton) if b.text() == text)  # noqa
    btn("완료").click(); flush()
    note("INFO", f"reminder 완료 -> state={state(env, t)} alert visible={a.isVisible()}")
    undo = next(b for b in a.findChildren(QPushButton) if b.property("role") == "undo")
    undo.click(); flush()
    note("INFO", f"되돌리기 -> state={state(env, t)} alert visible={a.isVisible()}")
    # new card, 완료 then 확인 then check; also complete then completes from main
    ov.show_reminder("내일 회의 자료", "마감 1일 전", mode="persistent", task_id=t); flush()
    a = ov._alert
    btn("완료").click(); flush()
    btn2 = next(b for b in a.findChildren(QPushButton) if b.text() == "확인")
    btn2.click(); flush()
    note("INFO", f"완료 -> 확인: state={state(env, t)} visible={a.isVisible()}; undo reachable? main undo={getattr(w, 'task_undo_button', None) is not None}")
    # card for already completed task: click 완료
    ov.show_reminder("내일 회의 자료", "마감 1일 전", mode="persistent", task_id=t); flush()
    a = ov._alert
    btn("완료").click(); flush()
    note("INFO", f"완료 on already-finished task: state={state(env, t)} ; card now={[x.text() for x in a.findChildren(QPushButton)]}")
    # card whose task was archived
    t2 = ids["nocat"]
    ov.show_reminder("분류 없는 업무", "마감", mode="persistent", task_id=t2); flush()
    a = ov._alert
    PlanningStore(env.store).archive_task(t2); w.refresh(); flush()
    note("INFO", f"card for archived task still visible={a.isVisible()}")
    btn("완료").click(); flush()
    note("INFO", f"완료 on archived task: card={[x.text() for x in a.findChildren(QPushButton)]} visible={a.isVisible()}")
    # undo on completed then main close
    # 상세 button
    ov.show_reminder("먼 미래 업무", "마감", mode="persistent", task_id=ids["far"]); flush()
    a = ov._alert
    btn("상세").click(); flush()
    note("INFO", f"상세 -> details open={len(H.DETAILS)} alert visible={a.isVisible()}")


def b_two_panel_detail():
    edit_on()
    t = ids["tomorrow"]
    b = next(b for b in ov.body.findChildren(QPushButton) if b.accessibleName() == "내일 회의 자료 상세")
    b.click(); b.click(); flush()
    note("INFO", f"two clicks on 상세 -> detail dialogs={len(H.DETAILS)}")


globals()["b_" + which]()
H.finish()
