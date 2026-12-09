"""How academic events (학사 일정) are shown: calendar period bands, the 통합 현황 line, the day list and the briefing.

Qt-free, so the dashboard, the day popup, the briefing and the tests share one set of rules (docs/design/ACADEMIC-EVENTS.md 3).
Events are the dicts of :meth:`AcademicEvents.events` (id, title, start, end, kind, days, ...).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta

from .academic_events import KIND_COLORS, KIND_SHORT, KINDS, period_text

BAND_LANES = 2  # period bands drawn per week row; the rest count toward the cell's +N
BACKGROUND_DAYS = 14  # a 학기·방학 period this long is a background: shorter, more specific periods sit above it
LINE_NAMES = 2  # names shown in the 통합 현황 line before "외 N건"
BRIEFING_ROWS = 6
SOON_DAYS = 7
SURFACES = ("calendar", "dashboard", "briefing", "panel")
DISPLAY_KEY = "academic_display_v1"
_PANEL_KINDS = ("학기·방학", "수강·등록", "성적·시험", "행사")  # 공휴일·휴업 is on the calendar already; 기타 is noise
_WEEKDAYS = "월화수목금토일"


@dataclass(frozen=True)
class Band:
    """One event's piece in one calendar cell."""
    id: int
    title: str
    kind: str
    color: str
    lane: int
    period: str
    first: bool  # this cell is the event's first day (rounded left end)
    last: bool  # this cell is the event's last day (rounded right end)
    left_open: bool  # the event started before this week: it comes in from the left
    right_open: bool  # the event goes on after this week
    label: bool  # the name is written in this cell: the first day and the week's Monday
    visible: bool  # lane < BAND_LANES

    @property
    def description(self) -> str:
        return f"학사 기간 · {self.title} {self.period} · {self.kind}"


def display_settings(store=None) -> dict:
    """The saved display choices (``academic_display_v1``) over the defaults: colour per kind and the kinds shown per place.

    The settings screen for it comes later; reading it now keeps the views from caring where the values come from."""
    result = {"colors": dict(KIND_COLORS), "surfaces": {surface: list(KINDS) for surface in SURFACES}, "panel_mode": "today"}
    result["surfaces"]["panel"] = list(_PANEL_KINDS)
    raw = store.get_setting(DISPLAY_KEY) if store is not None else None
    try:
        saved = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        return result
    for kind, color in (saved.get("colors") or {}).items():
        if kind in KINDS and isinstance(color, str) and len(color) == 7 and color.startswith("#"):
            result["colors"][kind] = color
    for surface, kinds in (saved.get("surfaces") or {}).items():
        if surface in SURFACES and isinstance(kinds, list):
            result["surfaces"][surface] = [kind for kind in kinds if kind in KINDS]
    if saved.get("panel_mode") in ("off", "today", "soon"):
        result["panel_mode"] = saved["panel_mode"]
    return result


def shown(events, display: dict, surface: str):
    kinds = set(display["surfaces"][surface])
    return [event for event in events if event["kind"] in kinds]


def is_period(event) -> bool:
    return bool(event.get("end"))


def _background(event) -> bool:
    return event["kind"] == "학기·방학" and event["days"] >= BACKGROUND_DAYS


def week_bands(events, week, colors=None):
    """Period bands for one calendar row (``week``: its seven days, Monday first).

    Returns ``({iso day: [Band, ...] by lane}, lanes)``; ``lanes`` is how many band rows the week reserves (at most
    :data:`BAND_LANES`, none when no period touches the week). Lanes are filled from the top, the same event keeps its lane
    through the week, specific periods come before background ones, then by start day, longer first."""
    colors = colors or KIND_COLORS
    first_day, last_day = week[0], week[-1]
    touching = []
    for event in events:
        if not is_period(event):
            continue
        start, end = date.fromisoformat(event["start"]), date.fromisoformat(event["end"])
        if start <= last_day and end >= first_day:
            touching.append((event, start, end))
    touching.sort(key=lambda item: (_background(item[0]), item[1], -item[0]["days"], item[0]["id"]))
    occupied: list[list[tuple[date, date]]] = []
    placed = []
    for event, start, end in touching:
        lane = next((index for index, spans in enumerate(occupied) if all(end < a or start > b for a, b in spans)), len(occupied))
        if lane == len(occupied):
            occupied.append([])
        occupied[lane].append((start, end))
        placed.append((event, start, end, lane))
    result = {day.isoformat(): [] for day in week}
    for event, start, end, lane in placed:
        text = period_text(event["start"], event["end"])
        for day in week:
            if not start <= day <= end:
                continue
            result[day.isoformat()].append(Band(
                event["id"], event["title"], event["kind"], colors.get(event["kind"], KIND_COLORS["기타"]), lane, text,
                day == start, day == end, day == week[0] and start < day, day == week[-1] and end > day,
                day == start or day == week[0], lane < BAND_LANES))
    for bands in result.values():
        bands.sort(key=lambda band: band.lane)
    return result, min(len(occupied), BAND_LANES)


