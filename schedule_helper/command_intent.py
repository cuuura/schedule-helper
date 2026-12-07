"""The current user's explicit statement is the authority for completion."""

import re

_QUOTED = re.compile(r'“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|"[^"]*"|\x27[^\x27]*\x27')
_NON_COMMAND = re.compile(
    r"[?？]|하지\s*(?:마|말|않|못)|말고|아니|않았|했(?:나요|습니까|는지|을까)|했는[지가]|"
    r"(?:완료|제출)(?:하|했|했을)?(?:면|다면)|(?:완료|제출)할\s*(?:예정|계획)|됐(?:나요|는지)|"
    r"(?:라고|란)\s*(?:적|쓰|나와)|완료\s*조건|라고\s*가정|는\s*가정|해야\s*하"
)
_DONE = re.compile(
    r"(?:완료(?:\s*처리)?\s*(?:해\s*(?:줘|주세요|주십시오)|했습니다|했어요|했어|함)|"
    r"완료(?:로|로\s*바꿔)\s*(?:처리|바꿔)\s*(?:해\s*)?(?:줘|주세요)|"
    r"(?:마쳤|끝냈|제출했|마무리했|끝났|다\s*했|완료됐|완료되었)(?:습니다|어요|어)|"
    r"완료\s*(?:처리\s*)?부탁\s*(?:해\s*요|해|합니다|드려요|드립니다)?|완료|마침)\s*[.!。]*$"
)
_WORKSPACE_RESET = re.compile(
    r"(?:(?:현재\s+)?작업\s*공간(?:의)?\s+)?(?:모든\s+)?업무\s*데이터"
    r"(?:\s*전체)?(?:를|만)?\s*초기화(?:\s*해\s*(?:줘(?:요)?|주세요|주십시오))?\s*[.!。]*"
)
_MATERIAL_LINE = re.compile(r"^\s*(?:[>＞]|(?:from|to|sent|subject|date|보낸\s*사람|받는\s*사람|보낸\s*날짜)\s*[:：])", re.I)


def direct_user_input(text, *, direct_text=None):
    """Return a single user-authored line suitable for local authorization."""
    if not isinstance(text, str) or (direct_text is not None and not isinstance(direct_text, str)):
        raise ValueError("직접 입력한 지시를 확인하세요.")
    if direct_text is not None and direct_text.strip() not in text:
        raise ValueError("직접 입력한 지시가 현재 메시지와 일치하지 않습니다.")
    candidate = (text if direct_text is None else direct_text).strip()
    if len(candidate.splitlines()) != 1 or _MATERIAL_LINE.match(candidate):
        return ""
    return candidate


def explicit_user_text(text):
    """Drop quoted material and decline uncertain, conditional or negative speech."""
    content = _QUOTED.sub(" ", direct_user_input(text)).strip()
    return "" if _NON_COMMAND.search(content) else content


def explicitly_completed(text):
    return bool(_DONE.search(explicit_user_text(text)))


def workspace_reset_requested(text):
    return (isinstance(text, str) and len(text) <= 120 and len(text.splitlines()) == 1
            and _WORKSPACE_RESET.fullmatch(text.strip()) is not None)
