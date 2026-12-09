"""C: 업무 기록 (변경 이력 restore, search special chars, report, archived view) and main search."""
import sys
import ev_harness as H
from ev_harness import *  # noqa
from PySide6.QtCore import QDate

which = sys.argv[1]
H.fake_drag_on()
env = H.build()
w, ids = env.win, env.ids
pp = w.plan_panel


def records_view(kind, term=""):
    nav(env, "records")
    pp.record_kind.setCurrentText(kind)
    pp.term.setText(term)
    pp.refresh(); flush()
    t = pp.records
    out = []
    for r in range(t.rowCount()):
        out.append([t.item(r, c).text() if t.item(r, c) else "" for c in range(t.columnCount())])
    return out


def c_history_restore():
    t = ids["nocat"]
    qt_task_menu.save_changes(w, t, status="하는 중"); flush()   # change 1
    qt_task_menu.save_changes(w, t, category="행정"); flush()    # change 2 (later edit)
    rows = records_view("변경 이력")
    for r in rows[:6]:
        note("INFO", f"history row: {r}")
    # try to restore the OLDEST change (the status one)
    tbl = pp.records
    target = next(i for i in range(tbl.rowCount()) if "하는 중" in tbl.item(i, 2).text())
    tbl.setCurrentCell(target, 0)
    pp._open_record(); flush()
    note("INFO", f"restore old change: status={state(env, t)} cat={task(env, t)['category']!r} feedback='{pp.feedback.text()}' popups={[p[1:] for p in H.POPUPS][-2:]}")
    # restore newest
    rows = records_view("변경 이력")
    tbl.setCurrentCell(0, 0)
    pp._open_record(); flush()
    note("INFO", f"restore newest: status={state(env, t)} cat={task(env, t)['category']!r} feedback='{pp.feedback.text()}'")
    rows = records_view("변경 이력")
    for r in rows[:4]:
        note("INFO", f"history row after: {r}")
    # restore the status change now (newest is closed) -> both should be possible?
    tbl = pp.records
    target = next((i for i in range(tbl.rowCount()) if "하는 중" in tbl.item(i, 2).text() and "복구" in tbl.item(i, 3).text()), None)
    note("INFO", f"status change restorable now? row={target}")
    if target is not None:
        tbl.setCurrentCell(target, 0); pp._open_record(); flush()
        note("INFO", f"after restoring older: status={state(env, t)} cat={task(env, t)['category']!r}")
    # change history of complete + registration undo
    c = ids["today"]
    w.complete(c); flush()
    rows = records_view("변경 이력", "오늘")
    note("INFO", f"history for 오늘: {rows[:3]}")
    # undo registration of a task that other task anchors? skip
    # 변경 이력 for task archived
    qt_task_menu.archive(w, ids["tomorrow"]); flush()
    rows = records_view("변경 이력", "내일")
    note("INFO", f"history for archived task: {rows[:3]}")
    tbl = pp.records
    tbl.setCurrentCell(0, 0)
    pp._open_record(); flush()
    note("INFO", f"restore archive: state={state(env, ids['tomorrow'])}")


def c_search_special():
    for term in ["%", "_", "'", '"', "\\", "[", "*", "<b>", "&", "100%", ".*", "'; DROP TABLE tasks;--", "내일 회의", "  ", "ＡＢＣ", "😀"]:
        try:
            rows = records_view("업무 자료 검색", term)
            note("INFO", f"records search {term!r}: {len(rows)} rows; first={rows[0][:3] if rows else None}")
        except Exception as e:
            note("DEFECT?", f"records search {term!r} raised {type(e).__name__}: {e}")
        try:
            rows = records_view("업무 기록", term)
            note("INFO", f"history search {term!r}: {len(rows)} rows")
        except Exception as e:
            note("DEFECT?", f"history {term!r} raised {type(e).__name__}: {e}")
    nav(env, "dashboard")
    for term in ["%", "<b>", "\\", "(", "내일", "  내일  ", "ALL", "UPPER"]:
        w.search.setText(term); flush()
        note("INFO", f"main search {term!r}: lanes count={ {k: len(v) for k, v in lane_ids(env).items()} } summary={w.summary.accessibleName()}")
    w.search.setText(""); flush()


def c_report():
    nav(env, "records")
    pp.record_kind.setCurrentText("기간 보고")
    pp.earliest.setDate(QDate(2027, 1, 1)); pp.latest.setDate(QDate(2026, 1, 1))
    pp.refresh(); flush()
    t = pp.records
    note("INFO", f"reversed range report rows={t.rowCount()} feedback='{pp.feedback.text()}'")
    pp.earliest.setDate(QDate(1900, 1, 1)); pp.latest.setDate(QDate(2999, 12, 31))
    pp.refresh(); flush()
    note("INFO", f"huge range rows={t.rowCount()}")
    # archived view
    qt_task_menu.archive(w, ids["far"]); flush()
    rows = records_view("보관된 업무")
    note("INFO", f"archived kinds={[pp.record_kind.itemText(i) for i in range(pp.record_kind.count())]}")
    from schedule_helper.planning_ui import ARCHIVED_VIEW
    rows = records_view(ARCHIVED_VIEW)
    note("INFO", f"archived view rows={rows}")


globals()["c_" + which]()
H.finish()
