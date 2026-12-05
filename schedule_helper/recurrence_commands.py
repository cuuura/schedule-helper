"""Repeat rules for the explicit, reviewed desktop command path."""

from __future__ import annotations

from datetime import date, timedelta
from hashlib import sha256
import json
import re

from .command_intent import explicit_user_text
from .planning import PlanningStore, today
from .recurrence_schedule import FREQUENCIES, HOLIDAYS, SELECTORS, RecurrenceRule, has_schema
from .task_chat import requested_deadlines


READ_ACTION = "QUERY_REPEATS"
MUTATIONS = {"CREATE_REPEAT", "UPDATE_REPEAT", "STOP_REPEAT", "SKIP_REPEAT"}
ACTIONS = MUTATIONS | {READ_ACTION}
NAMES = {"CREATE_REPEAT": "반복 규칙 등록", "UPDATE_REPEAT": "반복 규칙 변경",
         "STOP_REPEAT": "반복 규칙 중단", "SKIP_REPEAT": "반복 회차 건너뛰기"}
RULE_KEYS = {"first", "frequency", "end", "selector", "weekday", "ordinal", "holiday",
             "lead_days", "units", "reminder_clock", "academic_event", "academic_offset"}
PROMPT = (
    'For repeat rules use QUERY_REPEATS {query?}, CREATE_REPEAT {title,rule}, UPDATE_REPEAT {rule,title?,scope?}, '
    'STOP_REPEAT {}, SKIP_REPEAT {date,nominal_date?}. For modifying an existing repeat use only an r-prefixed '
    'local target. Omit target for QUERY_REPEATS and CREATE_REPEAT. For UPDATE_REPEAT retain unchanged fields. '
    'rule requires first (YYYY-MM-DD), frequency (daily|weekly|monthly|quarterly|semester|yearly|academic). '
    'Optional rule fields: end (date), selector (date|weekday|nth_weekday|first_workday|last_workday), weekday '
    '(Monday=0 through Sunday=6), ordinal (1–5 or -1 last), holiday (keep|previous|next), lead_days (0–366), '
    'units (calendar|workday), reminder_clock (HH:MM), academic_event (supplied local event id or null), '
    'academic_offset (days). scope is future or whole. Skip date means the displayed due date; provide a nominal '
    'date only if the user specified one. Never invent dates, target refs, event IDs, or policy fields. '
)


def applies_recurrence(action):
    return action in ACTIONS


def is_question(question):
    return bool(re.search(r"반복|매일|매주|매월|매달|분기|매s*학기|매년|매해|회차", question))


def decode_rule(raw):
    if not isinstance(raw, dict) or not {"first", "frequency"} <= set(raw) <= RULE_KEYS:
        raise ValueError("반복 규칙의 날짜와 주기를 확인하세요.")
    values = dict(raw)
    for key in ("first", "end"):
        if key in values and values[key] is not None:
            if not isinstance(values[key], str) or date.fromisoformat(values[key]).isoformat() != values[key]:
                raise ValueError("반복 규칙 날짜를 확인하세요.")
            values[key] = date.fromisoformat(values[key])
    try:
        return RecurrenceRule(**values)
    except (TypeError, ValueError) as error:
        raise ValueError("반복 규칙의 설정을 확인하세요.") from error


def validate_fields(action, payload):
    if action in {"CREATE_REPEAT", "UPDATE_REPEAT"}:
        decode_rule(payload["rule"])
    for key in ("date", "nominal_date"):
        if action == "SKIP_REPEAT" and key in payload and payload[key] is None:
            raise ValueError("건너뛸 회차 날짜를 확인하세요.")
    if "scope" in payload and payload["scope"] not in ("future", "whole"):
        raise ValueError("반복 변경 범위를 확인하세요.")


def _plain(text):
    return "".join(char for char in text.casefold() if char.isalnum())


def candidates(store, question):
    clean = _plain(question)
    return [item for item in PlanningStore(store).recurrences()
            if item["is_active"] and _plain(item["title"]) in clean][:20]


