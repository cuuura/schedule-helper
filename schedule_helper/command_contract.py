"""Strict, request-scoped command proposals for the user conversation."""

from datetime import date
import re

from .waiting import recheck_clock
from .recurrence_commands import READ_ACTION as READ_REPEATS, applies_recurrence, validate_fields as validate_repeat_fields
from .workspace_habit_commands import HABIT_COMMANDS, validate_habit_payload

IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
TIMELINE_STATUS = {"TODO": "할 일", "IN_PROGRESS": "하는 중", "DONE": "끝남", "CANCELLED": "취소"}
READ_ACTIONS = {"QUERY_TASKS", "QUERY_HISTORY", "GET_BRIEFING", READ_REPEATS}
SOURCE_ACTIONS = {"CREATE_TASK"}
_NO_TARGET = READ_ACTIONS | HABIT_COMMANDS | {"CREATE_TASK", "CREATE_CATEGORY", "RENAME_CATEGORY", "RESET_WORKSPACE",
                             "CREATE_REPEAT"}
_FIELDS = {
    "CREATE_TASK": ({"title"}, {"date", "time"}),
    "UPDATE_TASK": ({"title"}, set()),
    "RESCHEDULE_TASK": ({"date"}, {"time"}),
    "SET_STATUS": ({"status"}, set()),
    "SET_WAITING": ({"date"}, {"time"}),
    "SET_REMINDER": ({"date", "time"}, set()),
    "SET_CATEGORY": ({"category_id"}, set()),
    "CREATE_CATEGORY": ({"name"}, set()),
    "RENAME_CATEGORY": ({"category_id", "name"}, set()),
    "DISABLE_HABIT": ({"habit_id"}, set()),
    "CREATE_HABIT": ({"kind", "match_text", "effect"}, set()),
    "EDIT_HABIT": ({"habit_id", "kind", "match_text", "effect"}, set()),
    "DELETE_HABIT": ({"habit_id"}, set()),
    "DELETE_TASK": (set(), set()),
    "RESET_WORKSPACE": (set(), set()),
    "QUERY_TASKS": (set(), {"query", "status"}),
    "QUERY_HISTORY": (set(), {"query"}),
    "GET_BRIEFING": (set(), set()),
    READ_REPEATS: (set(), {"query"}),
    "CREATE_REPEAT": ({"title", "rule"}, set()),
    "UPDATE_REPEAT": ({"rule"}, {"title", "scope"}),
    "STOP_REPEAT": (set(), set()),
    "SKIP_REPEAT": ({"date"}, {"nominal_date"}),
}


def _identifier(value):
    if not isinstance(value, str) or IDENTIFIER.fullmatch(value) is None:
        raise ValueError("업무 명령 식별자를 확인하세요.")
    return value


def _payload(action, data):
    required, optional = _FIELDS[action]
    if not isinstance(data, dict) or not required <= set(data) <= required | optional:
        raise ValueError("업무 명령의 입력 항목을 확인하세요.")
    for key, value in data.items():
        if key in ("title", "query", "name"):
            limit = 100 if key == "name" else 200
            if (not isinstance(value, str) or not value.strip() or len(value.encode("utf-16-le")) // 2 > limit
                    or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value)):
                raise ValueError("업무 이름이나 검색어를 확인하세요.")
        elif key in ("category_id", "habit_id"):
            if type(value) is not int or value <= 0:
                raise ValueError("로컬 후보 번호를 확인하세요.")
        elif key == "status":
            if not isinstance(value, str) or value not in TIMELINE_STATUS:
                raise ValueError("업무 상태를 확인하세요.")
        elif key == "time":
            if value is not None and not recheck_clock(value):
                raise ValueError("업무 명령의 시각을 확인하세요.")
        elif key in ("date", "nominal_date") and value is not None:
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                raise ValueError("업무 명령의 날짜를 확인하세요.")
    if data.get("time") is not None and data.get("date") is None:
        raise ValueError("시각과 함께 날짜를 지정하세요.")
    if action == "SET_WAITING" and not data.get("date"):
        raise ValueError("예약할 날짜를 지정하세요.")
    if action == "SET_REMINDER" and data.get("date") is not None and data.get("time") is None:
        raise ValueError("예약할 시각을 지정하세요.")
    if applies_recurrence(action):
        validate_repeat_fields(action, data)
    validate_habit_payload(action, data)
    return dict(data)


def parse_operations(raw, *, request_key: str, zone: str = "explicit_user_command"):
    from .claude import MAX_RECEIPT_BYTES, _read_object

    if isinstance(raw, (str, bytes)):
        raw = _read_object(raw, MAX_RECEIPT_BYTES)
    if (zone not in ("explicit_user_command", "source_analysis") or not isinstance(raw, dict)
            or set(raw) - {"schema_version", "request_id", "operations", "clarifications"}
            or type(raw.get("schema_version")) is not int or raw["schema_version"] != 1
            or raw.get("request_id") != request_key or not isinstance(raw.get("operations"), list)
            or len(raw["operations"]) > 20):
        raise ValueError("이 요청에 대한 업무 명령 형식을 확인하세요.")
    clarifications = raw.get("clarifications", [])
    if (not isinstance(clarifications, list) or len(clarifications) > 5 or any(
        not isinstance(text, str) or not 1 <= len(text.strip()) <= 200 or "\0" in text for text in clarifications
    )):
        raise ValueError("추가 확인 항목을 확인하세요.")
    operations = {}
    for item in raw["operations"]:
        if not isinstance(item, dict) or not {"id", "action", "payload"} <= set(item) <= {
            "id", "action", "target", "depends_on", "payload"
        }:
            raise ValueError("업무 명령 항목을 확인하세요.")
        key, action = _identifier(item["id"]), item["action"]
        if (key in operations or not isinstance(action, str) or action not in _FIELDS
                or (zone == "source_analysis" and action not in SOURCE_ACTIONS)):
            raise ValueError("이 요청에 허용되지 않는 업무 명령입니다.")
        target = item.get("target")
        if (action in _NO_TARGET) != (target is None):
            raise ValueError("업무 명령의 대상을 확인하세요.")
        if target is not None:
            _identifier(target)
            if applies_recurrence(action) and not target.startswith("r"):
                raise ValueError("이 요청의 반복 규칙을 확인하세요.")
        dependencies = item.get("depends_on", [])
        if (not isinstance(dependencies, list) or len(dependencies) > 19
                or len({_identifier(value) for value in dependencies}) != len(dependencies)):
            raise ValueError("명령 선행 관계를 확인하세요.")
        operations[key] = dict(id=key, action=action, target=target, depends_on=dependencies,
                               payload=_payload(action, item["payload"]))
    ordered, emitted = [], set()
    while len(emitted) != len(operations):
        runnable = [item for key, item in operations.items()
                    if key not in emitted and all(parent in emitted for parent in item["depends_on"])]
        if not runnable:
            raise ValueError("명령의 선행 관계가 연결되지 않거나 순환합니다.")
        ordered.extend(runnable)
        emitted.update(item["id"] for item in runnable)
    return dict(operations=ordered, clarifications=clarifications)
