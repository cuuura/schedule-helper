"""A: day popup / calendar / board / filters / search / sizes."""
import sys
import ev_harness as H
from ev_harness import *  # noqa

which = sys.argv[1]
H.fake_drag_on()
env = H.build()
w = env.win
ids = env.ids


def a_smoke():
    note("INFO", f"lanes={lane_ids(env)}")
    note("INFO", f"summary={w.summary.accessibleName()}")
    for key in ("dashboard", "calendar", "board", "daily", "briefing", "annual", "records"):
        nav(env, key)
        grab(w, f"smoke_{key}")
        note("INFO", f"{key}: title={w.title.text()} entries={w.entries.count()}")


def a_popup_month():
    # popup, then change month: does the popup still list the day's tasks?
    d = TODAY + timedelta(days=4)
    c = cell(env, d)
    click_cell(c)
    p = w.day_popup
    note("INFO", f"popup rows before={p.rows.count()} heading={p.heading.text()}")
    w.nxt.click(); flush()
    note("INFO", f"after next month: popup visible={p.isVisible()} rows={p.rows.count()} empty={p.empty.isVisible()} heading={p.heading.text()} month={w.month_title.text()}")
    w.prev.click(); flush()
    note("INFO", f"after prev: rows={p.rows.count()}")
    # popup then switch screen
    nav(env, "board")
    note("INFO", f"popup visible after nav to board: {p.isVisible()} rows={p.rows.count()}")
    # search active
    nav(env, "dashboard")
    click_cell(cell(env, d))
    w.search.setText("업무 01"); flush()
    note("INFO", f"search '업무 01' with popup open: rows={p.rows.count()} total tasks that day=14")
    w.search.setText(""); flush()
    # category filter
    w.category.setCurrentIndex(w.category.findData("행정")); flush()
    note("INFO", f"category 행정: popup rows={p.rows.count()} heading={p.heading.text()}")
    w.category.setCurrentIndex(0); flush()
    # +N click
    c = cell(env, d)
    shown = c._layout()[2]
    note("INFO", f"cell shown chips={shown} of {len(c.events)}")
    try:
        r = c.more_rect() if hasattr(c, "more_rect") else None
        note("INFO", f"more_rect={r}")
    except Exception as e:
        note("INFO", f"more_rect err {e}")


def a_popup_close():
    d = TODAY + timedelta(days=4)
    click_cell(cell(env, d))
    p = w.day_popup
    # click another day
    click_cell(cell(env, TODAY + timedelta(days=5)))
    note("INFO", f"after other-day click: heading={p.heading.text()} rows={p.rows.count()} same_popup={w.day_popup is p}")
    # close main window
    w.close(); flush()
    note("INFO", f"after main close: popup visible={p.isVisible()} main visible={w.isVisible()}")
    # popup row double-click opening detail then register
    w.show(); flush()
    p.register.click(); flush()
    note("INFO", f"entry={w.entry}, visible={w.entry.isVisible() if w.entry else None}")


def a_rapid():
    import itertools
    cells = [cell(env, TODAY + timedelta(days=i)) for i in range(0, 10)]
    for c in cells * 3:
        click_cell(c)
        click_cell(c, c.chip_rect(0).center()) if c.events else None
    note("INFO", f"rapid done; details opened={len(H.DETAILS)} popup={w.day_popup.heading.text() if w.day_popup else None}")
    for dlg in H.DETAILS:
        note("INFO", f"detail title={dlg.windowTitle()} name={dlg.findChild(type(dlg.findChildren(H.QDialog)[0]) if dlg.findChildren(H.QDialog) else object)}")


def a_sizes():
    from PySide6.QtCore import QSize
    for key in ("dashboard", "calendar", "board", "daily", "briefing", "annual", "records"):
        nav(env, key)
        for (ww, hh) in ((300, 300), (520, 360), (900, 560), (2600, 1500)):
            w.resize(ww, hh); flush()
            note("INFO", f"{key} req {ww}x{hh} actual {w.width()}x{w.height()} minhint={w.minimumSizeHint().width()}x{w.minimumSizeHint().height()}")
            if (ww, hh) in ((300, 300), (520, 360)):
                grab(w, f"size_{key}_{ww}x{hh}")


def a_board_drag():
    nav(env, "board")
    t = ids
    # Esc / drop nowhere
    drag_card(env, "할 일", ids["tomorrow"], None)
    note("INFO", f"drag w/o drop: state={state(env, ids['tomorrow'])} drags={len(FakeDrag.instances)}")
    # same lane
    drag_card(env, "할 일", ids["tomorrow"], "할 일")
    note("INFO", f"same lane: state={state(env, ids['tomorrow'])} undo_btn={getattr(w, "task_undo_button", None)}")
    # wait with dismiss
    H.WAIT_ANSWER[0] = None
    drag_card(env, "할 일", ids["tomorrow"], "기다리는 중")
    note("INFO", f"drop on wait dismissed: state={state(env, ids['tomorrow'])} undo_btn={getattr(w, "task_undo_button", None)} sel={w.task_selection}")
    # drop on 끝남 then drag back
    drag_card(env, "할 일", ids["tomorrow"], "끝남")
    note("INFO", f"to 끝남: state={state(env, ids['tomorrow'])} undo={getattr(w, "task_undo_button", None) is not None}")
    drag_card(env, "끝남", ids["tomorrow"], "할 일")
    note("INFO", f"back to 할 일: state={state(env, ids['tomorrow'])}")
    # undo after
    if getattr(w, "task_undo_button", None):
        getattr(w, "task_undo_button", None).click(); flush()
        note("INFO", f"undo clicked -> state={state(env, ids['tomorrow'])}  (expected 끝남)")
    # finished -> wait
    ok = drop_on(env, "기다리는 중", mime_for(ids["done"], "끝남"))
    note("INFO", f"끝남 card dropped on wait accepted={ok} state={state(env, ids['done'])}")
    # done lane -> to doing
    ok = drop_on(env, "하는 중", mime_for(ids["done"], "끝남"))
    note("INFO", f"끝남 -> 하는 중 accepted={ok} state={state(env, ids['done'])}")
    # stale mime: source lane lies
    ok = drop_on(env, "끝남", mime_for(ids["doing"], "끝남"))
    note("INFO", f"stale mime (claims 끝남) onto 끝남 accepted={ok} state={state(env, ids['doing'])}")
    # drag with filter
    w.category.setCurrentIndex(w.category.findData("연구")); flush()
    note("INFO", f"filtered lanes={lane_ids(env)}")
    drag_card(env, "할 일", ids["today"], "하는 중")
    note("INFO", f"filtered drag today->doing: state={state(env, ids['today'])} category filter still={w.category.currentData()}")
    w.search.setText("zzz"); flush()
    note("INFO", f"search zzz lanes={lane_ids(env)}")
    w.search.setText(""); w.category.setCurrentIndex(0); flush()
    # drop of nonexistent/ archived task id
    ok = drop_on(env, "하는 중", mime_for(ids["arch"], "할 일"))
    note("INFO", f"archived id dropped accepted={ok}")
    ok = drop_on(env, "하는 중", mime_for(99999, "할 일"))
    note("INFO", f"missing id dropped accepted={ok}")
    ok = drop_on(env, "하는 중", mime_for("abc", "할 일"))
    note("INFO", f"bad id dropped accepted={ok}")


globals()["a_" + which]()
H.finish()
