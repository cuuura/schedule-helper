"""Bind proposed deadlines to the date and context in retained source text."""

from datetime import date
import re
import unicodedata

from .task_chat import _mentioned_dates

DETAIL_KEYS = {"due_time", "due_time_evidence", "condition"}
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_CLOCK_QUOTE = re.compile(
    r"(?<![0-9:+-])(?:(오전|오후)\s*)?([0-9]{1,2})\s*(?::\s*([0-9]{2})(?![0-9:])|시(?:\s*([0-9]{1,2})\s*분)?)"
)
_ZONE = re.compile(
    r"\b(?:UTC|GMT)\s*(?:[+-][0-9]{1,2}(?::?[0-9]{2})?)?|"
    r"(?<![\w-])[+-][0-9]{2}:?[0-9]{2}|(?<=[0-9]:[0-9]{2})[+-][0-9]{2}:?[0-9]{2}|"
    r"\b(?:PST|PDT|EST|EDT|CET|CEST|JST|CST)\b", re.I,
)
_DATE = re.compile(r"(?<!\d)([0-9]{4})\s*[-./년]\s*([0-9]{1,2})\s*[-./월]\s*([0-9]{1,2})\s*일?(?!\d)")
_DUE_LABEL = (
    r"(?:(?:제출|접수|회신|신청|납부|등록)\s*)?(?:마감(?:\s*(?:일시|일자|일|기한))?|기한)"
    r"|(?:제출|접수|회신|신청|납부|등록)\s*(?:일시|일자|일)|deadline|\bdue(?:\s+(?:date|by))?|\bby"
)
_DUE_PREFIX = re.compile(r"(?:" + _DUE_LABEL + r")\s*(?:은|는|인)?\s*[:=]?\s*$", re.I)
_NON_DUE_PREFIX = re.compile(
    r"(?:시행|발행|작성|공고|시작|교육|행사|회의|기준)\s*일(?:자|시)?\s*(?:은|는|인)?\s*[:=]?\s*$"
)
_DUE_SUFFIX = re.compile(
    r"^\s*\.?\s*(?:\([월화수목금토일](?:요일)?\)\s*)?"
    r"(?:(?:오전|오후)\s*)?(?:[0-9]{1,2}(?::[0-9]{2}(?::[0-9]{2})?|시(?:\s*[0-9]{1,2}분)?)\s*)?"
    r"(?:도착분\s*)?(?:까지|마감)"
)
_REVOKED = re.compile(
    r"취소|철회|폐기(?:된|합니다|하였|함|해|할)|미적용|(?:기존|당초)\s*(?:기한|마감)|"
    r"\b(?:cancelled|canceled|revoked)\b", re.I,
)
_CLAUSE = re.compile(r"[;；]|(?<=[가-힣A-Za-z])[.!?]\s+")
_UNSPECIFIED = re.compile(r"추후|별도\s*안내|미정|아직|tentative|to be announced", re.I)
_ITEM_LABEL = re.compile(r"^(?:제출|신청|접수|회신)\s*(?:항목|자료|서류|대상)")
_ACTIONS = {"제출", "접수", "신청", "회신", "확인", "등록", "납부", "마감", "도착", "업무", "submit", "submission"}
_TABLE_FORM_TERMS = {"신청서"}
_AFTER_DATE = re.compile(r"^\s*\.?\s*(?:\([월화수목금토일](?:요일)?\)\s*)?")


