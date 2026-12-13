"""Today's briefing: what to look at today, grouped (Qt-free so the screen and tests share one rule)."""
from __future__ import annotations

from datetime import date, timedelta

from .display_text import schedule_date, schedule_with_relative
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


# -- the briefing screen: summary, today's list in time order, 확인함, the week by day, folded extras --------------------------
REVIEW_KINDS = (("waiting", "대기 재확인"), ("annual", "연간 후보"), ("habit", "학습 제안"))
AI_CHANGE_ROWS = 8
AI_CHANGE_DAYS = 7


def _clock(value) -> str:
    text = (value or "")[:5]
    return text if len(text) == 5 and text[2] == ":" else ""


def summary_counts(tasks, overdue, today: date, term="", *, review_count=0, pending=0) -> dict:
    """The numbers of the briefing's one-line summary (the same tasks and search word as the lists)."""
    today_text = today.isoformat()
    shown = [task for task in tasks if term in task["title"].casefold()]
    late = {task["id"] for task in shown if task["id"] in overdue}
    return {"overdue": len(late),
            "due": sum(1 for task in shown if task["id"] not in late and (task.get("due") or "")[:10] == today_text),
            "recheck": sum(1 for task in shown if task["id"] not in late and task.get("recheck_date") == today_text),
            "review": review_count, "pending": pending}


def summary_text(counts: dict) -> str:
    names = (("overdue", "마감 초과"), ("due", "오늘 마감"), ("recheck", "오늘 재확인"), ("review", "확인함"), ("pending", "미처리 자료"))
    parts = [f"{name} {counts[key]}" for key, name in names if counts[key]]
    return " · ".join(parts) if parts else "오늘 처리할 항목이 없습니다"


