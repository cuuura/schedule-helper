"""G: stale context menus, double actions, selection after refresh."""
import sys
import ev_harness as H
from ev_harness import *  # noqa
from PySide6.QtGui import QAction

which = sys.argv[1]
H.fake_drag_on()
env = H.build()
w, ids, s = env.win, env.ids, env.store


def act(menu, name):
    a = menu.findChild(QAction, name)
    return a


def g_stale():
    t = ids["tomorrow"]
    m1 = qt_task_menu.build_menu(w, t)
    m2 = qt_task_menu.build_menu(w, t)
    act(m1, "task.menu.complete").trigger(); flush()
    note("INFO", f"complete via m1: {state(env, t)} undo={getattr(w, 'task_undo_button', None) is not None}")
    act(m2, "task.menu.complete").trigger(); flush()   # stale: menu still offers 완료
    note("INFO", f"complete via stale m2: {state(env, t)} popups={H.POPUPS[-1:]}")
    act(m2, "task.menu.wait").trigger(); flush()
    note("INFO", f"wait via stale m2 on finished: popups={H.POPUPS[-2:]} state={state(env, t)}")
    H.WAIT_ANSWER[0] = ((TODAY + timedelta(days=3)).isoformat() + " 09:00", False)
    act(m2, "task.menu.wait").trigger(); flush()
    note("INFO", f"wait answered on finished: state={state(env, t)} popups={H.POPUPS[-1:]}")
    H.WAIT_ANSWER[0] = None
    act(m2, "task.menu.status.하는 중").trigger(); flush()
    note("INFO", f"status via stale m2 -> {state(env, t)}  (finished task silently reopened by an old menu)")
    # archived
    m3 = qt_task_menu.build_menu(w, t)
    PlanningStore(s).archive_task(t); w.refresh(); flush()
    for name in ("task.menu.complete", "task.menu.due", "task.menu.status.할 일", "task.menu.category.행정", "task.menu.archive", "task.menu.open"):
        a = act(m3, name)
        if a is None:
            note("INFO", f"{name}: not offered"); continue
        try:
            a.trigger(); flush()
            note("INFO", f"stale-archived {name}: ok state={state(env, t)} popups={H.POPUPS[-1:]} details={len(H.DETAILS)}")
        except Exception as e:
            note("DEFECT?", f"stale-archived {name}: {type(e).__name__} {e}")
    note("INFO", f"final: {state(env, t)}")


def g_selection():
    nav(env, "board")
    t = ids["doing"]
    w.select_task(t); flush()
    note("INFO", f"selected={w.task_selection}")
    # task disappears (archived) while selected, refresh
    PlanningStore(s).archive_task(t); w.refresh(); flush()
    note("INFO", f"selection after archive={w.task_selection}")
    # open detail of archived (stale card) via detail()
    w.detail(t); flush()
    note("INFO", f"detail(archived) -> details={len(H.DETAILS)}")
    # open_calendar_task for archived id
    w.open_calendar_task(TODAY, t); flush()
    note("INFO", f"open_calendar_task archived -> popup={w.day_popup.isVisible() if w.day_popup else None}")
    # context menu via keyboard on an empty lane
    from PySide6.QtTest import QTest
    r = rows(env, "끝남")
    QTest.keyClick(r, Qt.Key.Key_Menu); flush()
    note("INFO", f"menu key on lane: menus={len(H.MENUS)}")
    # group of headings (briefing) context menu
    nav(env, "briefing")
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtWidgets import QApplication
    for i in (0, 1):
        it = w.entries.item(i)
        p = w.entries.visualItemRect(it).center()
        n = len(H.MENUS)
        QApplication.sendEvent(w.entries.viewport(), QContextMenuEvent(QContextMenuEvent.Reason.Mouse, p, w.entries.viewport().mapToGlobal(p)))
        note("INFO", f"briefing row {i} ({it.text().splitlines()[0]!r}) right-click -> menu opened={len(H.MENUS) > n}")


def g_multi_window():
    # close the workspace, reopen via overlay's open_dashboard, popup/detail interplay
    t = ids["tomorrow"]
    w.detail(t); flush()
    d = H.DETAILS[-1]
    w.close(); flush()
    note("INFO", f"after main close: detail visible={d.isVisible()} main={w.isVisible()}")
    # change from panel while main closed; refresh anyway
    w.complete(t); flush()
    note("INFO", f"completed while main hidden; detail still shows old status; details visible={d.isVisible()}")
    # quick entry open then close main
    w.show(); w.open_quick_entry(); flush()
    e = w.entry
    w.close(); flush()
    note("INFO", f"quick entry visible after main close={e.isVisible() if e else None}")


globals()["g_" + which]()
H.finish()
