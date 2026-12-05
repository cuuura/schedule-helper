"""Validate natural-language habit operations before local review."""
import re
import unicodedata

HABIT_COMMANDS = {"CREATE_HABIT", "EDIT_HABIT", "DELETE_HABIT", "DISABLE_HABIT"}
_UNCONFIRMED = re.compile(r"하지\s*마|말아|않|아니|라면|다면|할까|될까|가능한가|[?？]")


def validate_habit_payload(action, data):
    if action not in {"CREATE_HABIT", "EDIT_HABIT"}:
        return
    kind, phrase, effect = (data[name] for name in ("kind", "match_text", "effect"))
    if (not isinstance(phrase, str) or not phrase.strip() or len(phrase) > 100
            or any(unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in phrase)):
        raise ValueError("습관이 적용될 문구를 확인하세요.")
    if not isinstance(kind, str) or not isinstance(effect, str):
        raise ValueError("습관의 동작을 확인하세요.")
    allowed = (
        kind == "category" and re.fullmatch(r"[1-9][0-9]{0,11}", effect)
        or kind == "reminder_start" and re.fullmatch(r"[0-9]{1,3}", effect) and int(effect) <= 366
        or kind == "default_clock" and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", effect)
        or kind == "split" and effect in {"combine", "separate"}
    )
    if not allowed:
        raise ValueError("습관의 적용 값을 확인하세요.")


def _plain(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def habit_command_explicit(question, action, data, habit=None, categories=()):
    if "습관" not in question or _UNCONFIRMED.search(question):
        return False
    if action != "CREATE_HABIT" and (not habit or _plain(habit["match_text"]) not in _plain(question)):
        return False
    if action == "DISABLE_HABIT":
        return re.search(r"중단|끄|꺼|해제", question) is not None
    if action == "DELETE_HABIT":
        return re.search(r"삭제|지워|제거|보관", question) is not None
    intent = r"추가|등록|만들|저장" if action == "CREATE_HABIT" else r"수정|변경|바꾸|바꿔"
    if not re.search(intent, question) or _plain(data["match_text"]) not in _plain(question):
        return False
    kind, effect = data["kind"], data["effect"]
    if kind == "category":
        return any(str(row["id"]) == effect and _plain(row["name"]) in _plain(question) for row in categories)
    if kind == "reminder_start":
        return re.search(rf"(?<!\d){re.escape(effect)}\s*일\s*전", question) is not None
    if kind == "default_clock":
        return re.search(rf"(?<!\d){re.escape(effect)}(?!\d)", question) is not None
    phrase = r"묶|합치|합쳐" if effect == "combine" else r"나누|나눠|분리"
    return re.search(phrase, question) is not None
