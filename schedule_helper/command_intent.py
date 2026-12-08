"""The one phrase that asks for a workspace data reset (the reset confirmation is created from the settings screen)."""

import re

_WORKSPACE_RESET = re.compile(
    r"(?:(?:현재\s+)?작업\s*공간(?:의)?\s+)?(?:모든\s+)?업무\s*데이터"
    r"(?:\s*전체)?(?:를|만)?\s*초기화(?:\s*해\s*(?:줘(?:요)?|주세요|주십시오))?\s*[.!。]*"
)


def workspace_reset_requested(text):
    return (isinstance(text, str) and len(text) <= 120 and len(text.splitlines()) == 1
            and _WORKSPACE_RESET.fullmatch(text.strip()) is not None)