def _flat(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _subject_period(title, previous, owner):
    # A subject may supply a period for a named form in the immediately following deadline.
    match = re.fullmatch(r"(연말|연초|상반기|하반기)\s+(.+)\s+(?:제출|회신|송부)", _flat(title or ""))
    if not match:
        return None
    period, form = match.groups()
    form = "".join(form.split())
    subject_name = form.removesuffix("표")
    if (len(subject_name) < 2 or not owner.startswith(form)
            or set(re.findall(r"연말|연초|상반기|하반기", owner)) - {period}):
        return None
    heading = re.fullmatch(r"제목\s*[:：]\s*(.+)", previous)
    if heading and "".join(heading[1].split()).startswith(period + subject_name):
        return period
    return None


def date_grounded(due, evidence, originals, *, title=None):
    """Require a literal date quote in a deadline field belonging to the proposal."""
    quote = _flat(evidence or "")
    matches = list(_DATE.finditer(quote))
    if len(matches) != 1:
        return False
    token = matches[0]
    try:
        if date(*map(int, token.groups())).isoformat() != due:
            return False
    except ValueError:
        return False
    phrase = re.compile(re.escape(quote))
    title_terms = set(re.findall(r"[^\W_]+", _flat(title).casefold())) - _ACTIONS if title else set()
    if title is not None and not title_terms:
        return False
    for original in originals:
        lines = original.splitlines()
        for index, raw in enumerate(lines):
            row = _flat(raw)
            previous = _flat(lines[index - 1]) if index else ""
            for context in (row, previous + " " + row) if _DUE_PREFIX.fullmatch(previous) else (row,):
                for exact in phrase.finditer(context):
                    before = context[:exact.start() + token.start()]
                    after = context[exact.start() + token.end():]
                    if (before and before[-1].isdigit()) or (after and after[0].isdigit()):
                        continue
                    before = _CLAUSE.split(before)[-1]
                    after = _CLAUSE.split(after)[0]
                    owner = before + " " + after
                    if _REVOKED.search(owner) or _UNSPECIFIED.search(owner) or _NON_DUE_PREFIX.search(before):
                        continue
                    deadline_label = _DUE_PREFIX.search(before)
                    in_table = _table_deadline(lines, index, due)
                    if in_table is False or (in_table is None and set(_mentioned_dates(owner)) - {due}):
                        continue
                    if not (deadline_label or _DUE_SUFFIX.match(after) or in_table):
                        continue
                    # Only a bare deadline field may belong to a preceding paragraph or heading.
                    if not in_table and (not before.strip() or _DUE_PREFIX.fullmatch(before)) and index:
                        previous_rows = [_flat(line) for line in lines[max(0, index - 2):index]]
                        if not _ITEM_LABEL.search(previous_rows[-1]):
                            previous_rows = previous_rows[-1:]
                        if all(line and not _UNSPECIFIED.search(line) and not _DATE.search(line) for line in previous_rows):
                            owner = " ".join([*previous_rows, owner])
                    owner = "".join(owner.casefold().split())
                    terms = title_terms - _TABLE_FORM_TERMS if in_table else title_terms
                    if not in_table and (period := _subject_period(title, previous, owner)):
                        terms = terms - {period}
                    if (title is None or terms) and all(term in owner for term in terms):
                        return True
    return False


def _table_deadline(lines, index, due):
    raw = lines[index]
    delimiter = "\t" if "\t" in raw else "|"
    cells = raw.split(delimiter)
    due_columns = [col for col, value in enumerate(cells) if due in _mentioned_dates(_flat(value))]
    if len(cells) < 2:
        return None
    if len(due_columns) != 1:
        return False
    column = due_columns[0]
    for previous in reversed(lines[max(0, index - 10):index]):
        headings = previous.split(delimiter)
        if len(headings) != len(cells):
            break
        heading = _flat(headings[column])
        if heading and not _DATE.search(heading):
            return _DUE_PREFIX.fullmatch(heading) is not None
    return None


# An omitted deadline can only be cleared by the reviewer. These cues also cover
# yearless and relative deadlines for which the application cannot infer a day.
_NO_DEADLINE = re.compile(r"(?:마감(?:일)?|기한)\s*(?:은|는|이|이란)?\s*[:：]?\s*(?:없(?:음|습니다|어요|다)|제한\s*없음)|무기한")
_DEADLINE_CUE = re.compile(r"마감|기한|제출일|회신일|까지|deadline|\bdue\s+(?:date|by)\b", re.I)


_CALENDAR_CUE = re.compile(
    r"(?<![0-9])(?:[0-9]{1,2}\s*월\s*[0-9]{1,2}\s*일|[0-9]{1,2}\s*[/.-]\s*[0-9]{1,2}(?![0-9])|"
    r"[0-9]+\s*(?:영업일|근무일|일|주|개월)\s*이내|(?:[01]?[0-9]|2[0-3]):[0-5][0-9])|내일|모레|오늘|다음\s*주|[월화수목금토일]요일"
)


def omitted_deadline_cue(originals):
    """Return the source line that warrants review, without inferring a date."""
    for text in originals:
        for raw in text.splitlines():
            line = _flat(raw)
            remainder = _NO_DEADLINE.sub("", line)
            if _DEADLINE_CUE.search(remainder):
                return line[:300]
            if remainder == line and _CALENDAR_CUE.search(line) and not re.match(
                    r"^(?:시행|발행|작성|공고)\s*일(?:자)?\s*[:：]", line):
                return line[:300]
    return None


def requires_date_confirmation(proposal):
    status = proposal["date_status"]
    return (status in ("inferred", "unreadable") or proposal.get("deadline_omitted", False)
            or (status == "explicit" and not proposal.get("date_grounded")))


def normalize_details(proposal):
    due_time = proposal.get("due_time")
    evidence = _quote(proposal.get("due_time_evidence"))
    condition = _quote(proposal.get("condition"))
    if due_time is not None and (
        not isinstance(due_time, str) or not _CLOCK.fullmatch(due_time)
        or proposal.get("date_status") != "explicit" or not proposal.get("due_date") or evidence is None
    ):
        raise ValueError("명시된 날짜와 시각 근거를 확인하세요.")
    if due_time is None and evidence is not None:
        raise ValueError("마감 시각이 없는 제안에는 시각 근거를 넣을 수 없습니다.")
    if due_time is None and condition is None:
        return None
    return dict(due_time=due_time, due_time_evidence=evidence, condition=condition)


def _quote(value):
    if value is None:
        return None
    if (not isinstance(value, str) or not value.strip() or len(value) > 300 or any(
        char not in "\t\r\n" and unicodedata.category(char) in {"Cc", "Cf", "Cs"}
        for char in value
    )):
        raise ValueError("일정 근거 문구를 확인하세요.")
    return " ".join(value.split())


def _time_supported(due, due_time, evidence):
    evidence = _flat(evidence or "")
    date_tokens = list(_DATE.finditer(evidence))
    if len(date_tokens) != 1 or set(_mentioned_dates(evidence)) != {due}:
        return False
    following = evidence[date_tokens[0].end():]
    start = _AFTER_DATE.match(following).end()
    if not _CLOCK_QUOTE.match(following, start):
        return False
    for zone in _ZONE.finditer(evidence):
        label = re.sub(r"\s+", "", zone[0].upper())
        if label not in {"+09:00", "+0900", "UTC+09:00", "GMT+09:00", "UTC+0900", "GMT+0900", "JST"}:
            return False
    times = set()
    for item in _CLOCK_QUOTE.finditer(evidence):
        marker, hour, colon_min, korean_min = item.groups()
        if re.match(r"\s*(부터|이후|시작|개시)", evidence[item.end():]):
            return False
        hour = int(hour)
        minute = int(colon_min or korean_min or 0)
        if minute >= 60 or hour >= 24 or (marker and not 1 <= hour <= 12):
            return False
        if marker:
            hour = hour % 12 + (12 if marker == "오후" else 0)
        times.add(f"{hour:02}:{minute:02}")
    return times == {due_time}


def ground_details(details, due, originals, has_images, *, title=None):
    """Retain supported facts, or explicitly unverified image quotes for review."""
    due_time = details["due_time"]
    evidence = details["due_time_evidence"]
    condition = details["condition"]
    normalized_sources = [" ".join(text.split()) for text in originals if text]
    time_plausible = due_time is not None and _time_supported(due, due_time, evidence)
    time_grounded = time_plausible and date_grounded(due, evidence, originals, title=title)
    condition_grounded = condition is not None and any(condition in source for source in normalized_sources)
    dropped = (None, None)
    if not (time_grounded or (has_images and time_plausible)):
        dropped = (due_time, evidence)
        due_time = evidence = None
    if not (condition_grounded or has_images):
        condition = None
    # A discarded time stays visible to the reviewer instead of vanishing silently.
    return dict(due_time=due_time, due_time_evidence=evidence, condition=condition,
                time_grounded=time_grounded, condition_grounded=condition_grounded, details_need_review=True,
                dropped_time=dropped[0], dropped_time_evidence=dropped[1])
