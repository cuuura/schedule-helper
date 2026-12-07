"""Validate read-only search conditions used by both local and AI entry points."""
from datetime import date, datetime, timedelta, timezone
import json

STATUS_CHOICES = ("할 일", "하는 중", "기다리는 중", "끝남", "취소", "보관")
DATE_FIELDS = {"created": "등록일", "due": "실제 마감일", "completed": "완료일", "received": "원본 접수일"}
_KEYS = {"query", "category", "status", "priority", "first", "last", "date_field"}


_PARTICLES = ("에서", "으로", "은", "는", "이", "가", "을", "를", "의", "에", "로")


def fold(text) -> str:
    """NFKC, case-insensitive and without spaces: "학생 명단" and "학생명단", "ＰＤＦ" and "pdf" compare equal."""
    import unicodedata

    return "".join(unicodedata.normalize("NFKC", text or "").casefold().split())


def query_tokens(term) -> list[tuple[str, str]]:
    """Each space-separated word as (word, word without a trailing particle). Every word must be present."""
    tokens = []
    for piece in (term or "").split():
        word = fold(piece)
        if not word:
            continue
        stem = word
        for particle in _PARTICLES:
            if word.endswith(particle) and len(word) - len(particle) >= 2:
                stem = word[:-len(particle)]
                break
        tokens.append((word, stem))
    return tokens


def matches(haystack, tokens) -> bool:
    folded = fold(haystack)
    return all(word in folded or stem in folded for word, stem in tokens)


def validate_filters(query, category, status, priority, first, last, date_field):
    if not isinstance(query, str) or len(query) > 200 or "\0" in query:
        raise ValueError("검색어를 200자 이내로 입력하세요.")
    if category is not None and (not isinstance(category, str) or not category or len(category) > 100 or "\0" in category):
        raise ValueError("검색의 업무 구분을 확인하세요.")
    if status is not None and status not in STATUS_CHOICES:
        raise ValueError("검색의 업무 상태를 확인하세요.")
    if priority is not None and (type(priority) is not int or not 0 <= priority <= 3):
        raise ValueError("검색의 중요도를 확인하세요.")
    if not isinstance(date_field, str) or date_field not in DATE_FIELDS:
        raise ValueError("검색 날짜 기준을 확인하세요.")
    for value in (first, last):
        if value is not None and (not isinstance(value, str) or date.fromisoformat(value).isoformat() != value):
            raise ValueError("검색 기간은 YYYY-MM-DD로 지정하세요.")
    if first is not None and last is not None and last < first:
        raise ValueError("검색 종료일은 시작일보다 앞설 수 없습니다.")


def parse_filter_reply(value, categories):
    if not isinstance(value, dict) or set(value) != _KEYS | {"intent", "clarification"} or value["intent"] != "QUERY_LOCAL":
        raise ValueError("읽기 전용 검색 조건을 확인하지 못했습니다.")
    validate_filters(**{key: value[key] for key in _KEYS})
    if value["category"] is not None and value["category"] not in categories:
        raise ValueError("검색에 사용한 업무 구분이 없습니다.")
    if not isinstance(value["clarification"], str) or len(value["clarification"]) > 300 or "\0" in value["clarification"]:
        raise ValueError("검색 조건 확인 문구가 올바르지 않습니다.")
    return value


def propose_filters(question, categories, *, cancel=None, transmission_guard=None):
    from .claude import _read_object, _run_request

    data = json.dumps({"question": question, "categories": categories,
                       "today_kst": datetime.now(timezone(timedelta(hours=9))).date().isoformat()}, ensure_ascii=False)
    instructions = (
        'Translate the Korean question into read-only local search filters. Use no tools, SQL, IDs, file paths or changes. '
        'Return exactly {"intent":"QUERY_LOCAL","query":"","category":null,"status":null,"priority":null,'
        '"first":null,"last":null,"date_field":"created","clarification":""}. '
        'Use a short substring keyword for query and category only from categories. '
        'Status must be one of 할 일, 하는 중, 기다리는 중, 끝남, 취소, 보관 or null. '
        'Priority is 0 normal, 1 important, 2 very important, 3 low or null. Dates are YYYY-MM-DD or null. '
        'date_field is created, due, completed, or received for source receipt day. Resolve relative dates against today_kst. '
        'If a condition is ambiguous, ask a short question in clarification instead of inventing it. '
        'For the isolation preflight, return exactly {"tasks":[]}.'
    )
    return parse_filter_reply(_read_object(_run_request(data, (), 60.0, cancel, instructions,
                                                       transmission_guard=transmission_guard)), categories)
