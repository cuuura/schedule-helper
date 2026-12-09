"""Dates the application computes itself from the reference day, so a model's date is only ever checked, never trusted.

Covers relative words (오늘·내일·모레), a named weekday of this or next week (이번 주 금요일, 담주 수요일), dates written
without a year (12/20, 12.21~12.23, 12월 20일) and a spoken clock time under the working-day rule.
"""
from datetime import date, timedelta
import re

from .deadline_evidence import _ACTIONS, _CLOCK_QUOTE, _DATE, _flat

_WEEKDAYS = "월화수목금토일"
_RELATIVE = re.compile(
    r"(?P<word>오늘|내일|모레)|(?P<week>이번|금|다음|담|차)\s*주\s*(?P<day>[" + _WEEKDAYS + r"])요일"
)
_YEARLESS = re.compile(r"(?<![\d.])(\d{1,2})\s*(?:[./]\s*|월\s*)(\d{1,2})(?:\s*일)?(?![\d])")
_CUE = re.compile(r"까지|마감|기한|이내|내로")
_RANGE_MARK = re.compile(r"\s*(?:~|～|〜|–|—|-|부터)\s*")
_ONE_DAY = re.compile(r"하루(?:만)?|당일|단일")


def _mask_full_dates(text):
    return _DATE.sub(lambda match: " " * len(match.group()), text)


def _yearless(month, day, year):
    try:
        return date(year, month, day)
    except ValueError:
        return None


def relative_dates(text, reference):
    """Every date a relative word or weekday phrase in ``text`` names, with its span."""
    found = []
    for match in _RELATIVE.finditer(text):
        if match["word"]:
            offset = {"오늘": 0, "내일": 1, "모레": 2}[match["word"]]
            day = reference + timedelta(days=offset)
        else:
            monday = reference - timedelta(days=reference.weekday())
            if match["week"] not in ("이번", "금"):
                monday += timedelta(days=7)
            day = monday + timedelta(days=_WEEKDAYS.index(match["day"]))
        found.append((match.span(), day))
    return found


def yearless_dates(text, reference):
    """Month/day mentions resolved to the reference year; a day that has already passed is not moved to next year."""
    found = []
    for match in _YEARLESS.finditer(_mask_full_dates(text)):
        found.append((match.span(), _yearless(int(match[1]), int(match[2]), reference.year)))
    return found


def mentions(text, reference):
    """All app-computable dates in a clause as a list of (span, date or None)."""
    return sorted(relative_dates(text, reference) + yearless_dates(text, reference))


def resolve_period(evidence, reference):
    """Start and end of a year-less range such as ``12.21~12.23`` or ``12.28 하루만``; None when it cannot be trusted."""
    if reference is None:
        return None
    quote = _flat(evidence or "")
    if _DATE.search(quote):
        return None
    tokens = list(_YEARLESS.finditer(quote))
    if not 1 <= len(tokens) <= 2:
        return None
    first = _yearless(int(tokens[0][1]), int(tokens[0][2]), reference.year)
    if first is None or first < reference:
        return None
    if len(tokens) == 1:
        return (None if re.search(r"부터|까지|이후|이전", quote[tokens[0].end():]) else (first, first))
    if not _RANGE_MARK.fullmatch(quote[tokens[0].end():tokens[1].start()]):
        return None
    last = _yearless(int(tokens[1][1]), int(tokens[1][2]), first.year)
    if last is not None and last < first:
        last = _yearless(int(tokens[1][1]), int(tokens[1][2]), first.year + 1)
    return (first, last) if last is not None and last >= first else None


def resolve_relative_period(evidence, reference):
    """The single day named by a relative phrase (내일, 담주 수요일 3시), or None."""
    if reference is None:
        return None
    quote = _flat(evidence or "")
    if _DATE.search(quote) or re.search(r"부터|까지|~|～|이후|이전", quote):
        return None
    days = [day for _, day in relative_dates(quote, reference)]
    if len(days) != 1 or days[0] < reference or _yearless_present(quote):
        return None
    return days[0], days[0]


def _yearless_present(text):
    return _YEARLESS.search(_mask_full_dates(text)) is not None