def academic_targets(store, question):
    clean = _plain(question)
    if not has_schema(store._connection):
        return []
    return [dict(id=row[0], name=row[1], date=row[2]) for row in store._connection.execute(
        "SELECT id,name,day FROM academic_event_ids ORDER BY day,id"
    ) if _plain(row[1]) in clean][:20]


def _old_rule(entry):
    state = entry["schedule"]
    record = entry["rule"]
    return (RecurrenceRule.decode(state["schedule"]) if state else RecurrenceRule(
        date.fromisoformat(record["first_date"]), "daily" if record["interval_days"] == 1 else "weekly"
    ))


def snapshot(db, rule_id):
    rule = db.execute("SELECT * FROM recurrence_rules WHERE id=?", (rule_id,)).fetchone()
    if rule is None:
        return None
    current, slots, overrides, latest = None, [], [], None
    if has_schema(db):
        current = db.execute("SELECT * FROM recurrence_schedules WHERE rule_id=?", (rule_id,)).fetchone()
        slots = [dict(row) for row in db.execute(
            "SELECT * FROM recurrence_slots WHERE rule_id=? AND task_id IS NULL ORDER BY slot", (rule_id,))]
        overrides = [dict(row) for row in db.execute(
            "SELECT * FROM recurrence_overrides WHERE rule_id=? ORDER BY slot", (rule_id,))]
        latest = db.execute(
            "SELECT MAX(id) FROM recurrence_schedule_history WHERE rule_id=?", (rule_id,)
        ).fetchone()[0]
    generated = sha256()
    for row in db.execute("SELECT occurrence_date,task_id FROM recurrence_occurrences WHERE rule_id=? ORDER BY occurrence_date",
                          (rule_id,)):
        generated.update(f"{row[0]}:{row[1]}\n".encode())
    return dict(rule=dict(rule), schedule=dict(current) if current else None, slots=slots, overrides=overrides,
                generated=generated.hexdigest(), latest=latest)


def public_target(store, rule, token):
    upcoming = PlanningStore(store).preview_recurrences(today(), today() + timedelta(days=365))
    preview = [dict(date=item.due.isoformat(), nominal_date=item.nominal.isoformat())
               for item in upcoming if item.rule_id == rule["id"]][:5]
    state = snapshot(store._connection, rule["id"])
    actual = _old_rule(state)
    return dict(ref=token, kind="repeat", title=rule["title"], schedule=_public_rule(actual), occurrences=preview)


def _public_rule(rule):
    return json.loads(rule.encode())


def local_read(store, action, payload):
    needle = _plain(payload.get("query", ""))
    rows = [item for item in PlanningStore(store).recurrences() if not needle or needle in _plain(item["title"])]
    return "\n".join(
        f"{item['title']} · {FREQUENCIES[item['frequency']]} · {item['first_date']} · "
        f"{'기준일 확인 필요' if item.get('pending') else '사용 중' if item['is_active'] else '중단'}"
        for item in rows[:10]
    ) or "찾은 반복 규칙이 없습니다."


