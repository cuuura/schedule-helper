"""Validate read-only search conditions used by both local and AI entry points."""
from datetime import date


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


