"""D: calendar month/week navigation, cross-year, daily nav, briefing."""
import sys
from datetime import date
import ev_harness as H
from ev_harness import *  # noqa

which = sys.argv[1]
H.fake_drag_on()
env = H.build()
w, ids, s = env.win, env.ids, env.store


def chips(d):
    c = cell(env, d)
    return None if c is None else [e[1] for e in c.events]


def d_cross_year():
    a = s.add_manual("연말 업무", "2026-12-30")
    b = s.add_manual("연초 업무", "2027-01-02")
    c = s.add_manual("작년말 업무", "2026-12-31")
    nav(env, "calendar")
    w.refresh(); flush()
    note("INFO", f"Dec view: 12/30={chips(date(2026,12,30))} 1/2={chips(date(2027,1,2))}")
    w.nxt.click(); flush()
    note("INFO", f"Jan view {w.month_title.text()}: 12/30={chips(date(2026,12,30))} 12/31={chips(date(2026,12,31))} 1/2={chips(date(2027,1,2))}")
    w.nxt.click(); flush()
    note("INFO", f"Feb view: 1/31?={chips(date(2027,1,31))}")
    w.calendar_period.setCurrentIndex(1); flush()
    note("INFO", f"week view title={w.month_title.text()} anchor={w.week_anchor}")
    for i in range(12):
        w.prev.click(); flush()
    note("INFO", f"after 12 prev weeks: {w.month_title.text()} month={w.view_month}")
    # jump week across year boundary
    w.week_anchor = date(2026, 12, 28); w.view_month = date(2026, 12, 1); w.refresh(); flush()
    note("INFO", f"week 12/28: {[(d, chips(d)) for d in [date(2026,12,30), date(2027,1,2)]]} title={w.month_title.text()}")
    w.nxt.click(); flush()
    note("INFO", f"next week title={w.month_title.text()} month_view={w.view_month} chips 1/2={chips(date(2027,1,2))}")
    # switch back to monthly: which month?
    w.calendar_period.setCurrentIndex(0); flush()
    note("INFO", f"back to 월간: {w.month_title.text()}")
    # 오늘 button
    w.current.click(); flush()
    note("INFO", f"오늘: {w.month_title.text()} selected={w.selected_day}")
    # rapid month switching
    for i in range(60):
        (w.nxt if i % 3 else w.prev).click()
    flush()
    note("INFO", f"after 60 rapid clicks: {w.month_title.text()}")
    # extremes
    w.view_month = date(9999, 12, 1)
    try:
        w.nxt.click(); flush()
        note("INFO", f"year 9999 next -> {w.month_title.text()}")
    except Exception as e:
        note("DEFECT?", f"next past 9999 raised {type(e).__name__}: {e}")
    w.view_month = date(1, 1, 1)
    try:
        w.prev.click(); flush()
        note("INFO", f"year 1 prev -> {w.month_title.text()}")
    except Exception as e:
        note("DEFECT?", f"prev before year 1 raised {type(e).__name__}: {e}")


def d_daily():
    nav(env, "daily")
    note("INFO", f"daily title={w.title.text()} rows={w.entries.count()} selected={w.selected_day}")
    for i in range(3):
        w.nxt.click(); flush()
    note("INFO", f"after 3 next: title={w.title.text()} notice visible={w.day_notice.isVisible()}")
    w.current.click(); flush()
    note("INFO", f"오늘: title={w.title.text()} notice visible={w.day_notice.isVisible()}")
    # Esc key
    from PySide6.QtTest import QTest
    QTest.keyClick(w, Qt.Key.Key_Escape); flush()
    note("INFO", f"Esc -> section={w.section}")
    # daily with row of 학사/other entries: click a row of 반복 예정? use entries
    nav(env, "daily")
    w.selected_day = TODAY + timedelta(days=4); w._day_auto = False; w.refresh(); flush()
    note("INFO", f"day+4 rows={w.entries.count()} first={w.entries.item(0).text().splitlines()[0] if w.entries.count() else None}")
    # double click row opens detail?
    it = w.entries.item(0)
    w.entries.itemActivated.emit(it); flush()
    note("INFO", f"activated row -> details={len(H.DETAILS)}")
    # search with filter in daily
    w.search.setText("업무 03"); flush()
    note("INFO", f"daily search rows={w.entries.count()} empty visible={w.empty_note.isVisible() if hasattr(w.empty_note,'isVisible') else None}")
    w.search.setText("zzzz"); flush()
    note("INFO", f"daily search none rows={w.entries.count()} empty text='{w.empty_note.text() if hasattr(w.empty_note,'text') else ''}'")
    w.search.setText("")
    # category filter + switch screens + back
    w.category.setCurrentIndex(w.category.findData("연구")); flush()
    for k in ("board", "calendar", "briefing", "dashboard", "daily"):
        nav(env, k)
        note("INFO", f"cat filter persists on {k}: {w.category.currentData()!r} visible={w.category.isVisible()}")
    # briefing with category filter
    nav(env, "briefing")
    note("INFO", f"briefing rows with 연구 filter={w.entries.count()} (category filter ignored? briefing shows {w.category.isVisible()})")
    w.category.setCurrentIndex(0); flush()
    note("INFO", f"briefing rows without filter={w.entries.count()}")
    # briefing activate heading row
    for i in range(w.entries.count()):
        it = w.entries.item(i)
        note("INFO", f"briefing row {i}: {it.text().splitlines()[0][:40]!r} id={it.data(Qt.ItemDataRole.UserRole)}") if i < 6 else None
    w.entries.itemActivated.emit(w.entries.item(0)); flush()
    note("INFO", f"activate briefing heading -> popups={H.POPUPS[-1:]} details={len(H.DETAILS)}")


globals()["d_" + which]()
H.finish()
