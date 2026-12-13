"""Local task details, document identity and creation-only review policy."""
from datetime import date, datetime, timedelta, timezone
import re
import unicodedata

from .desktop_store import _utc_now
from .waiting import auto_return_enabled, close_waiting, recheck_clock, set_auto_return, set_recheck_clock
from .workspace_metadata import attach_work_group
from .habit_learning import record_task_habit_corrections
from .workspace_settings import settings_table

DATE_TOKEN = re.compile(r"(?<!\d)(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?(?!\d)")
_DOCUMENT_HEADER_LENGTH = 2048
_HEADER_FIELD = re.compile(
    r"(?:^|\|)[ \t]*(문서\s*번호|공문\s*번호|발신(?:\s*처)?|보낸\s*곳|시행\s*일(?:자)?)"
    r"[ \t]*[:：][ \t]*([^\n\r|]+)", re.MULTILINE,
)
_HEADER_ROLES = {"문서번호": "number", "공문번호": "number", "발신": "sender", "발신처": "sender",
                 "보낸곳": "sender", "시행일": "issued", "시행일자": "issued"}
_DOCUMENT_FIELDS = ("number", "sender", "issued")


def task_plan(store, task_id):
    row = store._connection.execute("SELECT * FROM task_plan WHERE task_id=?",(task_id,)).fetchone()
    result = dict(row) if row else {}
    from .recurrence_schedule import has_schema as has_repeat_schema
    if has_repeat_schema(store._connection):
        anchor = store._connection.execute(
            "SELECT event_id FROM task_academic_anchors WHERE task_id=?", (task_id,)
        ).fetchone()
        if anchor:
            result["anchor_event_id"] = anchor[0]
    return result


def iso_day(value):
    return date.fromisoformat(value).isoformat() if value else None


class TaskChangedError(ValueError):
    """The task changed elsewhere after the detail form was opened; nothing of the form was saved."""


class FieldError(ValueError):
    """A detail-form input problem that belongs under one field (`field` names it)."""

    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


_KST = timezone(timedelta(hours=9))


def field_day(value, field, label):
    """A YYYY-MM-DD day or None for an empty field; Korean errors that name the field."""
    text = (value or "").strip()
    if not text:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise FieldError(field, f"{label}는 YYYY-MM-DD로 입력하세요. 예: 2026-12-10")
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise FieldError(field, f"{label}가 달력에 없는 날짜입니다. 날짜를 확인하세요.") from None


def field_clock(value, field, label):
    text = (value or "").strip()
    if not text:
        return None
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", text):
        raise FieldError(field, f"{label}은 HH:MM(24시간)으로 입력하세요. 예: 09:30")
    return text