def _rule_intent(question, payload, before, store):
    rule = decode_rule(payload["rule"])
    current = _old_rule(before) if before else None
    dates = requested_deadlines(question, None)
    frequency_words = {
        "daily": "매일", "weekly": "매주", "monthly": "매월|매달", "quarterly": "분기",
        "semester": r"매\s*학기|학기마다", "yearly": "매년|매해", "academic": r"학사\s*일정",
    }
    if (current is None or current.frequency != rule.frequency) and not re.search(frequency_words[rule.frequency], question):
        return False
    for attr in ("first", "end"):
        value = getattr(rule, attr)
        old = getattr(current, attr) if current else None
        if value != old and value is not None and value.isoformat() not in dates:
            return False
        if old is not None and value is None and not re.search(r"종료(?:일| 날짜)?.*?(?:없|지워|해제)", question):
            return False
    if payload.get("scope") == "whole" and not re.search(r"전체|전부|시작부터", question):
        return False
    proposed = _public_rule(rule)
    baseline = _public_rule(current or RecurrenceRule(rule.first, rule.frequency))
    for key, value in proposed.items():
        if key in {"first", "end", "frequency"} or value == baseline[key]:
            continue
        if key == "academic_event":
            if value is None and re.search(r"기준(?:일|\s*일정)?\s*(?:해제|미정|없|삭제)", question):
                continue
            matching = academic_targets(store, question) if store is not None else []
            if len(matching) > 1:
                matching = [item for item in matching if item["date"] in dates]
            if len(matching) == 1 and matching[0]["id"] == value:
                continue
            return False
        if key == "academic_offset":
            phrase = "앞|전|이전" if rule.academic_offset < 0 else "뒤|후|이후" if rule.academic_offset else "당일|같은"
            if not re.search(rf"{abs(rule.academic_offset)}\s*(?:근무|달력)?일\s*(?:{phrase})"
                             if rule.academic_offset else phrase, question):
                return False
            continue
        terms = {
            "selector": SELECTORS.get(value) if key == "selector" else None,
            "weekday": "월화수목금토일"[rule.weekday] + "요일",
            "ordinal": "마지막" if rule.ordinal == -1 else f"{rule.ordinal}번째",
            "holiday": HOLIDAYS[rule.holiday], "lead_days": f"{rule.lead_days}일",
            "units": "근무일" if rule.units == "workday" else "달력일",
            "reminder_clock": rule.reminder_clock or "알림 해제",
        }
        if not terms.get(key) or _plain(terms[key]) not in _plain(question):
            return False
    return True


def intent(question, item, before, *, store=None):
    action, payload = item["action"], item["payload"]
    if action == READ_ACTION:
        return True
    explicit = explicit_user_text(question)
    if not is_question(explicit):
        return False
    if action == "CREATE_REPEAT":
        return bool(re.search(r"등록|추가|만들", explicit)) and _plain(payload["title"]) in _plain(explicit) and _rule_intent(
            explicit, payload, before, store)
    if before is None or not before["rule"]["is_active"]:
        return False
    if action == "UPDATE_REPEAT":
        return (bool(re.search(r"변경|수정|바꿔", explicit))
                and (not payload.get("title") or _plain(payload["title"]) in _plain(explicit))
                and _rule_intent(explicit, payload, before, store))
    if action == "STOP_REPEAT":
        return bool(re.search(r"중단|정지|더\s*이상.*반복", explicit))
    if action == "SKIP_REPEAT":
        dates = requested_deadlines(explicit, None)
        return (bool(re.search(r"건너|제외", explicit)) and payload["date"] in dates
                and ("nominal_date" not in payload or payload["nominal_date"] in dates))
    return False


def summary(item, before):
    action, data = item["action"], item["payload"]
    title = data.get("title") or (before["rule"]["title"] if before else "")
    if "rule" in data:
        rule = decode_rule(data["rule"])
        def describe(selected):
            unit = "근무일" if selected.units == "workday" else "달력일"
            fields = [f"{selected.first}부터 {FREQUENCIES[selected.frequency]}",
                      f"종료 {selected.end or '없음'}", SELECTORS[selected.selector]]
            if selected.selector in {"weekday", "nth_weekday"}:
                fields.append("월화수목금토일"[selected.weekday] + "요일")
            if selected.selector == "nth_weekday":
                fields.append("마지막" if selected.ordinal == -1 else f"{selected.ordinal}번째")
            fields.extend([f"휴일 {HOLIDAYS[selected.holiday]}",
                           f"준비 {selected.lead_days}{unit} 전",
                           f"준비 알림 {selected.reminder_clock or '없음'}"])
            if selected.frequency == "academic":
                fields.extend([f"학사 일정 #{selected.academic_event}" if selected.academic_event else "학사 기준 미정",
                               f"오프셋 {selected.academic_offset:+}일"])
            return " · ".join(fields)
        caption = f"설정 {describe(rule)}"
        if before:
            previous = _old_rule(before)
            scope = "전체 규칙" if data.get("scope") == "whole" else "이후 회차"
            caption = f"현재 {describe(previous)}\n변경 {describe(rule)}\n적용 범위 {scope}"
        return f"{title} · {NAMES[action]}\n{caption}"
    if action == "SKIP_REPEAT":
        return f"{title} · {data['date']} · {NAMES[action]}"
    return f"{title} · {NAMES[action]}"