def application_period(evidence, reference):
    return resolve_period(evidence, reference) or resolve_relative_period(evidence, reference)


def could_be_application_period(evidence):
    """Shape check that needs no reference day: the evidence names a computable year-less or relative date."""
    quote = _flat(evidence or "")
    if _DATE.search(quote):
        return False
    relative, yearless = len(_RELATIVE.findall(quote)), len(_YEARLESS.findall(_mask_full_dates(quote)))
    return (relative == 1 and yearless == 0) or (relative == 0 and 1 <= yearless <= 2)


def _terms(title):
    words = re.findall(r"[^\W_]+", _flat(title or "").casefold())
    return [word for word in words if word not in _ACTIONS]


def _has_terms(title, text, *, majority=False):
    """Every title word (or its stem without a trailing particle) occurs in ``text``.

    A model rewrites verbs and spacing (올려야 → 올리기, 성적입력 → 성적 입력), so a clause that already holds the only
    date of one sentence may link to its title by most words instead of all of them.
    """
    terms = _terms(title)
    squeezed = "".join(_flat(text).casefold().split())
    hits = sum(term in squeezed or (len(term) > 2 and term[:-1] in squeezed) for term in terms)
    return bool(terms) and (hits * 2 >= len(terms) if majority else hits == len(terms))


def clock_from_quote(quote):
    """The one clock time a quotation names under the working-day rule, or None.

    An explicit 오전/오후 or a two-digit 24-hour hour is taken literally. A bare hour of 1-6 means the afternoon,
    7-11 the morning and 12 noon, because meetings are held in working hours.
    """
    quote = _flat(quote or "")
    found = list(_CLOCK_QUOTE.finditer(quote))
    if len(found) != 1:
        return None
    marker, hour_text, colon_minute, korean_minute = found[0].groups()
    hour, minute = int(hour_text), int(colon_minute or korean_minute or 0)
    if minute >= 60 or hour > 24 or (marker and not 1 <= hour <= 12):
        return None
    if marker:
        hour = hour % 12 + (12 if marker == "오후" else 0)
    elif colon_minute is not None and len(hour_text) == 2:
        if hour == 24:
            return None
    elif 1 <= hour <= 6:
        hour += 12
    if hour >= 24:
        return None
    return f"{hour:02}:{minute:02}"


def clause_date(title, quote, originals, reference):
    """The due date of a proposal that quotes its deadline clause but sends no date (condition="12/20 성적입력 마감").

    The quotation must be an exact clause of the source with a deadline cue, name this task, hold no full date and
    exactly one date the app can compute, and that date must not lie before the reference day.
    """
    from .deadline_evidence import _REVOKED, _UNSPECIFIED

    quote = _flat(quote or "")
    if (reference is None or not quote or not _CUE.search(quote) or _DATE.search(quote)
            or _REVOKED.search(quote) or _UNSPECIFIED.search(quote) or not _has_terms(title, quote, majority=True)):
        return None
    if not any(quote in _flat(line) for original in originals for line in original.splitlines()):
        return None
    found = mentions(quote, reference)
    if len(found) != 1 or found[0][1] is None or found[0][1] < reference:
        return None
    return found[0][1].isoformat(), quote


_TYPED_FULL = re.compile(r"(\d{4})\s*(?:[-./]|년)\s*(\d{1,2})\s*(?:[-./]|월)\s*(\d{1,2})\s*일?")
_TYPED_YEARLESS = re.compile(r"(\d{1,2})\s*(?:[./]|월)\s*(\d{1,2})\s*일?")


def parse_typed_date(text, reference):
    """A date typed by hand as (date, year_assumed), or None when it is not a recognised form.

    Accepts 2027-01-05, 2027/1/5, 2027.1.5, "2027년 1월 5일" and, without a year, 1/5, 1.5, "1월 5일" (the year of
    ``reference``, or the next year when that day has already passed). A date that does not exist (2027-02-30) is None.
    """
    import unicodedata

    value = unicodedata.normalize("NFKC", text or "").strip()
    match = _TYPED_FULL.fullmatch(value)
    try:
        if match:
            return date(*map(int, match.groups())), False
        match = _TYPED_YEARLESS.fullmatch(value)
        if match:
            day = date(reference.year, int(match[1]), int(match[2]))
            if day < reference:  # 1월 5일 said in December means next January (same rule as the chat, CH-01)
                try:
                    day = day.replace(year=day.year + 1)
                except ValueError:
                    pass
            return day, True
    except ValueError:
        return None
    return None


