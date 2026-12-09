"""Today's briefing: what to look at today, grouped (Qt-free so the screen and tests share one rule)."""
from __future__ import annotations

from datetime import date, timedelta

from .display_text import schedule_with_relative
from .task_semantics import board_order, deadline_note

GROUPS = ("마감 초과", "오늘 마감", "오늘 재확인", "학사 일정", "이번 주", "이후·기한 없음")
ACADEMIC_ROW = "academic/"  # a 학사 일정 row's id is this plus its first day; the window opens that day (open_academic_screen)


def briefing_groups(tasks, overdue, today: date, academic_today=(), *, term=""):
    """[(heading, [(identifier, title, note)])] for unfinished `tasks`; empty groups are left out.

    `overdue` maps a task id to the shared overdue label (the board's rule). A task appears in the first
    group that fits: overdue, due today, re-check today, due or running this week, then the rest.
    `academic_today` is the 학사 일정 to show: event dicts (``AcademicEvents.events``: starting or in progress today, ending
    today, starting within a week; the search word does not hide them) or, as before, plain names of today's events.
    """
    today_text = today.isoformat()
    week_end = (today + timedelta(days=6)).isoformat()
    groups = {name: [] for name in GROUPS}
    taken = set()

    def put(name, task, prefix=""):
        note = deadline_note(task, today, overdue.get(task["id"], ""))
        groups[name].append((task["id"], task["title"], (prefix + note) + " · " + task["status"]))
        taken.add(task["id"])

    shown = [task for task in tasks if term in task["title"].casefold()]
    for task in board_order(shown, set(overdue), today):
        if task["id"] in overdue:
            put("마감 초과", task)
    for task in board_order(shown, set(overdue), today):
        if task["id"] not in taken and task.get("due") == today_text:
            put("오늘 마감", task)
    for task in board_order(shown, set(overdue), today):
        if task["id"] not in taken and task.get("recheck_date") == today_text:
            clock = task.get("recheck_time")
            put("오늘 재확인", task, "재확인 " + schedule_with_relative(today_text, today, clock) + " · ")
    names = [item for item in academic_today if isinstance(item, str)]
    for name in names:
        if term in name.casefold():
            groups["학사 일정"].append((ACADEMIC_ROW + today_text, name, "학사 일정 · 오늘"))
    events = [item for item in academic_today if not isinstance(item, str)]
    if events:
        from .academic_calendar import briefing_rows

        groups["학사 일정"].extend(briefing_rows(events, today, ACADEMIC_ROW))
    for task in sorted((t for t in shown if t["id"] not in taken), key=lambda t: (t["due"] or "9999", t["id"])):
        due, start, end = task.get("due"), task.get("period_start"), task.get("period_end")
        this_week = (due and today_text < due <= week_end) or (
            not due and start and start <= week_end and (end or start) >= today_text)
        put("이번 주" if this_week else "이후·기한 없음", task)
    return [(name, rows) for name, rows in groups.items() if rows]
