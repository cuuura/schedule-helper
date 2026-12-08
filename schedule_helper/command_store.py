"""Durable request binding, approval, and reversible conversation commands."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from . import recurrence_commands as repetition
from .ai_selection import CLAUDE, SELECTION_CHANGED, selection_snapshot
from .command_contract import READ_ACTIONS, RESET_WORKSPACE, TIMELINE_STATUS, parse_operations
from .command_intent import direct_user_input, explicit_user_text, explicitly_completed, workspace_reset_requested
from .task_chat import requested_days, requested_deadlines
from . import task_deletion
from .task_semantics import save_deadline
from .waiting import close_waiting, recheck_moment, set_recheck_clock
from .workspace_habit_commands import HABIT_COMMANDS, habit_command_explicit
from .workspace_settings import TASK_NOTIFICATION_PREFIX, settings_table, write_setting

KST = timezone(timedelta(hours=9))
MODES = ("confirm", "auto", "risk")
_QUERY = re.compile(r"조회|검색|보여|알려|찾아|브리핑|목록|(?:뭐가?|어떤 게)\s*있|뭐야|완료했(?:나요|어|습니까)")
_READ_END = re.compile(r"(?:(?:보여|알려|찾아)\s*(?:줘요?|주세요|주실래요)|"
                       r"(?:조회|검색)(?:\s*해\s*(?:줘요?|주세요))?|(?:뭐가?|어떤 게)\s*있(?:어|나요|습니까)|"
                       r"뭐야|완료했(?:나요|어|습니까))\s*[?.!？。]*$")
_READ_SUBJECT = re.compile(r"(?<!\w)(?:업무|일정|기록|브리핑|목록|원문|원본|예정)(?:에서|[을를은는이가의])?(?!\w)")
_PERIOD = re.compile(r"(?<!\w)(오늘|내일|어제|모레|이번\s*주|다음\s*주|지난\s*주|"
                     r"[0-9]{4}\s*[-./년]\s*[0-9]{1,2}\s*[-./월]\s*[0-9]{1,2}\s*일?)(?:의|에|까지|로)?(?!\w)")
_READ_STATUS = re.compile(r"(?<!\w)(미완료(?:한|된)?|완료(?:한|된)?|끝난|진행\s*중(?:인)?|하는\s*중(?:인)?|"
                          r"대기\s*(?:중(?:인)?)?|기다리는\s*중(?:인)?|취소된|보관된|(?:해야\s*)?할\s*일)(?!\w)")
_DATE_FIELD = re.compile(r"(?<!\w)(?:실제\s*)?(마감(?:일|인)?|기한|완료일|등록일|등록한|접수일|접수된|재확인)(?!\w)")
_WRITE_IN_READ = re.compile(r"(?:완료|취소|삭제|초기화|등록|추가|변경|수정|연기|재개|중단|해제|지정)\s*"
                            r"(?:해|하[고며면]|한\s*(?:후|뒤)|처리|시키)|바꿔|지워|미뤄|미루|옮겨|앞당겨|늦춰|대기(?:로|\s*처리)|(?:팝업|알림)(?:을|은)?\s*(?:꺼|끄|켜)")
_WRITE_ENDINGS = ("완료", "취소", "삭제", "초기화", "등록", "추가", "변경", "수정", "연기", "재개", "중단", "해제", "지정")
_CHANGE = re.compile(r"완료|취소|연기|변경|수정|바꿔|대기|알림\s*(?:설정|꺼|끄|켜)|재개|습관.*(?:중단|해제|추가|등록|저장|삭제|제거|보관)|(?:구분|분류|카테고리).*(?:추가|만들|지정)")
_NEW_TASK = re.compile(r"(?:새\s*업무|업무명|업무\s*제목).*(?:추가|만들|등록)|"
                       r"(?:업무|일정)(?:으로|에|을|를)?\s*(?:등록|추가|만들)(?:해\s*(?:줘요?|주세요))?\s*[.!。]*$")
_NON_TASK = {"CREATE_CATEGORY": "category", "RENAME_CATEGORY": "category", **dict.fromkeys(HABIT_COMMANDS, "habit")}
_REVIEWED = {"RESCHEDULE_TASK", "DELETE_TASK"} | repetition.MUTATIONS | HABIT_COMMANDS
_TASK_TABLES = {"tasks": "id", "task_board": "task_id", "task_deadlines": "task_id", "task_plan": "task_id",
                "task_archive": "task_id", "workspace_cancelled": "task_id", "waiting_recheck_times": "task_id",
                "annual_cancellation_checks": "task_id", "task_deadline_data": "task_id", "task_importance": "task_id",
                "task_academic_anchors": "task_id", "waiting_auto_returns": "task_id", "task_memo": "task_id"}
_OPTIONAL_TASK_TABLES = {"waiting_recheck_times", "task_deadline_data", "task_importance", "task_academic_anchors",
                         "waiting_auto_returns", "task_memo"}
_TRACKED = {**_TASK_TABLES, "ai_task_sources": "task_id", "recurrence_occurrences": "task_id"}
_ACTION_NAMES = {
    "CREATE_TASK": "업무 등록", "UPDATE_TASK": "업무명 변경", "RESCHEDULE_TASK": "실제 마감 변경",
    "SET_STATUS": "상태 변경", "SET_WAITING": "대기 재확인", "SET_REMINDER": "알림 변경", "SET_CATEGORY": "업무 구분 변경",
    "CREATE_CATEGORY": "업무 구분 추가", "RENAME_CATEGORY": "업무 구분 이름 변경", "DISABLE_HABIT": "습관 알림 중단",
    "CREATE_HABIT": "업무 습관 등록", "EDIT_HABIT": "업무 습관 변경", "DELETE_HABIT": "업무 습관 제거",
    "DELETE_TASK": "업무 영구 삭제", RESET_WORKSPACE: "업무 데이터 초기화",
}
_RESET_OPERATION = dict(id="reset", action=RESET_WORKSPACE, target=None, depends_on=[], payload={})
_DIRECT_INPUT_REQUIRED = "직접 입력한 지시를 확인할 수 없습니다. 업무를 변경하려면 새 메시지로 요청하세요."


def _direct_input(question, targets):
    stored = targets.get("_direct_text")
    return direct_user_input(question, direct_text=stored) if isinstance(stored, str) else ""

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS command_batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT, request_key TEXT NOT NULL UNIQUE, question TEXT NOT NULL,
        targets TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('confirm','auto','risk')),
        state TEXT NOT NULL CHECK(state IN ('pending','review','applied','dismissed','failed','undone')),
        fingerprint TEXT, clarifications TEXT NOT NULL DEFAULT '[]', summary TEXT NOT NULL DEFAULT '',
        created_utc TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS command_items (
        batch_id INTEGER NOT NULL REFERENCES command_batches(id), operation_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL, spec TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('ready','applied','blocked')),
        PRIMARY KEY(batch_id,operation_id), UNIQUE(batch_id,ordinal)
    )""",
    """CREATE TABLE IF NOT EXISTS command_receipts (
        batch_id INTEGER PRIMARY KEY REFERENCES command_batches(id), response TEXT NOT NULL,
        received_utc TEXT NOT NULL, CHECK(length(CAST(response AS BLOB))<=65536)
    )""",
    "CREATE TABLE IF NOT EXISTS task_change_versions(task_id INTEGER PRIMARY KEY, version INTEGER NOT NULL CHECK(version>0))",
    """CREATE TABLE IF NOT EXISTS change_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id INTEGER REFERENCES command_batches(id),
        actor TEXT NOT NULL, occurred_utc TEXT NOT NULL, undo_of INTEGER UNIQUE REFERENCES change_transactions(id)
    )""",
    """CREATE TABLE IF NOT EXISTS change_log (
        transaction_id INTEGER NOT NULL REFERENCES change_transactions(id), ordinal INTEGER NOT NULL,
        entity_kind TEXT NOT NULL, entity_id INTEGER NOT NULL, instance TEXT,
        before_json TEXT, after_json TEXT, schema_version INTEGER NOT NULL DEFAULT 1 CHECK(schema_version=1),
        PRIMARY KEY(transaction_id,ordinal)
    )""",
)
_ENTITY_VERSION_SCHEMA = """CREATE TABLE IF NOT EXISTS command_entity_versions(
    entity_kind TEXT NOT NULL, entity_id INTEGER NOT NULL, version INTEGER NOT NULL CHECK(version>0),
    PRIMARY KEY(entity_kind,entity_id))"""


class CommandReceiptError(ValueError):
    """The provider response violates the explicit command contract."""


class WorkspaceResetStale(ValueError):
    def __init__(self):
        super().__init__("업무 데이터나 설정이 변경되었습니다. 초기화를 다시 요청하세요.")


class WorkspaceResetBackupError(ValueError):
    def __init__(self):
        super().__init__("초기화 전 복구 사본을 만들거나 검증하지 못했습니다. 업무 데이터는 유지됩니다.")


def _registration_requested(text):
    return bool(_NEW_TASK.search(text) or ("\n" not in text and _PERIOD.search(text) and
                re.search(r"등록\s*해\s*(?:줘요?|주세요)\s*[.!。]*$", text)))


def command_requested(text):
    return bool(workspace_reset_requested(text) or task_deletion.is_delete_request(text) or _local_read_request(text) or repetition.is_question(text) or _registration_requested(text) or ((_QUERY.search(text) or _CHANGE.search(text)) and not
                re.search(r"업무로\s*등록|일정에\s*등록", text)))


def change_requested(text):
    if workspace_reset_requested(text):
        return True
    explicit = explicit_user_text(text)
    if not explicit or _local_read_request(text) is not None:
        return False
    body = explicit.rstrip(" .!。")
    return bool(task_deletion.is_delete_request(text) or _registration_requested(explicit) or _WRITE_IN_READ.search(explicit) or explicitly_completed(explicit)
                or (body.endswith(_WRITE_ENDINGS) and _CHANGE.search(body))
                or re.search(r"반복.*(?:만들어|건너뛰)|대기(?:로|\s*처리)|알림(?:을)?\s*설정|(?:미뤄|옮겨|앞당겨)\s*(?:줘|주세요)", body))


