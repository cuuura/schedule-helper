"""Korean particle (josa) choice: 은/는, 이/가, 을/를, 과/와, 으로/로 follow the last sound of the word they attach to."""
from __future__ import annotations

_DIGITS_WITH_FINAL = set("013678")  # 영 일 삼 육 칠 팔 end in a consonant; 이 사 오 구 do not (공 too, but "0" is read 영)
_LATIN_WITH_FINAL = set("lmnr")      # 엘 엠 엔 알 (every other letter name ends in a vowel or is read without a final consonant)
_PAIRS = {"은/는": ("은", "는"), "이/가": ("이", "가"), "을/를": ("을", "를"), "과/와": ("과", "와"), "으로/로": ("으로", "로")}


def _final(word: object) -> str:
    """'' (no final consonant), 'ㄹ' or 'x' (a final consonant) for the last pronounceable character of ``word``."""
    for char in reversed(str(word)):
        if "가" <= char <= "힣":
            index = (ord(char) - 0xAC00) % 28
            return "" if index == 0 else "ㄹ" if index == 8 else "x"
        if char.isdigit():
            return "x" if char in _DIGITS_WITH_FINAL else ""
        if char.isalpha():
            return "x" if char.lower() in _LATIN_WITH_FINAL else ""
        # punctuation, quotes, brackets and spaces are skipped: "‘알림 강도’" takes the particle of 도
    return ""


def josa(word: object, kind: str) -> str:
    """The particle of ``kind`` ('은/는', '이/가', '을/를', '과/와', '으로/로') that fits the end of ``word``."""
    with_final, without_final = _PAIRS[kind]
    final = _final(word)
    if kind == "으로/로":
        return "로" if final in ("", "ㄹ") else "으로"
    return with_final if final else without_final


def attach(word: object, kind: str) -> str:
    return f"{word}{josa(word, kind)}"