def day_status(event, today: date) -> str:
    """'오늘 시작', '진행 중 · 12일 남음', '오늘 종료', '이번 주 시작 · 12/14(월)' ... for a briefing row or a line."""
    start = date.fromisoformat(event["start"])
    end = date.fromisoformat(event["end"]) if event.get("end") else start
    if start == end and start <= today:
        return "오늘" if start == today else "지남"
    if start == today:
        return "오늘 시작"
    if end == today:
        return "오늘 종료"
    if start < today < end:
        return f"진행 중 · {(end - today).days}일 남음"
    if today < start:
        return f"이번 주 시작 · {start.month}/{start.day}({_WEEKDAYS[start.weekday()]})"
    return "끝남"


def running(events, today: date):
    """Events in progress today (a one-day event today included), longest first for a stable order."""
    return [event for event in events
            if date.fromisoformat(event["start"]) <= today <= date.fromisoformat(event.get("end") or event["start"])]


def starting_soon(events, today: date, days: int = SOON_DAYS):
    return [event for event in events if today < date.fromisoformat(event["start"]) <= today + timedelta(days=days)]


def _running_text(event, today: date) -> str:
    end = date.fromisoformat(event["end"]) if event.get("end") else None
    if end is None:
        return f"{event['title']}(오늘)"
    left = (end - today).days
    return f"{event['title']}({period_text(event['start'], event['end'])}, {'오늘 종료' if not left else f'{left}일 남음'})"


def status_line(events, today: date, *, soon=True):
    """The 통합 현황 line and its tooltip lines: ('학사 일정 · 오늘 동기방학(12/21~2/28, 80일 남음) · 이번 주 시작 1건', [...]).
    Empty text when nothing is in progress or starting within a week."""
    now = running(events, today)
    coming = starting_soon(events, today) if soon else []
    if not now and not coming:
        return "", []
    pieces = []
    if now:
        names = ", ".join(_running_text(event, today) for event in now[:LINE_NAMES])
        pieces.append("오늘 " + names + (f" 외 {len(now) - LINE_NAMES}건" if len(now) > LINE_NAMES else ""))
    if coming:
        pieces.append(f"이번 주 시작 {len(coming)}건")
    lines = [f"{event['kind']} · {event['title']} · {day_status(event, today)}" for event in [*now, *coming]]
    return "학사 일정 · " + " · ".join(pieces), lines


def day_events(events, day: date, today: date | None = None):
    """Rows for the day popup: every event covering ``day`` (periods and one-day events)."""
    rows = []
    for event in events:
        start = date.fromisoformat(event["start"])
        end = date.fromisoformat(event["end"]) if event.get("end") else start
        if not start <= day <= end:
            continue
        parts = [event["kind"], period_text(event["start"], event.get("end"))]
        if end > start:
            parts.append(f"{(day - start).days + 1}일째({event['days']}일 중)")
        rows.append((event, " · ".join(parts)))
    return rows


def daily_rows(events, day: date, today: date):
    """Period events the 일자별 업무 list shows for ``day``: on their first day, last day and today (never every day)."""
    result = []
    for event in events:
        if not is_period(event):
            continue
        start, end = date.fromisoformat(event["start"]), date.fromisoformat(event["end"])
        if start <= day <= end and (day in (start, end) or day == today):
            state = "시작일" if day == start else "종료일" if day == end else "진행 중"
            result.append((event, f"학사 일정 · {event['kind']} · {period_text(event['start'], event['end'])} · {state}"))
    return result


def briefing_rows(events, today: date, prefix: str):
    """The briefing's 학사 일정 rows ``(prefix + first day, title, note)``: starting today, in progress, ending today, starting
    within a week. At most :data:`BRIEFING_ROWS`, the rest as one '외 N건' row."""
    order = {"오늘": 0, "오늘 시작": 0, "오늘 종료": 2}
    candidates = [*running(events, today), *starting_soon(events, today)]

    def key(event):
        status = day_status(event, today)
        return (order.get(status, 1 if status.startswith("진행") else 3), event["start"], event["id"])

    candidates.sort(key=key)
    def note(event):
        status = day_status(event, today)
        when = "" if not event.get("end") and "(" in status else period_text(event["start"], event.get("end"))  # a one-day status has the date
        return " · ".join(part for part in (event["kind"], when, status) if part)

    rows = [(prefix + event["start"], event["title"], note(event)) for event in candidates]
    if len(rows) > BRIEFING_ROWS:
        extra = len(rows) - BRIEFING_ROWS
        rows = rows[:BRIEFING_ROWS] + [(prefix + today.isoformat(), f"외 {extra}건", "달력에서 전체 보기")]
    return rows


def color_of(kind: str, display: dict | None = None) -> str:
    return (display or {}).get("colors", KIND_COLORS).get(kind, KIND_COLORS["기타"])


def short_kind(kind: str) -> str:
    return KIND_SHORT.get(kind, "")