def can_begin_without_task(text):
    return bool(workspace_reset_requested(text) or repetition.is_question(text) or _registration_requested(text)
                or re.search(r"구분|분류|카테고리|습관", text))


def review_mode(store):
    configured = store.get_setting("command_review_mode", "risk")
    return configured if configured in MODES else "risk"


def registration_review_mode(store):
    legacy = store.get_setting("ai_review_mode")
    return int(legacy) if legacy in ("0", "1", "2") else {"confirm": 0, "risk": 1, "auto": 2}[review_mode(store)]


def set_review_mode(store, mode):
    if mode is not None and mode not in MODES:  # None restores the unset default
        raise ValueError("AI 처리 방식을 확인하세요.")
    with store._write():
        store.set_setting("command_review_mode", mode)
        store.set_setting("command_review_revision", uuid4().hex)
        store.set_setting("ai_review_mode", None)


def _policy(store):
    return [review_mode(store), store.get_setting("command_review_revision")]


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _ensure(db):
    if not _exists(db, "command_batches"):
        for statement in _SCHEMA:
            db.execute(statement)
    setting_table = settings_table(db)
    for event, rows in (("INSERT", ("NEW",)), ("UPDATE", ("OLD", "NEW")), ("DELETE", ("OLD",))):
        references = " UNION ".join(f"SELECT {row}.key" for row in rows)
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS command_version_task_notifications_{event.lower()}
            AFTER {event} ON {setting_table} BEGIN
                INSERT INTO task_change_versions(task_id,version)
                    SELECT task_id,1 FROM ({references}) AS setting
                    JOIN task_instances ti ON ti.task_id=CAST(substr(setting.key,{len(TASK_NOTIFICATION_PREFIX) + 1}) AS INTEGER)
                    WHERE setting.key='{TASK_NOTIFICATION_PREFIX}' || CAST(ti.task_id AS TEXT)
                ON CONFLICT(task_id) DO UPDATE SET version=version+1;
            END""")
    if _exists(db, "work_categories"):
        db.execute(_ENTITY_VERSION_SCHEMA)
        for event, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS command_version_category_{event.lower()}
                AFTER {event} ON work_categories BEGIN
                    INSERT INTO command_entity_versions VALUES ('category',{row}.id,1)
                    ON CONFLICT(entity_kind,entity_id) DO UPDATE SET version=version+1;
                END""")
    for table, key in _TRACKED.items():
        if table in _OPTIONAL_TASK_TABLES and not _exists(db, table):
            continue
        for event, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS command_version_{table}_{event.lower()}
                AFTER {event} ON {table} BEGIN
                    INSERT INTO task_change_versions(task_id,version) VALUES ({row}.{key},1)
                    ON CONFLICT(task_id) DO UPDATE SET version=version+1;
                END""")


def _snapshot(db, task_id):
    row = db.execute("SELECT instance FROM task_instances WHERE task_id=?", (task_id,)).fetchone()
    if not row:
        return None
    version = db.execute("SELECT version FROM task_change_versions WHERE task_id=?", (task_id,)).fetchone()
    state = {}
    for table, field in _TASK_TABLES.items():
        record = None if table in _OPTIONAL_TASK_TABLES and not _exists(db, table) else db.execute(
            f"SELECT * FROM {table} WHERE {field}=?", (task_id,),
        ).fetchone()
        if table not in _OPTIONAL_TASK_TABLES - {"waiting_recheck_times"} or record is not None:
            state[table] = dict(record) if record is not None else None
            if table == "task_deadline_data":
                state[table]["raw_expression"] = None
    override = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?",
                          (TASK_NOTIFICATION_PREFIX + str(task_id),)).fetchone()
    state["notification_override"] = override[0] if override is not None else None
    return dict(instance=row[0], version=version[0] if version else 0, state=state)


def _matches_snapshot(kind, actual, expected):
    if kind == "task" and actual and expected and "notification_override" not in expected["state"]:
        state = actual["state"].copy()
        state.pop("notification_override", None)
        actual = {**actual, "state": state}
    return actual == expected


def _title(snapshot):
    return snapshot["state"]["tasks"]["title"]


def task_change_before(db, task_id):
    _ensure(db)
    return _snapshot(db, task_id)


def record_task_change(db, task_id, before, actor):
    after = _snapshot(db, task_id)
    if after is None or (before and before["state"] == after["state"]):
        return None
    transaction = db.execute("INSERT INTO change_transactions(actor,occurred_utc) VALUES (?,?)",
                             (actor, _stamp())).lastrowid
    db.execute("INSERT INTO change_log VALUES (?,0,'task',?,?,?,?,1)",
               (transaction, task_id, after["instance"], _json(before), _json(after)))
    return transaction


def _deadline(snapshot):
    state = snapshot["state"]
    return ((state["task_deadlines"] or {}).get("due_date"), (state["task_plan"] or {}).get("due_time"))


def _caption(day, clock):
    return f"{day} {clock}" if day and clock else f"{day} (시각 미지정)" if day else "없음"


def _annual_cancellation(db, item, token, targets):
    """Cancelling a task converted from an annual forecast raises the Q64 question, so approval stays required."""
    if item["action"] != "SET_STATUS" or item["payload"].get("status") != "CANCELLED" or not token or token.startswith("new:"):
        return False
    return db.execute("SELECT 1 FROM annual_decisions WHERE task_id=? AND state='올해도 진행'",
                      (targets[token]["task_id"],)).fetchone() is not None


def _planned_snapshot(payload):
    return {"state": {"tasks": {"title": payload["title"], "completed_at": None, "reminder_at": None},
                      "task_deadlines": {"due_date": payload.get("date")}, "task_plan": {"due_time": payload.get("time")},
                      "task_board": None, "workspace_cancelled": None, "task_archive": None}}


def _status(snapshot):
    state = snapshot["state"]
    if state["workspace_cancelled"] or (state["task_archive"] or {}).get("annual_cancellation"):
        return "취소"
    if state["task_archive"]:
        return "보관"
    if state["tasks"]["completed_at"]:
        return "끝남"
    return (state["task_board"] or {}).get("state", "할 일")


def _plain(value):
    return "".join(re.findall(r"[\w]+", value.casefold()))


def _entity_snapshot(db, kind, identifier):
    if kind == "task":
        return _snapshot(db, identifier)
    if kind == "category":
        row = db.execute("SELECT * FROM work_categories WHERE id=?", (identifier,)).fetchone()
        if row is None:
            return None
        version = db.execute("SELECT version FROM command_entity_versions WHERE entity_kind='category' AND entity_id=?",
                             (identifier,)).fetchone()
        tables = {"task_board": "task_id", "annual_observations": "json_array(title,observed)",
                  "annual_decisions": "json_array(title,year)",
                  "habit_proposals": "id", "ai_registration_categories": "request_id || ':' || position"}
        references = {table: [r[0] for r in db.execute(
            f"SELECT {key} FROM {table} WHERE category=? ORDER BY 1", (row["name"],))]
            for table, key in tables.items() if _exists(db, table)}
        references["work_habits"] = [r[0] for r in db.execute(
            "SELECT id FROM work_habits WHERE category_id=? ORDER BY id", (identifier,))]
        notification = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?",
                                  ("notification_category:" + row["name"],)).fetchone()
        return dict(values=dict(row), version=version[0] if version else 0, references=references,
                    notification=notification[0] if notification else None)
    if kind == "habit":
        row = db.execute("SELECT * FROM work_habits WHERE id=?", (identifier,)).fetchone()
        return dict(row) if row else None
    if kind == "repeat":
        return repetition.snapshot(db, identifier)
    raise ValueError("업무 변경 기록의 종류를 확인하세요.")


def _matches_query(row, query):
    return not query or any(_plain(query) in _plain(value) for value in (row["title"], row.get("category") or ""))


def _local_read_request(question):
    text = " ".join(question.strip().split())
    tail = _READ_END.search(text)
    if not text or _registration_requested(text) or _WRITE_IN_READ.search(text) or explicitly_completed(text):
        return None
    if tail:
        body = text[:tail.start()].strip()
    elif _QUERY.search(text) or (_PERIOD.search(text) and _READ_SUBJECT.search(text)):
        body = text.rstrip(" ?. !？。")
        if body.endswith(_WRITE_ENDINGS):
            return None
    else:
        return None
    if body.endswith(_WRITE_ENDINGS) and not _READ_SUBJECT.search(body):
        return None
    return body, text


def _period(day, token):
    if token is None:
        return None
    token = "".join(token.split())
    offsets = {"오늘": 0, "내일": 1, "어제": -1, "모레": 2, "이번주": 0, "다음주": 7, "지난주": -7}
    if token not in offsets:
        day = date(*map(int, re.findall(r"[0-9]+", token)))
        return day, day
    anchor = day + timedelta(days=offsets[token])
    if token.endswith("주"):
        anchor -= timedelta(days=anchor.weekday())
        return anchor, anchor + timedelta(days=6)
    return anchor, anchor


def _in_period(value, period):
    if period is None:
        return True
    if not value:
        return False
    instant = date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value).astimezone(KST).date()
    return period[0] <= instant <= period[1]


def _read_result(store, action, payload):
    query = payload.get("query", "")
    period = payload.get("period")
    if action == repetition.READ_ACTION:
        return repetition.local_read(store, action, payload)
    if action == "QUERY_HISTORY":
        from .planning import PlanningStore
        rows = [row for row in PlanningStore(store).history(query) if _in_period(row["at_utc"], period)]
        return _listing([f"{row['title']} · {row['event']}" for row in rows], "찾은 기록이 없습니다.")
    if action == "QUERY_SOURCES":
        from .planning import PlanningStore
        first, last = (value.isoformat() for value in period) if period else (None, None)
        rows = [row for row in PlanningStore(store).search(query, first=first, last=last, date_field="received")
                if row["kind"] == "원본"]
        return _listing([f"{row['title']} · {row['detail']}" for row in rows], "찾은 원본이 없습니다.")
    requested = payload.get("status")
    status = TIMELINE_STATUS.get(requested, requested)
    tasks = store.tasks()
    if status in ("취소", "보관"):
        from .planning import PlanningStore
        tasks = [dict(row, due=None, status="취소" if row["status"] == "연간 전환 취소" else row["status"])
                 for row in PlanningStore(store).archived()]
    field = payload.get("date_field", "due")
    rows = [task for task in tasks if (not status or task["status"] == status or
            (status == "미완료" and task["status"] != "끝남")) and _matches_query(task, query)
            and _in_period(task.get(field), period)]
    if action == "GET_BRIEFING":
        rows = sorted((task for task in rows if task["status"] != "끝남"), key=lambda row: (row["due"] or "9999", row["id"]))
    return _listing([f"{row['title']} · {row['status']} · {row['due'] or '기한 없음'}" for row in rows], "찾은 업무가 없습니다.")


def _listing(lines, empty):
    """The first ten lines; a longer result says how many there are so it is never silently cut."""
    if not lines:
        return empty
    shown = "\n".join(lines[:10])
    return shown if len(lines) <= 10 else f"{len(lines)}건 중 10건만 표시했습니다. 검색어를 좁혀 보세요.\n{shown}"


def _clock_named(clock, question):
    """The time is written as 09:00 or spoken as 9시 / 오후 3시 (working-day rule of ``relative_dates``)."""
    from .relative_dates import clock_from_quote

    return clock in question or clock_from_quote(question) == clock


def _explicit(question, item, target, options, requested_on=None):
    action, data = item["action"], item["payload"]
    if action in READ_ACTIONS:
        return True
    question = explicit_user_text(question)
    if not question:
        return False
    if action == "SET_STATUS":
        if data["status"] == "DONE":
            return explicitly_completed(question)
        phrases = {"TODO": r"재개(?:해|\s*처리)|할\s*일로\s*(?:변경|돌려|바꿔)",
                   "IN_PROGRESS": r"(?:착수|시작)(?:해|했|\s*처리)|하는\s*중으로\s*(?:변경|바꿔)|진행\s*중으로\s*(?:변경|바꿔)",
                   "CANCELLED": r"취소(?:\s*처리)?\s*(?:해\s*(?:줘|주세요|주십시오)|했습니다|했어요|했어|함)|(?:업무\s*)?취소\s*[.!。]*$"}
        return bool(re.search(phrases[data["status"]], question))
    if action == "RESCHEDULE_TASK":
        if data["date"] is None:
            return bool(re.search(r"(?:마감|기한).*?(?:없|삭제|지워|제거)", question))
        return (bool(re.search(r"변경|수정|조정|연기|앞당|미뤄|바꿔|바꾸|설정|옮겨", question))
                and data["date"] in requested_days(question, _deadline(target)[0], requested_on)
                and ("time" not in data or (_clock_named(data["time"], question) if data["time"] else "시각" in question)))
    if action in ("SET_WAITING", "SET_REMINDER"):
        word = r"대기|재확인|기다" if action == "SET_WAITING" else "알림"
        if action == "SET_REMINDER" and data["date"] is None:
            return bool(re.search(r"알림(?:을|은)?\s*(?:꺼\s*(?:줘|주세요)|끄기|해제\s*(?:해\s*(?:줘|주세요))?)\s*[.!。]*$", question))
        return (bool(re.search(word, question)) and data["date"] in requested_days(question, None, requested_on)
                and (not data.get("time") or _clock_named(data["time"], question)))
    if action == "UPDATE_TASK":
        return bool(re.search(r"이름|제목|업무명", question)) and _plain(data["title"]) in _plain(question)
    if action == "CREATE_TASK":
        dates = requested_deadlines(question, None)
        periods = _PERIOD.findall(question)
        if not dates and len(periods) == 1 and requested_on:
            try:
                first, last = _period(requested_on, periods[0])
            except ValueError:
                return False
            if first == last:
                dates = (first.isoformat(),)
        return (bool(re.search(r"등록|추가|만들", question)) and _plain(data["title"]) in _plain(question)
                and (data.get("date") in dates if dates else not data.get("date") and not periods)
                and (not data.get("time") or data["time"] in question))
    if action == "CREATE_CATEGORY":
        return bool(re.search(r"(?:분류|구분|카테고리).*(?:추가|만들|등록)", question)) and _plain(data["name"]) in _plain(question)
    if action in ("SET_CATEGORY", "RENAME_CATEGORY"):
        category = options.get(f"category:{data['category_id']}")
        intent = r"(?:분류|구분|카테고리).*(?:변경|옮|지정|배정|바꿔)"
        return (category is not None and bool(re.search(intent, question))
                and (action != "RENAME_CATEGORY" or _plain(data["name"]) in _plain(question)))
    if action in HABIT_COMMANDS:
        habit = options.get(f"habit:{data.get('habit_id')}")
        categories = [value["values"] for key, value in options.items() if key.startswith("category:")]
        return habit_command_explicit(question, action, data, habit, categories)
    return False


def _summary(item, before, options):
    action, data = item["action"], item["payload"]
    if action in repetition.MUTATIONS:
        return repetition.summary(item, before)
    name = _ACTION_NAMES.get(action, action)
    if action == "RENAME_CATEGORY":
        old = options["category:" + str(data["category_id"])]["values"]["name"]
        return f"{name} · {old} → {data['name']}"
    if action in HABIT_COMMANDS:
        habit = options.get(f"habit:{data.get('habit_id')}")
        if action in ("DELETE_HABIT", "DISABLE_HABIT"):
            return f"{name} · {habit['match_text']} · 사용 → 중단"
        effect = data["effect"]
        if data["kind"] == "category":
            effect = options[f"category:{effect}"]["values"]["name"]
        old = f"{habit['match_text']} · {habit['effect']} → " if habit else ""
        return f"{name} · {old}{data['match_text']} · {effect}"
    if not before:
        return f"{name} · {data.get('title') or data.get('name') or ''}".strip(" ·")
    title = _title(before)
    if action == "RESCHEDULE_TASK":
        day, clock = _deadline(before)
        return f"{title} · {name}\n{_caption(day, clock)} → {_caption(data['date'], data.get('time', clock))}"
    if action == "SET_STATUS":
        return f"{title} · {_status(before)} → {TIMELINE_STATUS[data['status']]}"
    if action == "UPDATE_TASK":
        return f"{name} · {title} → {data['title']}"
    if action == "SET_CATEGORY":
        old = (before["state"]["task_board"] or {}).get("category") or "미분류"
        new = options[f"category:{data['category_id']}"]["values"]["name"]
        return f"{title} · {name}\n{old} → {new}"
    if action in ("SET_WAITING", "SET_REMINDER"):
        previous = (before["state"]["task_board"] or {}).get("recheck_date") if action == "SET_WAITING" else before["state"]["tasks"]["reminder_at"]
        return f"{title} · {name}\n{previous or '없음'} → {_caption(data['date'], data.get('time'))}"
    return f"{title} · {name}"


class CommandService:
    def __init__(self, store):
        self.store = store

    def candidates(self, question):
        needle = _plain(question)
        named = [row for row in self.store.tasks() if _plain(row["title"]) and _plain(row["title"]) in needle]
        # "회의록 작성" also contains "회의": the longer title the user wrote is the one meant.
        longest = [_plain(row["title"]) for row in named]
        return [row for row in named if not any(_plain(row["title"]) != other and _plain(row["title"]) in other
                                                for other in longest)][:20]

    def local_read(self, question):
        request = _local_read_request(question)
        if request is None:
            return None
        from .planning import today

        body, text = request
        if not body:
            return "조회할 업무명이나 날짜를 입력하세요."
        if repetition.is_question(text) and re.search(r"반복\s*(?:규칙|일정|목록)", text):
            matches = repetition.candidates(self.store, text)
            return repetition.local_read(self.store, repetition.READ_ACTION, {"query": matches[0]["title"]} if len(matches) == 1 else {})
        periods = _PERIOD.findall(body)
        if len(periods) > 1:
            return "조회할 날짜나 주를 한 번에 하나씩 지정하세요."
        try:
            period = _period(today(), periods[0] if periods else None)
        except ValueError:
            return "조회할 날짜가 올바르지 않습니다. YYYY-MM-DD로 입력하세요."
        status = _READ_STATUS.search(body)
        field = _DATE_FIELD.search(body)
        markers = {match[0] for match in _READ_SUBJECT.finditer(body)}
        if any(value.startswith(("원문", "원본")) for value in markers):
            action = "QUERY_SOURCES"
        elif any(value.startswith("기록") for value in markers):
            action = "QUERY_HISTORY"
        elif "브리핑" in markers:
            action = "GET_BRIEFING"
        else:
            action = "QUERY_TASKS"
        date_field = {"완료일": "completed_utc", "등록일": "created_utc", "등록한": "created_utc",
                      "재확인": "recheck_date"}.get(field[1], "due") if field else "due"
        status_value = None
        if status:
            kind = status[1].replace(" ", "")
            status_value = next(value for prefixes, value in (
                (("미완료", "해야할일"), "미완료"), (("완료", "끝난"), "끝남"), (("대기", "기다리는"), "기다리는 중"),
                (("진행", "하는"), "하는 중"), (("취소",), "취소"), (("보관",), "보관"), (("할일",), "할 일"),
            ) if kind.startswith(prefixes))
            if field is None and period and status_value == "끝남":
                date_field = "completed_utc"
        query = _PERIOD.sub(" ", body)
        query = _READ_SUBJECT.sub(" ", _DATE_FIELD.sub(" ", _READ_STATUS.sub(" ", query)))
        query = re.sub(r"(?<!\w)(?:있(?:어|나요)|조회|검색)(?!\w)", " ", query)
        query = " ".join(query.strip(" ?.!？。'\"‘’“”").split())
        if "완료했" in text and query.endswith(("을", "를")):
            query = query[:-1]
        if action == "QUERY_SOURCES" and len(query) > 200:
            return "원문 검색어를 200자 이내로 입력하세요."
        return _read_result(self.store, action, dict(query=query, period=period, status=status_value, date_field=date_field))

    def record_local_read(self, question, answer):
        if not question.strip() or len(question) > 4000:
            raise ValueError("조회 질문을 4,000자 이내로 입력하세요.")
        with self.store._write() as db:
            _ensure(db)
            mode, _ = _policy(self.store)
            db.execute("""INSERT INTO command_batches(request_key,question,targets,mode,state,summary,created_utc)
                          VALUES (?,?,'{}',?,'applied',?,?)""",
                       ("local-" + uuid4().hex, question, mode, answer[:4000], _stamp()))

    def conversation(self, limit):
        if not _exists(self.store._connection, "command_batches"):
            return []
        rows = self.store._connection.execute("""
            SELECT id,question,summary AS answer,state,
                   CASE WHEN request_key LIKE 'local-%' THEN '로컬 조회'
                        WHEN json_type(targets,'$._conversation') IS NOT NULL THEN '대화' ELSE '업무 명령' END AS title
            FROM command_batches ORDER BY id DESC LIMIT ?""", (max(1, min(limit, 200)),))
        return [dict(row) for row in rows]

    def clarification_target(self):
        db = self.store._connection
        if not _exists(db, "command_batches"):
            return None
        row = db.execute("SELECT state,question,clarifications,targets FROM command_batches ORDER BY id DESC LIMIT 1").fetchone()
        if row is None or row["state"] not in ("applied", "review") or not json.loads(row["clarifications"]):
            return None
        targets = json.loads(row["targets"])
        if set(targets) - {"_engine", "_direct_text", "_material"} != {"t1", "_policy"} or not _direct_input(row["question"], targets):
            return None
        selected = targets["t1"]
        if selected.get("session", "initial") != self.store.get_setting("chat_session", "initial"):
            return None
        task_id = selected["task_id"]
        actual = db.execute("SELECT instance FROM task_instances WHERE task_id=?", (task_id,)).fetchone()
        if actual is None or actual[0] != selected["snapshot"]["instance"]:
            return None
        return next((task for task in self.store.tasks() if task["id"] == task_id), None)

    def begin(self, question, task_ids=(), *, repeat_ids=(), conversation_only=False, include_clarification=False,
              direct_text=None, material_text=None):
        if not isinstance(question, str) or not question.strip() or len(question) > 4000 or "\0" in question:
            raise ValueError("대화 요청을 4,000자 이내로 입력하세요.")
        direct = direct_user_input(question, direct_text=direct_text)
        if material_text is None:
            before, _, after = question.partition(direct) if direct else (question, "", "")
            material = (before + after).strip()
        elif not isinstance(material_text, str) or len(material_text) > len(question) or "\0" in material_text:
            raise ValueError("현재 메시지에 붙여넣은 자료를 확인하세요.")
        else:
            material = material_text
        task_ids = tuple(dict.fromkeys(task_ids))
        repeat_ids = tuple(dict.fromkeys(repeat_ids))
        if len(task_ids) + len(repeat_ids) > 20 or any(type(key) is not int for key in (*task_ids, *repeat_ids)):
            raise ValueError("명령 대상을 확인하세요.")
        if (type(conversation_only) is not bool or type(include_clarification) is not bool
                or ((conversation_only or not direct) and (len(task_ids) > 1 or repeat_ids))
                or (include_clarification and (not conversation_only or len(task_ids) != 1))):
            raise ValueError("대화의 업무 범위를 확인하세요.")
        conversation_only = conversation_only or not direct
        with self.store._write() as db:
            category_command = not conversation_only and bool(re.search(r"구분|분류|카테고리", direct))
            habit_command = not conversation_only and "습관" in direct
            if category_command or habit_command:
                from .workspace_metadata import ensure_workspace_metadata
                ensure_workspace_metadata(db)
            _ensure(db)
            session = self.store.get_setting("chat_session", "initial")
            targets = {"_direct_text": direct}
            if material:
                targets["_material"] = material
            payload = []
            for index, task_id in enumerate(task_ids, 1):
                state = _snapshot(db, task_id)
                if state is None or state["state"]["task_archive"]:
                    raise ValueError("현재 업무 대상을 다시 선택하세요.")
                token = f"t{index}"
                targets[token] = dict(task_id=task_id, snapshot=state, session=session)
                due, clock = _deadline(state)
                payload.append(dict(ref=token, title=_title(state), status=_status(state), due_date=due, due_time=clock))
            for index, repeat_id in enumerate(repeat_ids, 1):
                state = repetition.snapshot(db, repeat_id)
                if state is None or not state["rule"]["is_active"]:
                    raise ValueError("사용 중인 반복 규칙을 다시 선택하세요.")
                token = f"r{index}"
                targets[token] = dict(repeat_id=repeat_id, snapshot=state)
                payload.append(repetition.public_target(self.store, state["rule"], token))
            options, categories, habits = {}, [], []
            phrase = _plain(direct)
            if category_command or habit_command:
                for candidate in db.execute("SELECT id,name FROM work_categories WHERE archived=0 ORDER BY sort_order,id"):
                    if _plain(candidate["name"]) in phrase and len(categories) < 20:
                        categories.append(dict(candidate))
                        options[f"category:{candidate['id']}"] = _entity_snapshot(db, "category", candidate["id"])
            if habit_command:
                for candidate in db.execute("SELECT id,kind,match_text,revision FROM work_habits WHERE enabled=1 ORDER BY id"):
                    if _plain(candidate["match_text"]) and _plain(candidate["match_text"]) in phrase and len(habits) < 20:
                        habits.append(dict(candidate))
                        options[f"habit:{candidate['id']}"] = _entity_snapshot(db, "habit", candidate["id"])
            if options:
                targets["_options"] = options
            mode, revision = _policy(self.store)
            targets["_policy"] = [mode, revision]
            selection = selection_snapshot(self.store)
            if selection[0] is not None:
                targets["_engine"] = list(selection)
            # Follow-up clarification is relevant only to the same task instance.
            # Broad search results can contain unrelated tasks; never replay them.
            prior_turns = []
            if conversation_only:
                selected = targets.get("t1")
                scope = [session, selected["task_id"] if selected else None,
                         selected["snapshot"]["instance"] if selected else None]
                targets["_conversation"] = scope
                previous = db.execute("""SELECT id,json_extract(targets,'$._direct_text') AS direct,summary FROM command_batches
                    WHERE state='applied' AND summary<>'' AND json_extract(targets,'$._conversation')=?
                      AND json_type(targets,'$._direct_text')='text'
                      AND json_type(targets,'$._material') IS NULL
                    ORDER BY id DESC LIMIT 3""", (_json(scope),))
                turns = [(row["id"], row["direct"], row["summary"]) for row in previous]
                followup = self.clarification_target() if include_clarification else None
                if followup and followup["id"] == selected["task_id"]:
                    row = db.execute("""SELECT id,json_extract(targets,'$._direct_text') AS direct,clarifications
                        FROM command_batches WHERE id=(SELECT MAX(id) FROM command_batches)
                          AND json_type(targets,'$._material') IS NULL""").fetchone()
                    if row is not None:
                        turns.append((row["id"], row["direct"], " ".join(json.loads(row["clarifications"]))))
                prior_turns = [dict(question=question[:200], reply=reply[:300]) for _, question, reply in sorted(turns)[-3:]]
            elif len(task_ids) == 1 and not repeat_ids:
                from .task_chat import CONTEXT_TURNS
                previous = db.execute("""
                    SELECT json_extract(targets,'$._direct_text') AS direct, clarifications FROM command_batches
                    WHERE state IN ('applied','review') AND clarifications <> '[]'
                      AND json_extract(targets,'$.t1.snapshot.instance')=?
                      AND COALESCE(json_extract(targets,'$.t1.session'),'initial')=?
                      AND json_type(targets,'$._conversation') IS NULL
                      AND json_type(targets,'$._direct_text')='text'
                      AND json_type(targets,'$._material') IS NULL
                      AND json_type(targets,'$.t2') IS NULL AND json_type(targets,'$.r1') IS NULL
                    ORDER BY id DESC LIMIT ?""", (targets["t1"]["snapshot"]["instance"], session, CONTEXT_TURNS))
                prior_turns = [dict(question=row["direct"][:200],
                                    reply=" ".join(json.loads(row["clarifications"]))[:200])
                               for row in reversed(list(previous))]
            request_key = uuid4().hex
            cursor = db.execute("INSERT INTO command_batches(request_key,question,targets,mode,state,created_utc) "
                                "VALUES (?,?,?,?,'pending',?)", (request_key, question, _json(targets), mode if mode in MODES else "risk", _stamp()))
            return dict(id=cursor.lastrowid, request_key=request_key,
                        question=direct or "첨부한 메시지 자료를 읽고 간단히 설명해 주세요.",
                        **({"material": material} if material else {}), targets=payload,
                        categories=categories, habits=habits, prior_turns=prior_turns, conversation_only=conversation_only)

    def _batch(self, db, identifier):
        return db.execute("SELECT * FROM command_batches WHERE id=?", (identifier,)).fetchone()

    def _items(self, db, identifier, state="ready"):
        return [json.loads(row[0]) for row in db.execute(
            "SELECT spec FROM command_items WHERE batch_id=? AND state=? ORDER BY ordinal", (identifier, state),
        )]

    def record_receipt(self, identifier, response):
        from .claude import MAX_RECEIPT_BYTES

        raw = _json(response) if isinstance(response, dict) else response
        if not isinstance(raw, str) or "\0" in raw or len(raw.encode("utf-8")) > MAX_RECEIPT_BYTES:
            raise ValueError("명령 응답 저장 한도를 확인하세요.")
        with self.store._write() as db:
            return db.execute("""INSERT OR IGNORE INTO command_receipts(batch_id,response,received_utc)
                SELECT id,?,? FROM command_batches WHERE id=? AND state='pending'""",
                (raw, _stamp(), identifier)).rowcount == 1

    def save(self, identifier, response):
        if not self.record_receipt(identifier, response):
            return dict(applied=0, pending=0, summary="이미 처리한 대화입니다.")
        return self.replay(identifier)

    def resume(self):
        db = self.store._connection
        if not _exists(db, "command_receipts"):
            return
        db.execute("""UPDATE command_batches SET state='dismissed',summary=?,fingerprint=NULL
            WHERE state='review' AND json_type(targets,'$._direct_text') IS NULL
            AND json_type(targets,'$._reset') IS NULL""", (_DIRECT_INPUT_REQUIRED,))
        identifiers = [row[0] for row in db.execute("""SELECT b.id FROM command_batches b
            JOIN command_receipts r ON r.batch_id=b.id WHERE b.state='pending' ORDER BY b.id""")]
        for identifier in identifiers:
            try:
                self.replay(identifier)
            except (ValueError, TypeError, RecursionError):
                self.dismiss(identifier, failed=True)

    def replay(self, identifier):
        with self.store._write() as db:
            batch = self._batch(db, identifier)
            receipt = db.execute("SELECT response FROM command_receipts WHERE batch_id=?", (identifier,)).fetchone()
            if batch is None or batch["state"] != "pending" or receipt is None:
                return dict(applied=0, pending=0, summary="이미 처리한 대화입니다.")
            targets = json.loads(batch["targets"])
            if not self._current_engine(targets):
                db.execute("UPDATE command_batches SET state='failed',summary=? WHERE id=?", (SELECTION_CHANGED, identifier))
                return dict(applied=0, pending=0, summary=SELECTION_CHANGED)
            try:
                parsed = parse_operations(receipt["response"], request_key=batch["request_key"])
            except (ValueError, TypeError, RecursionError) as error:
                raise CommandReceiptError("업무 명령 응답의 형식 또는 요청 번호를 확인할 수 없습니다.") from error
            operations = parsed["operations"]
            direct = _direct_input(batch["question"], targets)
            if not direct and operations:
                db.execute("UPDATE command_batches SET state='dismissed',summary=? WHERE id=?",
                           (_DIRECT_INPUT_REQUIRED, identifier))
                return dict(applied=0, pending=0, summary=_DIRECT_INPUT_REQUIRED)
            if any(item["action"] == RESET_WORKSPACE for item in operations) or workspace_reset_requested(direct):
                message = "업무 데이터 초기화는 별도로 요청한 뒤 확인함에서 승인하세요. 이 응답은 적용하지 않았습니다."
                db.execute("UPDATE command_batches SET state='dismissed',summary=? WHERE id=?", (message, identifier))
                return dict(applied=0, pending=0, summary=message)
            if "_conversation" in targets and (operations or not (parsed.get("message") or parsed["clarifications"])):
                raise CommandReceiptError("대화 응답에서 표시할 텍스트를 확인할 수 없습니다.")
            if any(item["action"] == "DELETE_TASK" for item in operations) or task_deletion.is_delete_request(direct):
                return self._offer_deletion(db, batch, targets, direct, operations, parsed["clarifications"])
            options = targets.get("_options", {})
            new_tasks = {"new:" + item["client_ref"]: _planned_snapshot(item["payload"])
                         for item in operations if "client_ref" in item}
            if any(item["target"] is not None and (
                item["target"] not in targets or ("repeat_id" if item["action"] in repetition.MUTATIONS else "task_id")
                not in targets[item["target"]]) and item["target"] not in new_tasks for item in operations):
                raise CommandReceiptError("응답의 대상이 선택한 업무와 일치하지 않습니다.")
            auto, held, blocked, summaries, reads = [], [], set(), [], []
            mode = batch["mode"] if targets.get("_policy", [batch["mode"], None]) == _policy(self.store) else "confirm"
            by_target = {item["target"] for item in operations if item["target"]}
            read_only = _local_read_request(direct) is not None
            requested_on = datetime.fromisoformat(batch["created_utc"]).astimezone(KST).date()
            guarded = {item["target"] for item in operations if item["target"] and item["target"] not in new_tasks and (
                item["action"] in _REVIEWED or item["payload"].get("status") == "CANCELLED"
                or _status(targets[item["target"]]["snapshot"]) == "끝남")}
            unnamed = self._unnamed_targets(targets, direct)
            for ordinal, item in enumerate(operations):
                action, token = item["action"], item["target"]
                snapshot = new_tasks[token] if token in new_tasks else targets[token]["snapshot"] if token else None
                if action in READ_ACTIONS:
                    explicit = True
                elif read_only:
                    explicit = False
                elif action in repetition.MUTATIONS:
                    explicit = repetition.intent(direct, item, snapshot)
                else:
                    explicit = _explicit(direct, item, snapshot, options, requested_on)
                if not explicit or blocked.intersection(item["depends_on"]):
                    state = "blocked"
                    blocked.add(item["id"])
                elif action in READ_ACTIONS:
                    state = "applied" if not item["depends_on"] else "blocked"
                    if state == "applied":
                        reads.append(_read_result(self.store, action, item["payload"]))
                    else:
                        blocked.add(item["id"])
                else:
                    state = "ready"
                    # 자동 처리(§4.4): explicit commands apply at once, including reschedule, multi-target batches,
                    # reopening, repetition and habit commands. Annual-converted cancellation (Q64) is still approved.
                    note = ""
                    if token in unnamed:
                        note = "\n요청 문장에 이 업무의 이름이 없어 확인이 필요합니다."
                    elif action == "CREATE_TASK" and self._same_title_exists(db, item["payload"]):
                        note = "\n같은 제목의 업무가 이미 있습니다. 중복이면 제외하세요."
                    if mode == "auto":
                        candidate_auto = not parsed["clarifications"] and not _annual_cancellation(db, item, token, targets)
                    else:
                        candidate_auto = (mode != "confirm" and not parsed["clarifications"]
                                          and len(by_target) <= 1 and action not in _REVIEWED
                                          and token not in guarded and not item["depends_on"] and not held)
                    (auto if candidate_auto and not note else held).append(item)
                    summaries.append(_summary(item, snapshot, options) + note)
                db.execute("INSERT INTO command_items VALUES (?,?,?,?,?)",
                           (identifier, item["id"], ordinal, _json(item), state))
            details = [*reads, *summaries, *parsed["clarifications"]]
            if parsed.get("message"):
                details.insert(0, parsed["message"])
            if blocked:
                details.append(f"확인할 수 없는 명령 {len(blocked)}건을 보류했습니다.")
                if not summaries:
                    details.append("날짜는 ‘2026-12-18’·‘12월 18일’·‘내일’처럼, 대상은 업무 이름을 넣어 다시 요청해 주세요.")
            summary = "\n\n".join(details) or "변경할 내용을 확인해 주세요."
            fingerprint = sha256(_json(dict(request=batch["request_key"], targets=targets, commands=operations)).encode()).hexdigest()
            # All or nothing: a held command, or in 자동 처리 a blocked one, holds the whole batch for review.
            if (held or (mode == "auto" and blocked)) and auto:
                held_ids = {item["id"] for item in (*auto, *held)}
                held = [item for item in operations if item["id"] in held_ids]
                auto = []
            applied = self._run(db, identifier, targets, auto, "auto") if auto else 0
            # Nothing to approve (everything was blocked): no inbox item, only the reason in the conversation.
            state = "review" if held else "applied" if not blocked or applied or parsed["clarifications"] else "failed"
            db.execute("UPDATE command_batches SET state=?,fingerprint=?,summary=?,clarifications=? WHERE id=?",
                       (state, fingerprint, summary, _json(parsed["clarifications"]), identifier))
            return dict(applied=applied, pending=len(held), summary=summary)

    @staticmethod
    def _unnamed_targets(targets, direct):
        """With several selected tasks, a task whose own title the user did not write is never changed without approval.

        "회의" is not named by "회의록 작성 완료했어" because the longer title that contains it is the one written.
        """
        tokens = {token: _plain(value["snapshot"]["state"]["tasks"]["title"]) for token, value in targets.items()
                  if isinstance(value, dict) and "task_id" in value}
        if len(tokens) < 2:
            return set()
        said = _plain(direct)
        return {token for token, title in tokens.items()
                if not (title and title in said and not any(title != other and title in other and other in said
                                                           for other in tokens.values()))}

    @staticmethod
    def _same_title_exists(db, payload):
        from .operations import _identity_value

        title, day = _identity_value(payload["title"]), payload.get("date")
        return any(_identity_value(row[0]) == title and (not day or not row[1] or row[1][:10] == day)
                   for row in db.execute(
                       "SELECT t.title,d.due_date FROM tasks t LEFT JOIN task_deadlines d ON d.task_id=t.id "
                       "WHERE t.completed_at IS NULL AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)"))

    def _offer_deletion(self, db, batch, targets, direct, operations, clarifications):
        reason = "영구 삭제는 업무 한 건을 지정해 별도로 요청하세요."
        if len(operations) == 1 and not clarifications and operations[0]["action"] == "DELETE_TASK":
            command = operations[0]
            token = command["target"]
            target = targets.get(token, {})
            task = target.get("task_id")
            current = _snapshot(db, task) if task is not None else None
            if current is not None and _matches_snapshot("task", current, target["snapshot"]) and task_deletion.explicit_delete(
                direct, _title(current)
            ):
                try:
                    sources = task_deletion.examine(db, task)
                except ValueError as error:
                    reason = str(error)
                else:
                    day, clock = _deadline(current)
                    category = (current["state"]["task_board"] or {}).get("category") or "미분류"
                    label = f"‘{_title(current)}’ · 업무 #{task} · 마감 {_caption(day, clock)} · {category} · {_status(current)}"
                    targets["_deletion"] = dict(target=token, sources=sources, label=label)
                    summary = task_deletion.caption(label, sources)
                    fingerprint = self._deletion_fingerprint(batch["request_key"], targets, command)
                    db.execute("INSERT INTO command_items VALUES (?,?,0,?,'ready')", (batch["id"], command["id"], _json(command)))
                    db.execute("UPDATE command_batches SET state='review',targets=?,summary=?,fingerprint=? WHERE id=?",
                               (_json(targets), summary, fingerprint, batch["id"]))
                    return dict(applied=0, pending=1, summary=summary)
            else:
                reason = "명시한 업무와 삭제 대상이 일치하는지 확인하고 다시 요청하세요."
        db.execute("UPDATE command_batches SET state='applied',summary=? WHERE id=?", (reason, batch["id"]))
        return dict(applied=0, pending=0, summary=reason)

    @staticmethod
    def _deletion_fingerprint(request, targets, command):
        return sha256(_json(dict(request=request, targets=targets, command=command)).encode()).hexdigest()

    def _current_engine(self, targets):
        prior = targets.get("_engine")
        return prior is None or (isinstance(prior, list) and len(prior) == 2 and prior[0] == CLAUDE
                                 and prior == list(selection_snapshot(self.store)))

    def _reset_scope(self, db, identifier):
        from . import workspace_reset

        return dict(_reset=workspace_reset.examine(db, batch_id=identifier), _policy=_policy(self.store),
                    _reset_engine=list(selection_snapshot(self.store)))

    def _reset_summary(self, snapshot):
        counts = snapshot["counts"]
        return (f"작업공간 · {snapshot['workspace']}\n"
                f"업무 {counts['tasks']}건 · 원본 자료 {counts['sources']}건 · 보관 첨부 {counts['attachments']}건\n"
                f"업무일지 {counts['history_imports']}건 · 학사 일정 {counts['academic_events']}건 · "
                f"연간 관측 {counts['annual_records']}건 · 반복 규칙 {counts['recurrences']}건 · 업무 습관 {counts['habits']}건\n"
                "업무, 미처리 자료, 앱 안의 원본 사본, 업무 이력과 대화, 업무 묶음, 업무 알림, 업무일지, 학사 일정, "
                "연간 관측과 기록, 반복 업무와 회차, 직접 등록하거나 학습한 업무 습관을 초기화합니다.\n"
                "사용자 설정·업무 구분·브리핑 알림·기존 백업·연결 경로의 원래 파일을 유지합니다.\n"
                "검증된 복구 사본을 만든 뒤 초기화합니다. 앱에서 실행 취소할 수 없습니다.\n"
                f"복구 사본 저장 폴더 · {self.reset_backup_directory()}\n"
                "자동 백업에는 최대 30일 남습니다. 정리가 지연될 수 있으며 직접 저장한 백업은 별도로 남습니다.")

    def request_workspace_reset(self, question="업무 데이터 초기화"):
        """Open one local, explicitly approved work-data reset. This uses no AI provider."""
        if not workspace_reset_requested(question):
            raise ValueError("업무 데이터 초기화만 별도로 요청하세요.")
        with self.store._write() as db:
            _ensure(db)
            previous = db.execute("""SELECT id,targets,fingerprint,request_key FROM command_batches WHERE state='review'
                AND json_type(targets,'$._reset') IS NOT NULL ORDER BY id DESC LIMIT 1""").fetchone()
            if previous is not None:
                scope = self._reset_scope(db, previous["id"])
                if (json.loads(previous["targets"]) == scope and
                        previous["fingerprint"] == self._deletion_fingerprint(previous["request_key"], scope, _RESET_OPERATION)):
                    return self.review(previous["id"])
                db.execute("UPDATE command_batches SET state='dismissed' WHERE id=?", (previous["id"],))
            request_key = uuid4().hex
            identifier = db.execute("""INSERT INTO command_batches(request_key,question,targets,mode,state,created_utc)
                VALUES (?,?,'{}',?,'pending',?)""", (request_key, question.strip(), review_mode(self.store), _stamp())).lastrowid
            scope = self._reset_scope(db, identifier)
            summary = self._reset_summary(scope["_reset"])
            fingerprint = self._deletion_fingerprint(request_key, scope, _RESET_OPERATION)
            db.execute("INSERT INTO command_items VALUES (?,?,0,?,'ready')", (identifier, _RESET_OPERATION["id"], _json(_RESET_OPERATION)))
            db.execute("UPDATE command_batches SET state='review',targets=?,summary=?,fingerprint=? WHERE id=?",
                       (_json(scope), summary, fingerprint, identifier))
        return self.review(identifier)

    def reset_backup_path(self, identifier):
        if not _exists(self.store._connection, "command_batches"):
            return None
        row = self._batch(self.store._connection, identifier)
        path = json.loads(row["targets"]).get("reset_backup") if row and row["state"] == "applied" else None
        return Path(path) if path else None

    def reset_backup_directory(self):
        from .planning import PlanningStore

        return PlanningStore(self.store).backup_directory

    def reset_cleanup_pending(self):
        from .workspace_reset import cleanup_pending

        return cleanup_pending(self.store)

    def retry_reset_cleanup(self):
        from .workspace_reset import collect_pending

        return collect_pending(self.store)

    def review(self, identifier):
        if not _exists(self.store._connection, "command_batches"):
            return None
        row = self._batch(self.store._connection, identifier)
        if row is None or row["state"] != "review":
            return None
        targets = json.loads(row["targets"])
        reset = "_reset" in targets
        return dict(row, permanent=reset or "_deletion" in targets, reset=reset)

    def pending(self):
        if not _exists(self.store._connection, "command_batches"):
            return []
        return [dict(row) for row in self.store._connection.execute(
            "SELECT id,COALESCE(json_extract(targets,'$._deletion.label'),question) AS question,summary,"
            "(json_type(targets,'$._deletion') IS NOT NULL OR json_type(targets,'$._reset') IS NOT NULL) AS permanent,"
            "json_type(targets,'$._reset') IS NOT NULL AS reset "
            "FROM command_batches WHERE state='review' ORDER BY id DESC",
        )]

    def last_applied(self):
        if not _exists(self.store._connection, "command_batches"):
            return None
        row = self.store._connection.execute("""SELECT b.id,b.summary FROM command_batches b WHERE b.state='applied'
            AND EXISTS(SELECT 1 FROM change_transactions t WHERE t.batch_id=b.id AND t.undo_of IS NULL)
            ORDER BY b.id DESC LIMIT 1""").fetchone()
        return dict(row) if row else None

    def dismiss(self, identifier, *, failed=False):
        return self.store._connection.execute("UPDATE command_batches SET state=? WHERE id=? AND state IN ('review','pending')",
                                              ("failed" if failed else "dismissed", identifier)).rowcount == 1

    def apply(self, identifier, fingerprint, *, permanent=False, skip_recovery_copy=False):
        if permanent is True and (review := self.review(identifier)) is not None and review["reset"]:
            return self._apply_workspace_reset(identifier, fingerprint, skip_recovery_copy=skip_recovery_copy is True)
        with self.store._write() as db:
            row = self._batch(db, identifier)
            if not row or row["state"] != "review":
                return 0
            if not fingerprint or fingerprint != row["fingerprint"]:
                raise ValueError("미리보기에서 확인한 명령 내용이 바뀌었습니다.")
            targets = json.loads(row["targets"])
            if "_reset" in targets:
                raise ValueError("업무 데이터 초기화 확인 창에서 승인하세요.")
            if not _direct_input(row["question"], targets):
                raise ValueError(_DIRECT_INPUT_REQUIRED)
            if not self._current_engine(targets):
                raise ValueError(SELECTION_CHANGED)
            if targets.get("_policy", [row["mode"], None]) != _policy(self.store):
                raise ValueError("AI 처리 방식이 변경되었습니다. 새 요청으로 다시 확인하세요.")
            commands = self._items(db, identifier)
            if not commands:
                raise ValueError("확인할 수 있는 변경 항목이 없습니다.")
            deletion = targets.get("_deletion")
            if deletion is not None:
                if permanent is not True:
                    raise ValueError("업무 영구 삭제 확인 창에서 삭제를 승인하세요.")
                if (len(commands) != 1 or commands[0]["action"] != "DELETE_TASK" or commands[0]["target"] != deletion["target"]
                        or self._deletion_fingerprint(row["request_key"], targets, commands[0]) != fingerprint):
                    raise ValueError("다시 확인해야 하는 삭제 요청입니다.")
                target = targets[deletion["target"]]
                task = target["task_id"]
                snapshot = _snapshot(db, task)
                if not _matches_snapshot("task", snapshot, target["snapshot"]) or task_deletion.examine(db, task) != deletion["sources"]:
                    raise ValueError("업무나 원본 연결이 변경되었습니다. 삭제 범위를 다시 확인하세요.")
                task_deletion.remove(db, task, snapshot["instance"], deletion["sources"], identifier, _stamp())
                db.execute("""UPDATE command_batches SET state='applied',question='업무 영구 삭제',targets='{}',
                    summary='업무 1건을 영구 삭제했습니다.',fingerprint=NULL WHERE id=?""", (identifier,))
                result = 1
            else:
                if permanent:
                    raise ValueError("영구 삭제 확인 대상이 아닙니다.")
                result = self._run(db, identifier, targets, commands, "approved")
                db.execute("UPDATE command_batches SET state='applied' WHERE id=?", (identifier,))
        if deletion is not None:
            self.store.collect_attachment_objects()
        return result

    def _apply_workspace_reset(self, identifier, fingerprint, *, skip_recovery_copy=False):
        from . import attachments, workspace_reset
        from .workspace_reset_backup import create_reset_backup

        with attachments.storage_lock(self.store.path), self.store._write() as db:
            row = self._batch(db, identifier)
            if row is None or row["state"] != "review":
                return 0
            targets = json.loads(row["targets"])
            if ("_reset" not in targets or not workspace_reset_requested(row["question"]) or
                    not fingerprint or row["fingerprint"] != fingerprint or
                    self._items(db, identifier) != [_RESET_OPERATION] or
                    self._deletion_fingerprint(row["request_key"], targets, _RESET_OPERATION) != fingerprint or
                    self._reset_scope(db, identifier) != targets):
                raise WorkspaceResetStale()
            backup = None
            if not skip_recovery_copy:  # the user asked twice to reset without a recovery copy
                try:
                    backup = create_reset_backup(self.store, storage_locked=True)
                except (OSError, ValueError, sqlite3.Error) as error:
                    raise WorkspaceResetBackupError() from error
            workspace_reset.clear(db, targets["_reset"], batch_id=identifier)
            db.execute("""UPDATE command_batches SET state='applied',question='업무 데이터 초기화',targets=?,
                summary='업무 데이터를 초기화했습니다.',fingerprint=NULL,clarifications='[]' WHERE id=?""",
                (_json(dict(reset_backup=str(backup) if backup else None)), identifier))
        self.retry_reset_cleanup()
        return 1

    def _run(self, db, identifier, targets, commands, actor):
        _ensure(db)
        before = {}
        options = targets.get("_options", {})
        tokens = {item["target"] for item in commands if item["target"] and not item["target"].startswith("new:")}
        for token in tokens:
            selected = targets[token]
            kind = "repeat" if "repeat_id" in selected else "task"
            key = selected[f"{kind}_id"]
            actual = _entity_snapshot(db, kind, key)
            if not _matches_snapshot(kind, actual, selected["snapshot"]):
                raise ValueError("대상 업무가 변경되었습니다. 새 요청으로 다시 확인하세요.")
            before[(kind, key)] = actual
        for item in commands:
            action, data = item["action"], item["payload"]
            if action in ("CREATE_HABIT", "EDIT_HABIT") and data["kind"] == "category":
                key = int(data["effect"])
                if _entity_snapshot(db, "category", key) != options.get(f"category:{key}"):
                    raise ValueError("업무 구분이 변경되었습니다. 새 요청으로 다시 확인하세요.")
            if action in ("SET_CATEGORY", "RENAME_CATEGORY") or (action in HABIT_COMMANDS and action != "CREATE_HABIT"):
                kind = "habit" if action in HABIT_COMMANDS else "category"
                key = data[f"{kind}_id"]
                expected = options.get(f"{kind}:{key}")
                if expected is None or _entity_snapshot(db, kind, key) != expected:
                    raise ValueError("업무 규칙이 변경되었습니다. 새 요청으로 다시 확인하세요.")
                if action != "SET_CATEGORY":
                    before[(kind, key)] = expected
        applied = {item["id"] for item in self._items(db, identifier, "applied")}
        new_tasks = {}
        for item in commands:
            if not set(item["depends_on"]) <= applied:
                raise ValueError("확인되지 않은 선행 명령이 있습니다.")
            token = item["target"]
            if item["action"] in repetition.MUTATIONS:
                key = repetition.mutate(self.store, db, targets[token]["repeat_id"] if token else None, item)
                before.setdefault(("repeat", key), None)
            else:
                task_id = new_tasks[token] if token in new_tasks else targets[token]["task_id"] if token else None
                created = self._mutate(db, task_id, item, options)
                if created is not None:
                    before[(_NON_TASK.get(item["action"], "task"), created)] = None
                    if "client_ref" in item:
                        new_tasks["new:" + item["client_ref"]] = created
            db.execute("UPDATE command_items SET state='applied' WHERE batch_id=? AND operation_id=?",
                       (identifier, item["id"]))
            applied.add(item["id"])
        transaction = db.execute("INSERT INTO change_transactions(batch_id,actor,occurred_utc) VALUES (?,?,?)",
                                 (identifier, actor, _stamp())).lastrowid
        for ordinal, ((kind, key), snapshot) in enumerate(before.items()):
            after = _entity_snapshot(db, kind, key)
            db.execute("INSERT INTO change_log VALUES (?,?,?,?,?,?,?,1)",
                       (transaction, ordinal, kind, key, after.get("instance"), _json(snapshot), _json(after)))
        return len(commands)

    def _mutate(self, db, task_id, item, options):
        action, data = item["action"], item["payload"]
        if action in ("CREATE_CATEGORY", "RENAME_CATEGORY"):
            from .workspace_metadata import save_category_in_transaction

            key = save_category_in_transaction(db, data["name"], category_id=data.get("category_id"))
            return key if action == "CREATE_CATEGORY" else None
        if action in HABIT_COMMANDS:
            from .workspace_metadata import disable_habit_in_transaction, save_habit_in_transaction

            key = data.get("habit_id")
            if action in ("DISABLE_HABIT", "DELETE_HABIT"):
                disable_habit_in_transaction(db, key, options[f"habit:{key}"]["revision"])
                return None
            revision = options[f"habit:{key}"]["revision"] if key is not None else None
            created = save_habit_in_transaction(db, data["kind"], data["match_text"], data["effect"], habit_id=key,
                                                expected_revision=revision)
            return created if key is None else None
        if action == "CREATE_TASK":
            ident = self.store._insert_task(db, data["title"], data.get("date"))
            if data.get("date"):
                _set_deadline(db, ident, data["date"], data.get("time"))
            return ident
        if action == "UPDATE_TASK":
            db.execute("UPDATE tasks SET title=? WHERE id=?", (data["title"], task_id))
        elif action == "RESCHEDULE_TASK":
            _set_deadline(db, task_id, data["date"], data.get("time", _deadline(_snapshot(db, task_id))[1]) if data["date"] else None)
        elif action == "SET_STATUS":
            _set_status(db, task_id, data["status"])
        elif action == "SET_WAITING":
            current = _snapshot(db, task_id)["state"]["task_board"] or {}
            prior = current.get("waiting_prior_state") if current.get("state") == "기다리는 중" else current.get("state")
            db.execute("UPDATE tasks SET completed_at=NULL WHERE id=?", (task_id,))
            db.execute("""INSERT INTO task_board(task_id,state,recheck_date,waiting_prior_state,waiting_revision)
                VALUES (?,'기다리는 중',?,?,hex(randomblob(16))) ON CONFLICT(task_id) DO UPDATE SET state=excluded.state,
                    recheck_date=excluded.recheck_date,waiting_prior_state=excluded.waiting_prior_state,waiting_revision=excluded.waiting_revision""",
                (task_id, data["date"], prior if prior in ("할 일", "하는 중") else "할 일"))
            set_recheck_clock(db, task_id, data.get("time"))
        elif action == "SET_REMINDER":
            moment = recheck_moment(data["date"], data["time"], KST) if data["date"] else None
            value = moment.astimezone(timezone.utc).isoformat() if moment else None
            db.execute("UPDATE tasks SET reminder_at=?,scheduled_utc=NULL WHERE id=?", (value, task_id))
        elif action == "SET_CATEGORY":
            from .workspace_metadata import set_task_category

            set_task_category(db, task_id, data["category_id"])
        else:
            raise ValueError("아직 이 명령은 해당 화면에서 직접 처리해야 합니다.")
        db.execute("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
                   ("대화 · " + _ACTION_NAMES[action], _stamp(), task_id))
        return None

    def undo(self, identifier):
        with self.store._write() as db:
            batch = self._batch(db, identifier)
            if not batch or batch["state"] != "applied":
                return 0
            rows = list(db.execute("""SELECT l.*,t.id AS txn FROM change_log l JOIN change_transactions t ON t.id=l.transaction_id
                WHERE t.batch_id=? AND t.undo_of IS NULL ORDER BY t.id DESC,l.ordinal DESC""", (identifier,)))
            _reverse_rows(db, rows, identifier)
            db.execute("UPDATE command_batches SET state='undone' WHERE id=?", (identifier,))
            return len(self._items(db, identifier, "applied"))

    def task_change_history(self, term="", *, limit=100):
        db = self.store._connection
        if not _exists(db, "change_log"):
            return []
        rows = db.execute("""SELECT t.id,t.actor,t.occurred_utc,l.entity_id,l.before_json,l.after_json,b.summary,
                (t.undo_of IS NOT NULL OR EXISTS(SELECT 1 FROM change_transactions u WHERE u.undo_of=t.id)) AS closed
            FROM change_transactions t JOIN change_log l ON l.transaction_id=t.id
            LEFT JOIN command_batches b ON b.id=t.batch_id WHERE l.entity_kind='task'
            ORDER BY t.id DESC,l.ordinal LIMIT ?""", (limit,))
        results = []
        for row in rows:
            before, after = json.loads(row["before_json"]), json.loads(row["after_json"])
            title = _title(after or before)
            if term and _plain(term) not in _plain(title):
                continue
            event = row["summary"] or _describe_task_change(before, after)
            restorable = not row["closed"] and _matches_current(db, "task", row["entity_id"], row["id"], after)
            results.append(dict(transaction=row["id"], task_id=row["entity_id"], title=title,
                                at_utc=row["occurred_utc"], event=event, closed=bool(row["closed"]),
                                restorable=restorable,
                                reason="" if restorable or row["closed"] else NOT_RESTORABLE))
        return results

    def recent_task_change(self, task_id):
        return next((row for row in self.task_change_history(limit=20)
                     if row["task_id"] == task_id and not row["closed"]), None)

    def restore_transaction(self, transaction):
        db = self.store._connection
        if not _exists(db, "change_transactions"):
            return 0
        item = db.execute("SELECT batch_id FROM change_transactions WHERE id=?", (transaction,)).fetchone()
        if item and item["batch_id"] is not None:
            return self.undo(item["batch_id"])
        with self.store._write() as db:
            rows = list(db.execute("""SELECT l.*,t.id AS txn FROM change_log l JOIN change_transactions t ON t.id=l.transaction_id
                WHERE t.id=? AND t.undo_of IS NULL AND t.batch_id IS NULL
                AND NOT EXISTS(SELECT 1 FROM change_transactions u WHERE u.undo_of=t.id)
                ORDER BY l.ordinal DESC""", (transaction,)))
            if rows:
                _reverse_rows(db, rows, None)
            return len(rows)


def _recheck(snapshot):
    state = snapshot["state"]
    board = state["task_board"] or {}
    if board.get("state") != "기다리는 중" or not board.get("recheck_date"):
        return None
    clock = (state.get("waiting_recheck_times") or {}).get("local_time")
    return f"{board['recheck_date']} {clock}" if clock else board["recheck_date"]


def _wait_mode(snapshot):
    state = snapshot["state"]
    board = state["task_board"] or {}
    if board.get("state") != "기다리는 중":
        return None
    auto = state.get("waiting_auto_returns")
    return "지정 시각까지 대기(자동 복귀)" if auto and auto.get("revision") == board.get("waiting_revision") else "회신·결재 대기"


def _plan_changes(before, after):
    """History lines for importance, lead days, recheck and wait mode, which the snapshots already hold."""
    from .task_semantics import IMPORTANCE_LABELS

    lines = []
    levels = [(snapshot["state"].get("task_importance") or {}).get(
        "level", (snapshot["state"]["task_plan"] or {}).get("priority", 0)) for snapshot in (before, after)]
    if levels[0] != levels[1]:
        lines.append(f"중요도 {IMPORTANCE_LABELS[levels[0]]} → {IMPORTANCE_LABELS[levels[1]]}")
    lead = [(snapshot["state"]["task_plan"] or {}).get("lead_days", 0) for snapshot in (before, after)]
    if lead[0] != lead[1]:
        lines.append(f"권장 착수 {lead[0]}근무일 전 → {lead[1]}근무일 전")
    old, new = ((snapshot["state"].get("task_memo") or {}).get("memo") for snapshot in (before, after))
    if old != new:
        lines.append("메모 " + ("추가" if not old else "삭제" if not new else "변경"))
    old, new = _recheck(before), _recheck(after)
    if old != new:
        lines.append(f"재확인 {old or '없음'} → {new or '없음'}")
    old, new = _wait_mode(before), _wait_mode(after)
    if old != new and (old or new):
        lines.append(f"대기 방식 {old or '없음'} → {new or '없음'}")
    return lines


def _describe_task_change(before, after):
    if before is None:
        return "업무 등록"
    if after is None:
        return "업무 등록 되돌림"
    old, new = _status(before), _status(after)
    lines = [f"상태 {old} → {new}"] if old != new else []
    if _deadline(before) != _deadline(after):
        lines.append(f"마감 {_caption(*_deadline(before))} → {_caption(*_deadline(after))}")
    if _title(before) != _title(after):
        lines.append(f"업무명 {_title(before)} → {_title(after)}")
    for label, table, field in (("구분", "task_board", "category"), ("알림", "tasks", "reminder_at")):
        old = (before["state"][table] or {}).get(field)
        new = (after["state"][table] or {}).get(field)
        if old != new:
            lines.append(f"{label} {old or '없음'} → {new or '없음'}")
    lines.extend(_plan_changes(before, after))
    old, new = (snapshot["state"].get("notification_override") for snapshot in (before, after))
    if old != new:
        from .desktop_timing import MODE_LABELS

        labels = {None: "상속", **{str(i): label for i, label in enumerate(MODE_LABELS)}}
        lines.append(f"업무별 알림 강도 {labels.get(old, '상속')} → {labels.get(new, '상속')}")
    return " · ".join(lines) or "업무 상세 변경"


NOT_RESTORABLE = "이후 변경이 있어 되돌릴 수 없습니다. 더 최근 변경을 먼저 되돌리세요."


def _matches_current(db, kind, entity_id, transaction, after):
    """The entity still looks as this change left it; versions are ignored once later logged changes were all undone."""
    actual = _entity_snapshot(db, kind, entity_id)
    if _matches_snapshot(kind, actual, after):
        return True
    if kind != "task" or not actual or not after or db.execute(
            """SELECT 1 FROM change_log l JOIN change_transactions t ON t.id=l.transaction_id
            WHERE l.entity_kind=? AND l.entity_id=? AND t.id>? AND t.undo_of IS NULL
            AND NOT EXISTS(SELECT 1 FROM change_transactions u WHERE u.undo_of=t.id) LIMIT 1""",
            (kind, entity_id, transaction)).fetchone():
        return False
    return _matches_snapshot(kind, {**actual, "version": after["version"]}, after)


def _reverse_rows(db, rows, batch):
    if not rows or any(not _matches_current(db, row["entity_kind"], row["entity_id"], row["txn"],
                                             json.loads(row["after_json"])) for row in rows):
        raise ValueError("이후 변경이 있거나 되돌릴 수 있는 기록이 없습니다.")
    for row in rows:
        _restore_entity(db, row["entity_kind"], row["entity_id"], json.loads(row["before_json"]), json.loads(row["after_json"]))
    for transaction in {row["txn"] for row in rows}:
        reversal = db.execute("INSERT INTO change_transactions(batch_id,actor,occurred_utc,undo_of) VALUES (?,'undo',?,?)",
                             (batch, _stamp(), transaction)).lastrowid
        for row in rows:
            if row["txn"] == transaction:
                kind, key = row["entity_kind"], row["entity_id"]
                db.execute("INSERT INTO change_log VALUES (?,?,?,?,?,?,?,1)", (reversal, row["ordinal"], kind,
                           key, row["instance"], row["after_json"], _json(_entity_snapshot(db, kind, key))))


def _restore_entity(db, kind, key, before, after):
    if kind == "task":
        if before is None:
            if db.execute("SELECT 1 FROM task_plan WHERE anchor_task=? LIMIT 1", (key,)).fetchone():
                raise ValueError("다른 업무가 이 업무를 기준으로 사용하고 있어 등록을 되돌릴 수 없습니다.")
            db.execute("DELETE FROM annual_cancellation_checks WHERE task_id=?", (key,))
            db.execute("DELETE FROM workspace_cancelled WHERE task_id=?", (key,))
            db.execute("DELETE FROM task_archive WHERE task_id=?", (key,))
            db.execute("DELETE FROM task_deadlines WHERE task_id=?", (key,))
            db.execute("DELETE FROM ai_task_sources WHERE task_id=?", (key,))  # a registration that was linked to its source text
            db.execute("DELETE FROM tasks WHERE id=?", (key,))
            # Undoing a registration means the task was never registered: no record of it stays (AR-08).
            db.execute("DELETE FROM task_history WHERE task_id=?", (key,))
        else:
            original, current = before["state"].copy(), after["state"].copy()
            old = original.pop("notification_override", None)
            new = current.pop("notification_override", None)
            if original != current:
                _restore(db, key, original)
            if old != new:
                write_setting(db, TASK_NOTIFICATION_PREFIX + str(key), old)
    elif kind == "category":
        if before is None:
            if any(after["references"].values()) or after["notification"] is not None:
                raise ValueError("현재 업무가 사용하는 구분을 되돌릴 수 없습니다.")
            db.execute("DELETE FROM work_categories WHERE id=?", (key,))
        else:
            from .workspace_metadata import save_category_in_transaction

            save_category_in_transaction(db, before["values"]["name"], category_id=key)
    elif kind == "habit":
        from .workspace_metadata import restore_habit_in_transaction

        restore_habit_in_transaction(db, key, before, after["revision"])
    elif kind == "repeat":
        repetition.restore(db, key, before, after)


def _set_deadline(db, task_id, day, clock):
    if day:
        db.execute("INSERT INTO task_deadlines VALUES (?,?) ON CONFLICT(task_id) DO UPDATE SET due_date=excluded.due_date",
                   (task_id, day))
    else:
        db.execute("DELETE FROM task_deadlines WHERE task_id=?", (task_id,))
    db.execute("UPDATE task_plan SET due_time=? WHERE task_id=?", (clock, task_id))
    save_deadline(db, task_id, "user" if day else None, retain_estimate=True)


def _set_status(db, task_id, status):
    state = TIMELINE_STATUS[status]
    if status == "DONE":
        db.execute("UPDATE tasks SET completed_at=COALESCE(completed_at,?) WHERE id=?", (_stamp(), task_id))
        close_waiting(db, task_id)
    elif status == "CANCELLED":
        from .planning import PlanningStore

        if not PlanningStore.archive_in_transaction(db, task_id, cancel=True):
            raise ValueError("취소할 업무를 다시 확인하세요.")
    else:
        db.execute("UPDATE tasks SET completed_at=NULL WHERE id=?", (task_id,))
        db.execute("""INSERT INTO task_board(task_id,state) VALUES (?,?) ON CONFLICT(task_id) DO UPDATE SET
            state=excluded.state,recheck_date=NULL,waiting_prior_state=NULL,waiting_revision=NULL""", (task_id, state))


def _restore(db, task_id, state):
    row = state["tasks"]
    db.execute("UPDATE tasks SET title=?,reminder_at=?,completed_at=?,scheduled_utc=? WHERE id=?",
               (row["title"], row["reminder_at"], row["completed_at"], row["scheduled_utc"], task_id))
    if state["annual_cancellation_checks"] is None:
        db.execute("DELETE FROM annual_cancellation_checks WHERE task_id=?", (task_id,))
    for table in ("task_archive", "workspace_cancelled", "task_board", "task_deadlines", "task_plan",
                  "annual_cancellation_checks", "task_deadline_data", "task_importance", "task_academic_anchors",
                  "waiting_auto_returns", "task_memo"):
        if table in _OPTIONAL_TASK_TABLES and not _exists(db, table):
            continue
        record = state.get(table)
        if not record:
            db.execute(f"DELETE FROM {table} WHERE task_id=?", (task_id,))
            continue
        if table == "task_deadline_data" and record["source_id"] is not None and record["source_position"] is None:
            record = {**record, "raw_expression": None}  # a manual registration from a source text keeps no proposal row
        elif table == "task_deadline_data" and record["source_id"] is not None:
            source = db.execute("""SELECT i.date_evidence FROM ai_registration_items i
                WHERE i.request_id=? AND i.position=? AND NOT EXISTS (
                    SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=i.request_id)""",
                (record["source_id"], record["source_position"])).fetchone()
            if source is None:
                raise ValueError("이 변경의 연결 원본을 읽을 수 없습니다.")
            record = {**record, "raw_expression": source[0]}
        columns = {entry[1] for entry in db.execute(f"PRAGMA table_info({table})")}
        if set(record) != columns or record["task_id"] != task_id or any(not re.fullmatch(r"[a-z_][a-z0-9_]*", col) for col in columns):
            raise ValueError("현재 저장 형식과 호환되지 않는 변경 기록입니다.")
        fields = tuple(record)
        names = ",".join(fields)
        placeholders = ",".join("?" for _ in fields)
        current = db.execute(f"SELECT * FROM {table} WHERE task_id=?", (task_id,)).fetchone()
        if current is None:
            db.execute(f"INSERT INTO {table} ({names}) VALUES ({placeholders})", tuple(record[field] for field in fields))
        elif dict(current) != record:
            mutable = tuple(field for field in fields if field != "task_id")
            assignments = ",".join(f"{field}=?" for field in mutable)
            db.execute(f"UPDATE {table} SET {assignments} WHERE task_id=?",
                       (*[record[field] for field in mutable], task_id))
    timed = state.get("waiting_recheck_times")
    set_recheck_clock(db, task_id, timed["local_time"] if timed else None)
