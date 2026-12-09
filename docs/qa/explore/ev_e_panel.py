"""E: always-on panel behaviours."""
import sys
import ev_harness as H
from ev_harness import *  # noqa
from PySide6.QtWidgets import QCheckBox, QPushButton, QLabel

which = sys.argv[1]
H.fake_drag_on()
env = H.build()
w, ids, ov, s = env.win, env.ids, env.overlay, env.store


def undo_buttons():
    return [b for b in ov.body.findChildren(QPushButton) if b.property("role") == "undo"]


def boxes():
    return [b for b in ov.body.findChildren(QCheckBox)]


def texts():
    return [l.text() for l in ov.body.findChildren(QLabel) if l.text()]


def e_basic():
    note("INFO", f"header visible={ov.header.isVisible()} body visible={ov.body.isVisible()} geo={ov.body.geometry().getRect()} ws={w.geometry().getRect()}")
    note("INFO", f"count='{ov._count.text()}' shown={ov._shown} snapshot={len(ov._snapshot)}")
    grab(ov.body, "panel_body")
    grab(ov.header, "panel_header")
    w.refresh(); ov._toggle_edit(); flush()
    note("INFO", f"edit mode: boxes={len(boxes())} heading={ov._heading.text()}")
    grab(ov.body, "panel_body_edit")


def e_esc_undo():
    w.refresh(); ov._toggle_edit(); flush()
    box = next(b for b in boxes() if b.accessibleName() == "내일 회의 자료 완료")
    box.click(); flush()
    note("INFO", f"after complete: undo buttons={len(undo_buttons())}")
    ov._leave_edit(True); flush()   # Esc
    note("INFO", f"after Esc: undo buttons={len(undo_buttons())} done_rows={len(ov._done_rows)} state={state(env, ids['tomorrow'])} main undo={getattr(w, 'task_undo_button', None)}")
    # via hide / show
    w.refresh(); ov._toggle_edit(); flush()
    box = next(b for b in boxes() if b.accessibleName() == "오늘 마감 업무 완료")
    box.click(); flush()
    ov._toggle_visible(); flush()
    ov._toggle_visible(); flush()
    note("INFO", f"after hide/show shortcut: visible={ov._visible} editing={ov._editing} done_rows={len(ov._done_rows)} state={state(env, ids['today'])}")


def e_settings_while_cards():
    w.refresh(); ov._toggle_edit(); flush()
    box = next(b for b in boxes() if b.accessibleName() == "내일 회의 자료 완료")
    box.click(); flush()
    for content in ("0", "1", "2", "3"):
        s.set_setting("overlay_content", content); w.refresh(); flush()
        note("INFO", f"content={content}: shown={ov._shown} count='{ov._count.text()}' editing={ov._editing} undo={len(undo_buttons())}")
    s.set_setting("overlay_preparation_limit", "1"); w.refresh(); flush()
    note("INFO", f"limit=1 shown={ov._shown}")
    for width in ("narrow", "wide", "default"):
        s.set_setting("overlay_width_step", width); w.refresh(); flush()
        note("INFO", f"width_step={width}: body={ov.body.width()}")
    for step in ("short", "tall", "auto"):
        s.set_setting("overlay_height_step", step); w.refresh(); flush()
        note("INFO", f"height_step={step}: body={ov.body.height()}")
    s.set_setting("overlay_placement", "1"); w.refresh(); flush()
    note("INFO", f"placement=1 header={ov.header.geometry().getRect()} body={ov.body.geometry().getRect()} editing={ov._editing}")
    s.set_setting("overlay_placement", "2"); w.refresh(); flush()
    note("INFO", f"placement=2 header visible={ov.header.isVisible()} editing={ov._editing}")
    s.set_setting("overlay_placement", "0"); w.refresh(); flush()
    s.set_setting("overlay_content", "garbage"); s.set_setting("overlay_hover_transparency", "-5"); w.refresh(); flush()
    note("INFO", f"garbage settings handled; shown={ov._shown}")
    grab(ov.body, "panel_after_settings")


def e_toggle_many():
    w.refresh(); ov._toggle_edit(); flush()
    b = next(b for b in boxes() if b.accessibleName() == "오늘 마감 업무 완료")
    # simulate rapid clicks on the same stale widget without processing events
    for i in range(5):
        try:
            b.click()
        except RuntimeError as e:
            note("DEFECT?", f"click {i} RuntimeError {e}")
            break
    flush()
    note("INFO", f"after 5 rapid clicks: state={state(env, ids['today'])} rows={len(ov._done_rows)} history rows for task=" +
         str(s._connection.execute("select count(*) from change_transactions").fetchone()[0]))
    # complete everything via panel
    for bx in list(boxes()):
        try:
            bx.click(); flush()
        except RuntimeError:
            pass
    note("INFO", f"after completing all: snapshot={len(ov._snapshot)} text={texts()[:6]}")
    grab(ov.body, "panel_all_done")


def e_empty_states():
    for t in s.tasks():
        s.set_status(t["id"], "끝남")
    w.refresh(); flush()
    note("INFO", f"all done panel texts={texts()}")
    grab(ov.body, "panel_empty")
    s.set_setting("overlay_content", "0"); w.refresh(); flush()
    note("INFO", f"content=0 texts={texts()}")


globals()["e_" + which]()
H.finish()
