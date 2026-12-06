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
RESET_WORKSPACE = "RESET_WORKSPACE"
_NO_TARGET = READ_ACTIONS | HABIT_COMMANDS | {"CREATE_TASK", "CREATE_CATEGORY", "RENAME_CATEGORY", RESET_WORKSPACE,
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
    RESET_WORKSPACE: (set(), set()),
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
            or set(raw) - {"schema_version", "request_id", "operations", "clarifications", "message"}
            or type(raw.get("schema_version")) is not int or raw["schema_version"] != 1
            or raw.get("request_id") != request_key or not isinstance(raw.get("operations"), list)
            or len(raw["operations"]) > 20):
        raise ValueError("이 요청에 대한 업무 명령 형식을 확인하세요.")
    clarifications = raw.get("clarifications", [])
    message = raw.get("message")
    if "message" in raw and (zone != "explicit_user_command" or raw["operations"] or
            not isinstance(message, str) or not 1 <= len(message.strip()) <= 1000 or len(message) > 1000 or
            any(ord(char) < 32 and char not in "\n\t" or 127 <= ord(char) <= 159 for char in message)):
        raise ValueError("명령이 없는 응답의 대화 문구를 확인하세요.")
    if (not isinstance(clarifications, list) or len(clarifications) > 5 or any(
        not isinstance(text, str) or not 1 <= len(text.strip()) <= 200 or "\0" in text for text in clarifications
    )):
        raise ValueError("추가 확인 항목을 확인하세요.")
    operations, local_references = {}, {}
    for item in raw["operations"]:
        if (not isinstance(item, dict) or not {"action", "payload"} <= set(item) <= {
            "id", "operation_id", "action", "target", "target_ref", "client_ref", "depends_on", "payload", "evidence"
        } or ("id" in item) == ("operation_id" in item) or {"target", "target_ref"} <= set(item)):
            raise ValueError("업무 명령 항목을 확인하세요.")
        key, action = _identifier(item.get("id", item.get("operation_id"))), item["action"]
        if (key in operations or not isinstance(action, str) or action not in _FIELDS
                or (zone == "source_analysis" and action not in SOURCE_ACTIONS)):
            raise ValueError("이 요청에 허용되지 않는 업무 명령입니다.")
        target = item.get("target", item.get("target_ref"))
        client_ref = _identifier(item["client_ref"]) if "client_ref" in item else None
        if action == "CREATE_TASK" and client_ref:
            if client_ref in local_references:
                raise ValueError("같은 새 업무 참조가 두 번 사용되었습니다.")
            local_references[client_ref] = key
        elif client_ref:
            if target is not None or action in _NO_TARGET or applies_recurrence(action):
                raise ValueError("새 업무 참조의 대상을 확인하세요.")
            target = "new:" + client_ref
        if (action in _NO_TARGET) != (target is None):
            raise ValueError("업무 명령의 대상을 확인하세요.")
        if target is not None and (not client_ref or action == "CREATE_TASK"):
            _identifier(target)
            if applies_recurrence(action) and not target.startswith("r"):
                raise ValueError("이 요청의 반복 규칙을 확인하세요.")
        dependencies = item.get("depends_on", [])
        if (not isinstance(dependencies, list) or len(dependencies) > 19
                or len({_identifier(value) for value in dependencies}) != len(dependencies)):
            raise ValueError("명령 선행 관계를 확인하세요.")
        evidence = item.get("evidence", [])
        if (not isinstance(evidence, list) or len(evidence) > 5 or any(
            not isinstance(text, str) or not 1 <= len(text.strip()) <= 300 or "\0" in text for text in evidence
        )):
            raise ValueError("업무 명령의 원문 근거를 확인하세요.")
        operations[key] = dict(id=key, action=action, target=target, depends_on=dependencies,
                               payload=_payload(action, item["payload"]))
        if client_ref and action == "CREATE_TASK":
            operations[key]["client_ref"] = client_ref
    ordered, emitted = [], set()
    while len(emitted) != len(operations):
        runnable = [item for key, item in operations.items()
                    if key not in emitted and all(parent in emitted for parent in item["depends_on"])]
        if not runnable:
            raise ValueError("명령의 선행 관계가 연결되지 않거나 순환합니다.")
        ordered.extend(runnable)
        emitted.update(item["id"] for item in runnable)
    ancestors = {}
    for item in ordered:
        predecessors = set(item["depends_on"])
        ancestors[item["id"]] = predecessors.union(*(ancestors[key] for key in predecessors))
        target = item["target"]
        if target and target.startswith("new:") and local_references.get(target[4:]) not in ancestors[item["id"]]:
            raise ValueError("새 업무를 생성하는 선행 명령을 확인하세요.")
    result = dict(operations=ordered, clarifications=clarifications)
    if message is not None:
        result["message"] = message.strip()
    return result
