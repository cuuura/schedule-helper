"""Shared, Qt-free wording for dates and the overdue state (design 7.2, 6.1, review Q53).

Every function takes the reference day explicitly so screens and tests agree on one clock.
Stored values and input fields keep ISO formats; only read-only text goes through here.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from . import theme

KST = timezone(timedelta(hours=9))
WEEKDAYS = "월화수목금토일"
OVERDUE = "마감 초과"
REASON_WORK_END = "근무 종료 지남"
REASON_HOLIDAY = "휴무일 마감"
REASON_NO_WORK_END = ""  # no work end set: nothing to explain, so nothing is shown
FAR_DAYS = 60  # beyond this many days a date is shown instead of "N일 남음/지남"
RECORD_TIME_HEADER = "한국 시각"


def korean_error(failure: BaseException) -> str:
    """Words for a file or database failure: keep our own Korean messages, replace system/English ones."""
    text = str(failure)
    winerror = getattr(failure, "winerror", None)
    if isinstance(failure, OSError) and (winerror is not None or failure.errno is not None):
        # System errors carry raw "[WinError 3] ... 'C:\\...'" text with temp file names: say it in plain words instead (ES-10).
        names = [str(name) for name in (failure.filename, getattr(failure, "filename2", None)) if name]
        if winerror in (206, 123, 161) or failure.errno in (36, 22) or any(len(name) > 240 for name in names):
            return "파일 이름이나 폴더 경로가 너무 길거나 쓸 수 없는 글자가 있습니다. 더 짧은 이름이나 위치를 선택하세요."
    elif any("가" <= char <= "힣" for char in text):
        return text
    if isinstance(failure, PermissionError):
        return "파일에 쓸 권한이 없거나 다른 프로그램이 파일을 사용 중입니다. 다른 위치나 이름을 선택하세요."
    if isinstance(failure, FileNotFoundError):
        return "파일이나 폴더를 찾을 수 없습니다. 위치를 다시 선택하세요."
    if isinstance(failure, FileExistsError):
        return "같은 이름의 파일이 이미 있습니다. 다른 이름을 선택하세요."
    if isinstance(failure, OSError):
        return "파일을 읽거나 쓰지 못했습니다. 저장 공간과 위치를 확인한 뒤 다시 시도하세요."
    if "not a database" in text or "malformed" in text or "encrypted" in text:
        return "선택한 파일은 업무 비서 백업(SQLite) 파일이 아니거나 손상되었습니다. 다른 파일을 선택하세요."
    return "백업 파일을 처리하지 못했습니다. 파일을 확인한 뒤 다시 시도하세요."


_override = None  # tests may set a callable returning the fixed day


def current_day() -> date:
    """Today in Korean time (tests can replace `_override` with a fixed clock)."""
    return _override() if _override is not None else datetime.now(KST).date()


def _day(value: date | datetime | str | None) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _clock(value: time | str | None) -> str:
    if not value:
        return ""
    if isinstance(value, time):
        return value.strftime("%H:%M")
    return str(value)[:5]


def to_kst(value: datetime | str | None, *, naive: timezone = timezone.utc) -> datetime | None:
    """A datetime or ISO text as Korean time. Naive values are read in `naive` (UTC unless told)."""
    if value is None or value == "":
        return None
    if not isinstance(value, datetime):
        try:
            value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=naive)
    return value.astimezone(KST)


def schedule_date(day: date | datetime | str, today: date, clock: time | str | None = None) -> str:
    """`M/D(요일)`, `YYYY/M/D(요일)` outside the current year, plus ` HH:MM` when a clock is given."""
    parsed = _day(day)
    if parsed is None:
        return str(day)
    base = f"{parsed.month}/{parsed.day}({WEEKDAYS[parsed.weekday()]})"
    if parsed.year != today.year:
        base = f"{parsed.year}/{base}"
    time_text = _clock(clock)
    return f"{base} {time_text}" if time_text else base


def day_label(day: date | datetime | str, today: date) -> str:
    """The one read-only day format: `12/8(화)`, or `2027-01-05(화)` in another year."""
    parsed = _day(day)
    if parsed is None:
        return str(day)
    weekday = WEEKDAYS[parsed.weekday()]
    if parsed.year != today.year:
        return f"{parsed:%Y-%m-%d}({weekday})"
    return f"{parsed.month}/{parsed.day}({weekday})"


def week_of_month_label(monday: date) -> str:
    """`12월 3주차` for the Monday-start week beginning at ``monday``.

    The week belongs to the month that holds its Thursday (the ISO 8601 rule: a week counts for the month holding most
    of its days), and its number is the Thursday's position in that month: days 1-7 -> 1주차, 8-14 -> 2주차, ...
    So 2026-12-14..20 (Thursday 17th) is "12월 3주차", and 2026-12-28..2027-01-03 (Thursday 31st) is "12월 5주차".
    """
    thursday = monday + timedelta(days=3)
    return f"{thursday.month}월 {(thursday.day - 1) // 7 + 1}주차"


def is_far(day: date | datetime | str, today: date) -> bool:
    parsed = _day(day)
    return parsed is not None and abs((parsed - today).days) > FAR_DAYS


def relative_day(day: date | datetime | str, today: date) -> str:
    """Calendar-day distance in Korean time: 오늘, 내일, N일 남음, N일 지남; the date itself beyond 60 days."""
    parsed = _day(day)
    if parsed is None:
        return ""
    difference = (parsed - today).days
    if abs(difference) > FAR_DAYS:
        return day_label(parsed, today)
    if difference == 0:
        return "오늘"
    if difference == 1:
        return "내일"
    # A no-break space keeps "6일 남음" on one line when a card wraps.
    return f"{difference}일 남음" if difference > 0 else f"{-difference}일 지남"


def schedule_with_relative(day: date | datetime | str, today: date, clock: time | str | None = None) -> str:
    """`12/8(화) 18:00 · 내일`; a far date stands alone because the date already says when."""
    parsed = _day(day)
    if parsed is None:
        return str(day)
    if is_far(parsed, today):
        return schedule_date(parsed, today, clock)
    return f"{schedule_date(parsed, today, clock)} · {relative_day(parsed, today)}"


def schedule_from_iso(value: str | None, today: date, *, relative: bool = True) -> str:
    """A stored `YYYY-MM-DD` or local `YYYY-MM-DDTHH:MM[:SS]` deadline in the schedule format."""
    if not value:
        return ""
    text = str(value)
    clock = text[11:16] if len(text) >= 16 and text[10] in "T " else None
    if _day(text) is None:
        return text
    return (schedule_with_relative if relative else schedule_date)(text[:10], today, clock)


def record_time(value: datetime | str | None, *, naive: timezone = timezone.utc) -> str:
    """Korean `YYYY-MM-DD HH:MM` for a record timestamp; unparsable text is returned as stored."""
    if value is None or value == "":
        return ""
    moment = to_kst(value, naive=naive)
    return str(value) if moment is None else moment.strftime("%Y-%m-%d %H:%M")


def overdue_reason(*, exact_time: bool, work_end_known: bool, working_day: bool) -> str:
    """Why a deadline counts as past: empty when an exact time passed."""
    if exact_time:
        return ""
    if not working_day:
        return REASON_HOLIDAY
    return REASON_WORK_END if work_end_known else REASON_NO_WORK_END


def unit_wrap(text: str) -> str:
    """Make a ` · ` separated line wrap only after a separator: spaces inside a unit and before `·` do not break."""
    nbsp = " "
    return (nbsp + "· ").join(unit.replace(" ", nbsp) for unit in (text or "").split(" · "))


def check_time_text(moment: datetime | None = None) -> str:
    """A check time in Korean time, named as such (the PC clock may use another zone)."""
    moment = moment or datetime.now(KST)
    return f"{moment.astimezone(KST):%H:%M} ({RECORD_TIME_HEADER})"


def overdue_label(reason: str = "") -> str:
    return f"{OVERDUE} · {reason}" if reason else OVERDUE


def split_overdue(label: str) -> tuple[str, str]:
    """`마감 초과 · 휴무일` -> (`마감 초과`, `휴무일`)."""
    head, _, reason = (label or "").partition(" · ")
    return head, reason


def is_overdue_label(label: str) -> bool:
    return (label or "").startswith(OVERDUE)


# Colour families (6.1): a real overdue is red, an imminent deadline (today, tomorrow, within 24h) is orange.
# Each pair is (text, background) and keeps at least 4.5:1 contrast.
_LOOK = theme.TABLES["standard"]["light"]
OVERDUE_INK, OVERDUE_FILL = _LOOK["danger_ink"].upper(), _LOOK["danger_bg"].upper()
SOON_INK, SOON_FILL = _LOOK["warning_ink"].upper(), theme._mix(_LOOK["warning_bg"], _LOOK["warning_border"], 0.2).upper()
# The two pairs above are the Standard-light values (kept for tests and exports). Screens use these, which follow the theme.


def overdue_colors() -> tuple[str, str]:
    """(ink, fill) of a real overdue in the current theme and mode."""
    return theme.hex_("danger_ink"), theme.hex_("danger_bg")


def readable_ink(background: str) -> str:
    """Text color for a user-chosen or palette background (a category, an academic kind): white or near-black,
    whichever reads better, so such colors stay legible in light and dark themes."""
    value = background.lstrip("#")
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return _LOOK["primary_ink"] if 1.05 / (luminance + 0.05) >= (luminance + 0.05) / 0.072 else _LOOK["ink_strong"]


def _luminance(value: str) -> float:
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
               for c in (int(value.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def legible_on(color: str, surface: str, minimum: float = 4.5) -> str:
    """A user-chosen color (category, academic kind) used as TEXT on ``surface``: the color itself, moved toward black on
    a light surface or toward white on a dark one until it reaches ``minimum`` contrast (hue is kept)."""
    target = 0.0 if _luminance(surface) > 0.4 else 255.0
    channels = [float(int(color.lstrip("#")[i:i + 2], 16)) for i in (0, 2, 4)]
    for step in range(21):
        value = "#" + "".join(f"{round(c):02x}" for c in channels)
        high, low = sorted((_luminance(value), _luminance(surface)), reverse=True)
        if (high + 0.05) / (low + 0.05) >= minimum or step == 20:
            return value
        channels = [c + (target - c) * 0.12 for c in channels]
    return value


def soon_colors() -> tuple[str, str]:
    """(ink, fill) of an imminent deadline in the current theme and mode."""
    return theme.hex_("warning_ink"), theme.mix("warning_bg", "warning_border", 0.2)


def deadline_tone(day: date | datetime | str | None, today: date, *, overdue: bool = False) -> str:
    """`late` (red), `soon` (orange) or `normal` for a deadline day relative to today."""
    if overdue:
        return "late"
    parsed = _day(day)
    if parsed is not None and 0 <= (parsed - today).days <= 1:
        return "soon"
    return "normal"


_CHANGE_LINE = None


def format_change_summary(text: str, today: date) -> str:
    """Show the dates of a stored `before -> after` summary in the schedule format (read-only display).

    Only lines made of an optional `마감`/`마감일 변경:`/`재확인`/`알림` label and two dates around ` → `
    are rewritten, so titles and free text keep their own digits.
    """
    import re

    global _CHANGE_LINE
    if _CHANGE_LINE is None:
        piece = r"(?:\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?|없음)"
        _CHANGE_LINE = re.compile(rf"^(?P<label>(?:마감일 변경: |마감 |재확인 |알림 )?)(?P<a>{piece})(?P<ta>[^→\n]*?) → "
                                  rf"(?P<b>{piece})(?P<tb>.*)$")
    iso = re.compile(r"(\d{4}-\d{2}-\d{2})(?: (\d{2}:\d{2}))?")

    def one(match: re.Match) -> str:
        return schedule_date(match.group(1), today, match.group(2))

    lines = []
    for line in (text or "").split("\n"):
        if _CHANGE_LINE.match(line):
            line = iso.sub(one, line)
        lines.append(line)
    return "\n".join(lines)


def localize_dates(text: str, today: date) -> str:
    """Rewrite every `YYYY-MM-DD[ HH:MM]` in a system-written history event (read-only display)."""
    import re

    return re.sub(r"(?<![\d-])(\d{4}-\d{2}-\d{2})(?: (\d{2}:\d{2}))?(?![\d-])",
                  lambda match: schedule_date(match.group(1), today, match.group(2)), text or "")