def mutate(store, db, rule_id, item):
    planner, data = PlanningStore(store), item["payload"]
    action = item["action"]
    if action == "CREATE_REPEAT":
        return planner.add_repeat(data["title"], decode_rule(data["rule"]), transaction=db)
    before = snapshot(db, rule_id)
    if before is None or not before["rule"]["is_active"]:
        raise ValueError("사용 중인 반복 규칙을 다시 선택하세요.")
    if action == "UPDATE_REPEAT":
        revision = before["schedule"]["revision"] if before["schedule"] else 0
        changed = planner.update_repeat(
            rule_id, revision, data.get("title") or before["rule"]["title"], decode_rule(data["rule"]),
            scope=data.get("scope", "future"), transaction=db,
        )
    elif action == "STOP_REPEAT":
        changed = planner.stop_recurrence(rule_id, transaction=db)
    elif action == "SKIP_REPEAT":
        day = date.fromisoformat(data["date"])
        matches = [occurrence for occurrence in planner.preview_recurrences(day, day)
                   if occurrence.rule_id == rule_id and ("nominal_date" not in data or
                                                       occurrence.nominal.isoformat() == data["nominal_date"])]
        changed = len(matches) == 1 and planner.skip_repeat_occurrence(matches[0], transaction=db)
    else:
        raise ValueError("이 반복 명령을 적용할 수 없습니다.")
    if not changed:
        raise ValueError("반복 규칙 또는 회차가 바뀌었습니다. 새 요청에서 다시 확인하세요.")
    return rule_id


def restore(db, rule_id, before, after):
    if snapshot(db, rule_id) != after:
        raise ValueError("반복 규칙이 이후 변경되었습니다.")
    if before is None:
        db.execute("UPDATE recurrence_rules SET is_active=0 WHERE id=?", (rule_id,))
        return
    if before["generated"] != after["generated"]:
        raise ValueError("새 회차가 생겼습니다. 반복 규칙 화면에서 직접 조정하세요.")
    previous = before["rule"]
    db.execute("UPDATE recurrence_rules SET title=?,first_date=?,interval_days=?,is_active=? WHERE id=?",
               (previous["title"], previous["first_date"], previous["interval_days"], previous["is_active"], rule_id))
    if not has_schema(db):
        return
    if current := before["schedule"]:
        db.execute("UPDATE recurrence_schedules SET schedule=?,effective_date=?,revision=revision+1 WHERE rule_id=?",
                   (current["schedule"], current["effective_date"], rule_id))
    elif after["schedule"]:
        db.execute("DELETE FROM recurrence_schedules WHERE rule_id=?", (rule_id,))
    db.execute("DELETE FROM recurrence_slots WHERE rule_id=? AND task_id IS NULL", (rule_id,))
    for slot in before["slots"]:
        if slot["task_id"] is None:
            db.execute("INSERT INTO recurrence_slots(rule_id,slot,nominal_date) VALUES(?,?,?)",
                       (rule_id, slot["slot"], slot["nominal_date"]))
    historical = _old_rule(after)
    revision = after["schedule"]["revision"] if after["schedule"] else 0
    db.execute("""INSERT INTO recurrence_schedule_history(rule_id,revision,title,schedule,effective_date)
                  VALUES(?,?,?,?,?)""", (rule_id, revision, after["rule"]["title"], historical.encode(),
                                           after["schedule"].get("effective_date") if after["schedule"] else None))