def reminder_value(original, text):
    """The stored reminder instant for the typed Korean time; the original string when the minute is unchanged."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        moment = datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=_KST)
    except ValueError:
        raise FieldError("reminder", "알림은 YYYY-MM-DD HH:MM 형식(한국 시각)으로 입력하세요. 예: 2026-12-25 09:00") from None
    current = original.get("reminder_utc")
    if current and datetime.fromisoformat(current).astimezone(_KST).strftime("%Y-%m-%d %H:%M") == text:
        return current
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "0Z"


def check_details(original, due, details, recheck, status, recheck_time):
    """Validate every typed field in form order before any confirmation; returns the deadline change caption."""
    _, _, change = deadline_change(original, due, details.get("due_time"))
    field_day(details.get("internal_due"), "internal", "내부 취합 마감 날짜")
    if "memo" in details:
        from .task_semantics import clean_memo
        try:
            clean_memo(details["memo"])
        except ValueError as error:
            raise FieldError("memo", str(error)) from None
    if "links" in details:
        from .task_links import clean_links
        try:
            clean_links(details["links"])
        except ValueError as error:
            raise FieldError("links", str(error)) from None
    if (status or original["status"]) == "기다리는 중":
        if not field_day(recheck, "recheck", "재확인 날짜"):
            raise FieldError("recheck", "기다리는 중 상태에는 재확인 날짜가 필요합니다.")
        try:
            recheck_clock(recheck_time)
        except ValueError as error:
            raise FieldError("recheck_time", str(error)) from None
    return change


def deadline_change(original, due, cutoff):
    """Compare the effective day and clock used by the detail view and history."""
    due = field_day(due, "due", "실제 마감 날짜")
    cutoff = field_clock(cutoff, "cutoff", "명시 마감 시각")
    if cutoff and not due:
        raise FieldError("cutoff", "마감 시각과 함께 마감 날짜를 지정하세요.")
    before = (original["due"], original.get("due_time") or None)
    after = (due, cutoff)
    def caption(value):
        day, clock = value
        return f"{day} {clock or '(시각 미지정)'}" if day else "없음"
    change = f"{caption(before)} → {caption(after)}" if before != after else None
    return due, cutoff, change


def _unchanged(store, original, title, due, cutoff, internal, details, category, check_day, clock, status, reminder,
               auto_return):
    """True when saving would write the values the task already has (no history, no reminder rewrite)."""
    plan = task_plan(store, original["id"])
    waiting = (status or original["status"]) == "기다리는 중"
    if (title, due, category, status or original["status"], reminder) != (
            original["title"], original["due"], original["category"], original["status"], original.get("reminder_utc")):
        return False
    if (cutoff, internal) != (plan.get("due_time") or None, plan.get("internal_due") or None):
        return False
    if waiting and (check_day, clock) != (original["recheck_date"], original.get("recheck_time")):
        return False
    if waiting and auto_return is not None and bool(auto_return) != auto_return_enabled(store._connection, original["id"]):
        return False
    if any(key.startswith("habit_") for key in details):
        return False
    if (details["condition"], details["completion_check"], details["priority"], details["lead_days"],
        details.get("anchor_task"), details.get("anchor_event")) != (
            plan.get("condition", ""), plan.get("completion_check", ""), plan.get("priority", 0),
            plan.get("lead_days", 0), plan.get("anchor_task"), plan.get("anchor_event")):
        return False
    if "anchor_event_id" in details and details["anchor_event_id"] != plan.get("anchor_event_id"):
        return False
    if "memo" in details:
        from .task_semantics import clean_memo
        if clean_memo(details["memo"]) != (original.get("memo") or ""):
            return False
    if "links" in details:
        from .task_links import clean_links
        if clean_links(details["links"]) != clean_links(original.get("links")):
            return False
    return details.get("importance", original.get("importance")) == original.get("importance")


def save_details(store,original,title,due,details,category,recheck=None,reminder=None,status=None, *, recheck_time=None, auto_return=None, actor="detail"):
    from .command_store import record_task_change, task_change_before
    from .task_semantics import save_deadline, save_importance

    from .recurrence_schedule import has_schema as has_repeat_schema
    title=title.strip()
    if not title or len(title)>200 or len(category)>100 or any(ord(c)<32 for c in title):
        raise ValueError("업무명과 분류 길이를 확인하세요.")
    check_details(original, due, details, recheck, status, recheck_time)
    due, cutoff, change = deadline_change(original, due, details.get("due_time"))
    internal=field_day(details.get("internal_due"), "internal", "내부 취합 마감 날짜")
    waiting = (status or original["status"]) == "기다리는 중"
    check_day = field_day(recheck, "recheck", "재확인 날짜") if waiting else None
    clock = recheck_clock(recheck_time) if waiting else None
    task_id=original["id"]
    if _unchanged(store, original, title, due, cutoff, internal, details, category, check_day, clock, status, reminder, auto_return):
        return None
    with store._write() as db:
        actual=next((t for t in store.tasks() if t["id"]==task_id),None)
        if actual != original:
            raise TaskChangedError("업무가 변경되었습니다. 상세 화면을 다시 여세요.")
        before = task_change_before(db, task_id)
        keep_auto_return = auto_return_enabled(db, task_id)
        db.execute("UPDATE tasks SET title=?,reminder_at=?,scheduled_utc=CASE WHEN reminder_at IS ? THEN scheduled_utc ELSE NULL END WHERE id=?",
                   (title,reminder,reminder,task_id))
        if due:
            db.execute("INSERT OR REPLACE INTO task_deadlines VALUES(?,?)",(task_id,due))
        else:
            db.execute("DELETE FROM task_deadlines WHERE task_id=?",(task_id,))
        if status and status != original["status"]:
            if status == "끝남":
                db.execute("UPDATE tasks SET completed_at=? WHERE id=?",(_utc_now(),task_id))
                close_waiting(db, task_id)
            else:
                if original["completed_utc"]:
                    db.execute("INSERT INTO task_history(task_id,title,event,at_utc) VALUES(?,?,?,?)",
                               (task_id,title,"이전 완료",original["completed_utc"]))
                if status not in ("할 일","하는 중","기다리는 중"): raise ValueError("상태를 확인하세요.")
                db.execute("UPDATE tasks SET completed_at=NULL WHERE id=?",(task_id,))
                prior=original["status"] if original["status"] in ("할 일","하는 중") else "할 일"
                db.execute("""INSERT INTO task_board(task_id,state,waiting_prior_state,waiting_revision)
                   VALUES(?,?,?,CASE WHEN ?='기다리는 중' THEN hex(randomblob(16)) END)
                   ON CONFLICT(task_id) DO UPDATE SET state=excluded.state,waiting_prior_state=excluded.waiting_prior_state,
                   waiting_revision=excluded.waiting_revision""",(task_id,status,prior if status=="기다리는 중" else None,status))
        db.execute("INSERT OR IGNORE INTO task_board(task_id,state) VALUES(?,'할 일')",(task_id,))
        db.execute("""
            UPDATE task_board SET category=?,recheck_date=?,waiting_revision=CASE
                WHEN ? AND (recheck_date IS NOT ? OR ? OR waiting_revision IS NULL) THEN hex(randomblob(16))
                ELSE waiting_revision END WHERE task_id=?
            """, (category, check_day, waiting, check_day, original.get("recheck_time") != clock, task_id))
        record_task_habit_corrections(db, task_id, title, actual, category, details)
        set_recheck_clock(db, task_id, clock)
        set_auto_return(db, task_id, waiting and (keep_auto_return if auto_return is None else bool(auto_return)))
        db.execute("""INSERT OR REPLACE INTO task_plan(task_id,internal_due,due_time,condition,completion_check,priority,
                    lead_days,anchor_task,anchor_event) VALUES(?,?,?,?,?,?,?,?,?)""",
                   (task_id,internal,cutoff,details["condition"][:500],details["completion_check"][:500],
                    details["priority"],details["lead_days"],details.get("anchor_task"),details.get("anchor_event")))
        if "anchor_event_id" in details and has_repeat_schema(db):
            event_id = details["anchor_event_id"]
            previous = db.execute("SELECT event_id FROM task_academic_anchors WHERE task_id=?", (task_id,)).fetchone()
            if previous is not None and previous[0] != event_id:  # another event (or none): the "종료일 기준" choice no longer applies
                db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", (f"academic_edge:{task_id}",))
            if event_id is None:
                db.execute("DELETE FROM task_academic_anchors WHERE task_id=?", (task_id,))
            else:
                db.execute("""
                    INSERT INTO task_academic_anchors(task_id,event_id) VALUES(?,?)
                    ON CONFLICT(task_id) DO UPDATE SET event_id=excluded.event_id,frozen_preparation=NULL
                    WHERE event_id<>excluded.event_id OR ?
                    """, (task_id, event_id, bool(status and status != "끝남" and original["completed_utc"])))
        event = f"마감 {change} · 사용자 지정" if change else "업무 상세 변경"
        if change:
            save_deadline(db, task_id, "user" if due else None, retain_estimate=True)
        if "importance" in details:
            save_importance(db, task_id, details["importance"])
        if "memo" in details:
            from .task_semantics import save_memo
            save_memo(db, task_id, details["memo"])
        if "links" in details:
            from .task_links import save_links
            save_links(db, task_id, details["links"])
        db.execute("INSERT INTO task_history(task_id,title,event,at_utc) VALUES(?,?,?,?)",
                   (task_id,title,event,_utc_now()))
        return record_task_change(db, task_id, before, actor)


def _identity_value(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).upper().split())


def confirm_key(store, source, number, sender, issued):
    number, sender = _identity_value(number), _identity_value(sender)
    if not number or not sender or max(len(number),len(sender))>160 or not issued:
        raise ValueError("공문번호, 발신처, 시행일을 모두 확인하세요.")
    with store._write() as db:
        if not db.execute("SELECT 1 FROM ai_registration_requests WHERE id=? AND state IN ('pending','ready')",(source,)).fetchone():
            raise ValueError("이미 처리한 자료입니다.")
        db.execute("INSERT OR REPLACE INTO source_document_keys VALUES(?,?,?,?)",(source,number,sender,iso_day(issued)))


def _issued_heading(value: str) -> str | None:
    token = DATE_TOKEN.fullmatch(value.strip().rstrip("."))
    if token:
        try:
            return date(*map(int, token.groups())).isoformat()
        except ValueError:
            pass
    return None


def header_document_fields(materials):
    """The (number, sender, issued) a source's own header states, or None unless all three are there, unambiguous and valid.

    Only used to pre-fill the form; nothing is stored until the user confirms."""
    found = {role: set() for role in _DOCUMENT_FIELDS}
    for original in materials:
        for label, value in _HEADER_FIELD.findall(unicodedata.normalize("NFKC", original or "")[:_DOCUMENT_HEADER_LENGTH]):
            role = _HEADER_ROLES[_identity_value(label)]
            value = value.strip()
            if role == "issued":
                value = _issued_heading(value)
            if value:
                found[role].add(value)
    if any(len(values) != 1 for values in found.values()):
        return None
    return tuple(next(iter(found[role])) for role in _DOCUMENT_FIELDS)


def _same_document_headings(materials, expected, evidence=None):
    """Use one complete header, with no conflicting identity in the same source."""
    grounded = False
    for original in materials:
        heading = unicodedata.normalize("NFKC", original)
        fields = {role: set() for role in _DOCUMENT_FIELDS}
        for label, value in _HEADER_FIELD.findall(heading):
            role = _HEADER_ROLES[_identity_value(label)]
            fields[role].add(_issued_heading(value) if role == "issued" else _identity_value(value))
        if any(fields[role] - {value} for role, value in zip(_DOCUMENT_FIELDS, expected)):
            return False
        if all(fields.values()) and (evidence is None or evidence in _identity_value(heading)):
            grounded = True
    return grounded


def _document_headers(db, source_ids):
    source_ids = list(source_ids)
    headers = {source: [] for source in source_ids}
    for start in range(0, len(source_ids), 100):
        group = source_ids[start:start + 100]
        markers = ",".join("?" for _ in group)
        for source, text in db.execute(f"""SELECT id,substr(input,1,?) FROM ai_registration_requests WHERE id IN ({markers})
            UNION ALL SELECT request_id,substr(extracted_text,1,?) FROM ai_registration_documents
            WHERE request_id IN ({markers}) AND status IN ('extracted','partial')""",
            (_DOCUMENT_HEADER_LENGTH, *group, _DOCUMENT_HEADER_LENGTH, *group)):
            headers[source].append(text)
    return headers


def _capture_only(db, source):
    """The source is images alone: no pasted text and no extracted document text."""
    if not db.execute("SELECT 1 FROM ai_registration_images WHERE request_id=? LIMIT 1", (source,)).fetchone():
        return False
    return not any(value and value.strip() for (value,) in db.execute(
        """SELECT input FROM ai_registration_requests WHERE id=? UNION ALL SELECT extracted_text
        FROM ai_registration_documents WHERE request_id=?""", (source, source)))


def retain_capture_key(db, source):
    """Keep the document key the AI read from a registered capture, so the same notice is found again."""
    row = db.execute("SELECT number,sender,issued,evidence FROM ai_document_suggestions WHERE request_id=?",
                     (source,)).fetchone()
    if not row or not all(row) or not _capture_only(db, source):
        return
    number, sender, evidence = _identity_value(row[0]), _identity_value(row[1]), _identity_value(row[3])
    if not (number in evidence or sender in evidence) or not number or not sender or max(len(number), len(sender)) > 160:
        return
    if _issued_heading(row[2]) is None:
        return
    db.execute("INSERT OR IGNORE INTO source_document_keys VALUES(?,?,?,?)", (source, number, sender, _issued_heading(row[2])))


def matches(store, source):
    """Find linked tasks by confirmed keys or independently grounded source headers."""
    db = store._connection
    owns_snapshot = not db.in_transaction
    if owns_snapshot:
        db.execute("BEGIN")
    try:
        record = db.execute("""SELECT k.number,k.sender,k.issued,s.number,s.sender,s.issued,s.evidence
            FROM ai_registration_requests r LEFT JOIN source_document_keys k ON k.request_id=r.id
            LEFT JOIN ai_document_suggestions s ON s.request_id=r.id
            WHERE r.id=? AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id)""", (source,)).fetchone()
        if record is None:
            return []
        identity = tuple(record[:3])
        if identity[0] is None:
            if not all(record[3:]):
                return []
            identity = (_identity_value(record[3]), _identity_value(record[4]), record[5])
            evidence = _identity_value(record[6])
            if not (identity[0] in evidence or identity[1] in evidence or identity[2] in
                    {_issued_heading(token.group()) for token in DATE_TOKEN.finditer(unicodedata.normalize("NFKC", record[6]))}):
                return []
            # A capture has no header text to compare; what the AI read from the image is the only identity there is.
            if not _capture_only(db, source) and not _same_document_headings(
                    _document_headers(db, (source,))[source], identity, evidence):
                return []

        candidates = list(db.execute("""SELECT t.id,t.title,s.request_id,k.request_id IS NOT NULL AS confirmed
            FROM ai_task_sources s JOIN tasks t ON t.id=s.task_id
            LEFT JOIN source_document_keys k ON k.request_id=s.request_id
            WHERE s.request_id<>? AND (k.request_id IS NULL OR (k.number,k.sender,k.issued)=(?,?,?))
              AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=s.request_id)
              AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
            ORDER BY t.id,s.request_id""", (source, *identity)))
        unconfirmed = {row["request_id"] for row in candidates if not row["confirmed"]}
        # Reviewed suggestions are discarded when a source leaves the ready queue. For older sources
        # without an explicit key, the retained original can still establish the same identity.
        matched = {identifier for identifier, headers in _document_headers(db, unconfirmed).items()
                   if _same_document_headings(headers, identity)}
        unique = {}
        for row in candidates:
            if row["confirmed"] or row["request_id"] in matched:
                previous = unique.get(row["id"])
                if previous is None or row["confirmed"] and not previous["confirmed"]:
                    unique[row["id"]] = {"id": row["id"], "title": row["title"], "source_id": row["request_id"],
                                         "confirmed": bool(row["confirmed"]), "reason": "공문번호·발신처·시행일 일치"}
        return list(unique.values())
    finally:
        if owns_snapshot:
            db.rollback()


def link_source(store, source, task, position):
    with store._write() as db:
        if not db.execute("SELECT 1 FROM ai_registration_requests WHERE id=? AND state IN ('ready','pending')",(source,)).fetchone():
            raise ValueError("이미 처리한 자료입니다.")
        if not any(t["id"]==task for t in store.tasks()):
            raise ValueError("업무가 변경되었습니다.")
        items=store._proposals(db,source)
        if items and (type(position) is not int or position<0 or position>=len(items) or items[position]["approved"]):
            raise ValueError("연결할 미등록 제안을 선택하세요.")
        attach_work_group(db, source, task, position=position)
        db.execute("INSERT OR IGNORE INTO ai_task_sources(task_id,request_id) VALUES(?,?)",(task,source))
        if items: store._mark_approved(db,source,position)
        store._finish_source(db,source)


def resume_startup(store):
    """What the desktop does when it opens a workspace: finish an interrupted command/reset and tidy empty reviews.

    The app no longer analyses anything itself, so it does not replay old AI responses (``resume_analyses``)."""
    from .command_store import CommandService

    CommandService(store).resume()
    store.restore_inconclusive_reviews()


def calendar_entries(store, planning, year, tasks, current_day, *, preview_month=None, span=None, academic_events=None):
    """Keep actual deadlines distinct from local planning dates and forecasts.

    `span` is the (first, last) day the calendar draws; recurrence previews and forecasts cover all of it,
    so a day shown in two months or weeks carries the same chips in both.
    One-day academic events are chips ``("학사", name, "academic:<number>")``; periods are drawn as bands by the calendar
    (``academic_calendar.week_bands``) and so are not entries. `academic_events` is the caller's already read list.
    """
    from .academic_events import AcademicEvents
    from collections import defaultdict
    from calendar import monthrange
    from .planning import annual_open
    from .desktop_timing import habit_preparation_day, read_workday_calendar
    from .task_recommendations import finish_day, preparation_day
    from .recurrence_schedule import has_schema as has_repeat_schema
    result = defaultdict(list)
    def add(day, caption, kind, task=None):
        if day:
            result[str(day)].append((kind, caption, task))
    calendar = read_workday_calendar(store)
    by_id = {t["id"]: t for t in tasks}
    deadlines = {t["id"]: t["due"] for t in store.tasks()}
    academic = defaultdict(list)  # the start days by name: what a task's legacy 착수 기준 (a name only) looks up
    for event in AcademicEvents(store).events() if academic_events is None else academic_events:
        academic[event["title"]].append(date.fromisoformat(event["start"]))
        if not event["end"]:
            add(event["start"], event["title"], "학사", f"academic:{event['id']}" if event["id"] is not None else None)
    for task in tasks:
        add(task["due"], task["title"], "마감", task["id"])
        if task.get("estimated_due") and task["estimated_due"] != task["due"]:
            add(task["estimated_due"], task["title"], "추정 기한", task["id"])
        if task.get("period_start"):
            caption = "일정" if task["period_start"] == task["period_end"] else "기간 시작"
            add(task["period_start"], f"{task['start_time']} {task['title']}" if task.get("start_time") else task["title"],
                caption, task["id"])
            if task["period_end"] != task["period_start"]:
                add(task["period_end"], task["title"], "기간 끝", task["id"])
                first, last = date.fromisoformat(task["period_start"]), date.fromisoformat(task["period_end"])
                if span:
                    first, last = max(first, span[0] - timedelta(days=1)), min(last, span[1] + timedelta(days=1))
                for offset in range(1, min((last - first).days, 400)):
                    add(first + timedelta(days=offset), task["title"], "기간 중", task["id"])
        planned = preparation_day(task, calendar)
        add(planned, task["title"], "권장 착수", task["id"])
        add(finish_day(task), task["title"], "권장 완료", task["id"])
        add(task["recheck_date"], task["title"], "재확인", task["id"])
        if planned is None and not task.get("reminder_utc") and not task.get("completed_utc"):
            add(habit_preparation_day(task, calendar), task["title"], "습관 착수", task["id"])
        if nominal := task.get("annual_preparation"):
            preparation = calendar.preparation_day(date.fromisoformat(nominal))
            caption = task["title"]
            if preparation is not None and preparation.isoformat() != nominal:
                caption += f" · 기준 {nominal}"
            add(preparation, caption, "권장 착수", task["id"])
    explicit_anchors = {}
    if has_repeat_schema(store._connection):
        for task_id, preparation in store._connection.execute(
            "SELECT task_id,preparation_date FROM recurrence_slots WHERE task_id IS NOT NULL"
        ):
            if task_id in by_id:
                add(preparation, by_id[task_id]["title"], "권장 착수", task_id)
        has_end = any(row[1] == "end_day" for row in store._connection.execute("PRAGMA table_info(academic_events)"))
        follows_end = {int(key.split(":", 1)[1]) for key, value in store._connection.execute(
            f"SELECT key,value FROM {settings_table(store._connection)} WHERE key GLOB 'academic_edge:[0-9]*'")
            if value == "end"} if has_end else set()
        explicit_anchors = {task_id: ((end_day if task_id in follows_end and end_day else event_day), frozen)
                            for task_id, event_day, frozen, end_day in store._connection.execute(f"""
            SELECT a.task_id,e.day,a.frozen_preparation,{"v.end_day" if has_end else "NULL"} FROM task_academic_anchors a
            JOIN academic_event_ids e ON e.id=a.event_id LEFT JOIN academic_events v ON v.name=e.name AND v.day=e.day
            """)}
    for row in store._connection.execute("SELECT * FROM task_plan"):
        ident = row["task_id"]
        if ident not in by_id:
            continue
        task = by_id[ident]
        add(row["internal_due"], task["title"], "내부 취합", ident)
        if not (row["lead_days"] or row["anchor_task"] or row["anchor_event"] or ident in explicit_anchors):
            continue
        anchor = iso_day(deadlines.get(row["anchor_task"] or ident))
        if ident in explicit_anchors:
            anchor, frozen = explicit_anchors[ident]
            if frozen and task["completed_utc"]:
                add(frozen, task["title"], "권장 착수", ident)
                continue
        elif row["anchor_event"]:
            available = academic.get(row["anchor_event"], [])
            anchor = available[0].isoformat() if len(available) == 1 else None
        if anchor:
            try:
                start = calendar.preparation_day(calendar.subtract_workdays(date.fromisoformat(anchor), row["lead_days"]))
            except OverflowError:
                continue
            add(start, task["title"], "권장 착수", ident)
    years = range(span[0].year, span[1].year + 1) if span else (year,)
    for candidate_year in years:
        for item in planning.annual_candidates(candidate_year):
            if annual_open(item, current_day):
                add(calendar.preparation_day(date.fromisoformat(item["preparation"])), item["title"], "예상")
    if span:
        beginning, end = span
    else:
        beginning = date(year, preview_month or 1, 1)
        final_month = preview_month or 12
        end = date(year, final_month, monthrange(year, final_month)[1])
    if max(beginning, current_day) <= end:
        for occurrence in planning.preview_recurrences(max(beginning, current_day), end):
            add(occurrence.due, occurrence.title, "반복 예정")
    return result