def briefing_plan(tasks, overdue, today: date, academic_today=(), *, term="", recommended=frozenset(), review_kinds=(),
                  pending=0, ai_changes=(), opened=frozenset()):
    """The briefing as one flat list of lines, top to bottom (Qt-free):

    ``("summary", text)`` the one-line counts; ``("heading", key, text, collapsed)`` a section (``collapsed`` is None unless the
    section folds); ``("sub", text)`` a sub-heading inside a section; ``("row", id, title, note)``; ``("note", text)`` an
    empty-state line. An empty list means there is nothing at all to say.

    Order: 요약, 마감 초과, 오늘 할 일 (explicit times, then untimed due today and re-checks, then recommended starts today),
    확인함, 이번 주 (학사 일정, then the tasks by weekday), then the folded 구분별 업무량, 최근 AI 변경, 이후·기한 없음.
    ``tasks`` are the unfinished tasks, ``recommended`` the ids whose recommended start is today, ``review_kinds`` the kind of
    every 확인함 row, ``ai_changes`` ``[(task id or None, title, note)]`` newest first, ``opened`` the folded sections now open.
    """
    today_text, week_end = today.isoformat(), (today + timedelta(days=6)).isoformat()
    shown = [task for task in tasks if term in task["title"].casefold()]
    ordered = board_order(shown, set(overdue), today)
    taken: set = set()
    counts = summary_counts(tasks, overdue, today, term, review_count=len(review_kinds), pending=pending)

    def row(task, prefix=""):
        taken.add(task["id"])
        return ("row", task["id"], task["title"],
                prefix + deadline_note(task, today, overdue.get(task["id"], "")) + " · " + task["status"])

    late = [row(task) for task in ordered if task["id"] in overdue]
    # -- 오늘 할 일: explicit times first, then untimed, then recommended starts --
    timed, untimed, starts = [], [], []
    for task in ordered:
        if task["id"] in taken:
            continue
        due_today = (task.get("due") or "")[:10] == today_text
        clocks = []
        due_clock = _clock(task.get("due_time")) or _clock((task.get("due") or "")[11:])
        if due_today and due_clock:
            clocks.append((due_clock, ""))
        start_clock = _clock(task.get("start_time"))
        if task.get("period_start") == today_text and start_clock:
            clocks.append((start_clock, "시작 " + start_clock + " · "))
        recheck_today = task.get("recheck_date") == today_text
        recheck_clock = _clock(task.get("recheck_time"))
        if recheck_today and recheck_clock:
            clocks.append((recheck_clock, "재확인 " + recheck_clock + " · "))
        if clocks:
            clock, prefix = min(clocks)
            timed.append((clock, task["id"], row(task, prefix)))
        elif due_today or recheck_today:
            untimed.append(row(task, "" if due_today else "재확인 오늘 · "))
    for task in ordered:
        if task["id"] not in taken and task["id"] in recommended:
            starts.append(row(task, "오늘 시작 권장 · "))
    today_rows = [item for _, _, item in sorted(timed, key=lambda entry: entry[:2])] + untimed + starts
    # -- 이번 주 --
    days: dict[str, list] = {}
    for task in sorted((t for t in shown if t["id"] not in taken), key=lambda t: (t.get("due") or "9999", t["id"])):
        due, start, end = (task.get("due") or "")[:10], task.get("period_start"), task.get("period_end")
        if due and today_text < due <= week_end:
            days.setdefault(due, []).append(row(task))
        elif not due and start and start <= week_end and (end or start) >= today_text:
            days.setdefault(start if start > today_text else "", []).append(row(task))
    later = [row(task) for task in sorted((t for t in shown if t["id"] not in taken),
                                          key=lambda t: ((t.get("due") or "9999"), t["id"]))]
    academic = [("row", ACADEMIC_ROW + today_text, name, "학사 일정 · 오늘")
                for name in (item for item in academic_today if isinstance(item, str)) if term in name.casefold()]
    events = [item for item in academic_today if not isinstance(item, str)]
    if events:
        from .academic_calendar import briefing_rows

        academic.extend(("row", ident, title, note) for ident, title, note in briefing_rows(events, today, ACADEMIC_ROW))
    # -- 확인함 --
    kinds = list(review_kinds)
    review_parts = [(name, kinds.count(kind)) for kind, name in REVIEW_KINDS]
    other = len(kinds) - sum(count for _, count in review_parts)
    # -- 구분별 업무량 --
    load: dict[str, dict] = {}
    for task in tasks:
        entry = load.setdefault(task.get("category") or "", {"open": 0, "week": 0, "late": 0})
        entry["open"] += 1
        day = (task.get("due") or "")[:10]
        entry["late"] += task["id"] in overdue
        entry["week"] += bool(day and today_text <= day <= week_end and task["id"] not in overdue)
    if not (tasks or academic or kinds or pending or ai_changes):
        return []
    out: list = [("summary", summary_text(counts))]
    if late:
        out += [("heading", "overdue", f"마감 초과 {len(late)}건", None), *late]
    out.append(("heading", "today", f"오늘 할 일 {len(today_rows)}건" if today_rows else "오늘 할 일", None))
    out += today_rows or [("note", "오늘 마감·재확인·시작할 일이 없습니다")]
    out.append(("heading", "review", f"확인함 {len(kinds)}건" if kinds else "확인함", None))
    if kinds:
        text = " · ".join(f"{name} {count}" for name, count in review_parts if count)
        if other > 0:
            text += (" · " if text else "") + f"그 밖의 확인 {other}"
        out.append(("row", "go/확인함", text, "확인함 열기"))
    else:
        out.append(("note", "확인함에서 기다리는 항목이 없습니다"))
    week_count = sum(len(items) for items in days.values()) + len(academic)
    out.append(("heading", "week", f"이번 주 {week_count}건" if week_count else "이번 주", None))
    if academic:
        out += [("sub", f"학사 일정 {len(academic)}건"), *academic]
    for day in sorted(days):
        label = "진행 중인 기간 업무" if not day else schedule_date(day, today)
        out += [("sub", f"{label} · {len(days[day])}건"), *days[day]]
    if not week_count:
        out.append(("note", "이번 주에 잡힌 마감·일정이 없습니다"))
    # -- folded sections --
    out.append(("heading", "category", f"구분별 업무량 {len(load)}개", "category" not in opened))
    if "category" in opened:
        for name, entry in sorted(load.items(), key=lambda item: (-item[1]["open"], item[0])):
            note = f"미완료 {entry['open']} · 이번 주 마감 {entry['week']}" + (f" · 마감 초과 {entry['late']}" if entry["late"] else "")
            out.append(("row", "filter/" + name, name or "미분류", note))
        if not load:
            out.append(("note", "미완료 업무가 없습니다"))
    out.append(("heading", "ai", f"최근 AI 변경 {len(ai_changes)}건 (최근 {AI_CHANGE_DAYS}일)", "ai" not in opened))
    if "ai" in opened:
        out += [("row", ident if ident is not None else "note/gone", title, note) for ident, title, note in ai_changes[:AI_CHANGE_ROWS]]
        if len(ai_changes) > AI_CHANGE_ROWS:
            out.append(("note", f"외 {len(ai_changes) - AI_CHANGE_ROWS}건 더 있습니다"))
        if not ai_changes:
            out.append(("note", "최근 AI가 바꾼 업무가 없습니다"))
    out.append(("heading", "later", f"이후·기한 없음 {len(later)}건", "later" not in opened))
    if "later" in opened:
        out += later or [("note", "해당하는 업무가 없습니다")]
    return out