_TYPED_RELATIVE = re.compile(
    r"(?:(?P<word>오늘|내일|모레)|(?P<week>이번|금|다음|담|차)\s*주\s*(?P<day>[" + _WEEKDAYS + r"])(?:요일)?)"
)
_TYPED_WEEKDAY = re.compile(r"(?:이번\s*)?(?:주\s*)?(?P<day>[" + _WEEKDAYS + r"])요일")
_TYPED_AFTER = re.compile(r"(?:(?P<days>\d{1,3})\s*일|(?P<weeks>\d{1,2})\s*주(?:일)?|(?P<one>일주일)|(?P<two>이주일))\s*(?:뒤|후)")
_TYPED_MONTH_DAY = re.compile(r"(?P<which>이번|다음|담)\s*달\s*(?P<day>\d{1,2})\s*일")
TYPED_DATE_FORMS = ("YYYY-MM-DD(2027-01-05) · 1/5 · 12월 25일 · 오늘 · 내일 · 모레 · 이번 주 금 · 다음 주 월요일 · 금요일 · "
                    "3일 뒤 · 일주일 뒤 · 다음 달 1일")
# A year-less day that passed less than this many days ago is a question ("올해 12/1은 지났습니다…"); an older one (1/5 said
# in December) can only mean next year.
YEARLESS_ASK_DAYS = 45


def parse_due_input(text, reference):
    """The deadline field's text as (date, kind) with kind ``full`` | ``yearless`` | ``relative``, or None.

    Everything ``parse_typed_date`` reads plus the relative words (오늘·내일·모레) and 이번 주 금 / 다음 주 월요일. A year-less
    day is returned in the reference year even when it has passed (the caller decides: ask or take next year).
    """
    import unicodedata

    value = unicodedata.normalize("NFKC", text or "").strip()
    match = _TYPED_RELATIVE.fullmatch(value)
    if match:
        if match["word"]:
            return reference + timedelta(days=("오늘", "내일", "모레").index(match["word"])), "relative"
        monday = reference - timedelta(days=reference.weekday())
        if match["week"] not in ("이번", "금"):
            monday += timedelta(days=7)
        return monday + timedelta(days=_WEEKDAYS.index(match["day"])), "relative"
    match = _TYPED_WEEKDAY.fullmatch(value)
    if match:  # 금요일 / 이번 금요일: the next such day, today included
        ahead = (_WEEKDAYS.index(match["day"]) - reference.weekday()) % 7
        return reference + timedelta(days=ahead), "relative"
    match = _TYPED_AFTER.fullmatch(value)
    if match:  # 3일 뒤 · 2주 뒤 · 일주일 뒤
        days = (int(match["days"]) if match["days"] else int(match["weeks"]) * 7 if match["weeks"]
                else 7 if match["one"] else 14)
        try:
            return reference + timedelta(days=days), "relative"
        except OverflowError:
            return None
    match = _TYPED_MONTH_DAY.fullmatch(value)
    if match:  # 다음 달 1일 · 이번 달 25일
        month = reference.month + (0 if match["which"] == "이번" else 1)
        try:
            return date(reference.year + (month - 1) // 12, (month - 1) % 12 + 1, int(match["day"])), "relative"
        except ValueError:
            return None
    match = _TYPED_FULL.fullmatch(value)
    try:
        if match:
            return date(*map(int, match.groups())), "full"
        match = _TYPED_YEARLESS.fullmatch(value)
        if match:
            return date(reference.year, int(match[1]), int(match[2])), "yearless"
    except ValueError:
        return None
    return None


def next_year_of(day):
    """The same month/day one year later, or None (2/29 has no such day)."""
    try:
        return day.replace(year=day.year + 1)
    except ValueError:
        return None
