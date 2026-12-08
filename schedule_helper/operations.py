"""Local task details, document identity and creation-only review policy."""
from datetime import date, datetime, time, timedelta, timezone
import re
import unicodedata

from .desktop_store import _utc_now, completion_question
from .deadline_evidence import _time_supported, requires_date_confirmation
from .waiting import auto_return_enabled, close_waiting, recheck_clock, set_auto_return, set_recheck_clock
from .workspace_metadata import attach_work_group
from .habit_learning import record_task_habit_corrections

DATE_TOKEN = re.compile(r"(?<!\d)(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?(?!\d)")
_DOCUMENT_HEADER_LENGTH = 2048
_HEADER_FIELD = re.compile(
    r"(?:^|\|)[ \t]*(문서\s*번호|공문\s*번호|발신(?:\s*처)?|보낸\s*곳|시행\s*일(?:자)?)"
    r"[ \t]*[:：][ \t]*([^\n\r|]+)", re.MULTILINE,
)
_HEADER_ROLES = {"문서번호": "number", "공문번호": "number", "발신": "sender", "발신처": "sender",
                 "보낸곳": "sender", "시행일": "issued", "시행일자": "issued"}
_DOCUMENT_FIELDS = ("number", "sender", "issued")
_AUTOREGISTRATION_HOLD = re.compile(
    r"(?:등록|저장|추가|반영)\s*(?:은|는|을|를)?\s*"
    r"(?:하(?:지|진)\s*(?:마|말|않)|안\s*(?:해|함)|말고|금지|보류|취소)"
    r"|(?:확인|검토|검증)\s*만(?:\s|[.!?]|$)|(?:확인|검토|검증)\s*부터\s*(?:해|하|부탁)"
    r"|(?:확인|검토|검증)\s*(?:한\s*)?후\s*(?:등록|저장|추가|반영)"
    r"|아닙니다|아니(?:라고|에요|예요|다|야)|아님"
    r"|(?:일정|기간|기한|마감|회의|행사|예약)\s*(?:은|는|이|가|을|를)?\s*"
    r"(?:모두\s*)?취소(?:됐|되|합니다|해|함|됨|예정|입니다)"
)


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
            raise ValueError("업무가 변경되었습니다. 상세 화면을 다시 여세요.")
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


def auto_summary(store, source):
    """Tasks registered automatically from the source that have not been undone, in proposal order."""
    ids = [row[0] for row in store._connection.execute(
        """SELECT a.task_id FROM ai_registration_auto_tasks a JOIN ai_registration_policy p ON p.request_id=a.request_id
        WHERE a.request_id=? AND a.task_id IS NOT NULL AND p.undone_utc IS NULL ORDER BY a.position""", (source,))]
    tasks = {task["id"]: task for task in store.tasks()}
    return [tasks[ident] for ident in ids if ident in tasks]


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


def grounded(text,p,mode):
    rows=[line for line in text.splitlines() if p["title"] in line]
    if not rows or p["date_status"] not in ("explicit","none"):
        return False
    if p["date_status"]=="none":
        return mode==2 and all(not DATE_TOKEN.search(line) for line in rows)
    matched=False
    for line in rows:
        tokens=list(DATE_TOKEN.finditer(line))
        if len(tokens)!=1:
            return False
        token=tokens[0]
        try:
            if date(*map(int,token.groups())).isoformat()!=p["due_date"]: return False
        except ValueError:
            return False
        if not (re.search(r"(기한|마감|제출일)\s*[:：]?\s*$",line[:token.start()]) or
                re.match(r"\s*(까지|마감)",line[token.end():])):
            return False
        evidence=p["date_evidence"] or ""
        matched |= bool(evidence and evidence in line and token.group().strip() in evidence)
    return matched


def apply_auto(store,source):
    from .annual_intake import options as annual_options
    from .command_store import registration_review_mode
    from .relative_dates import explicit_grounded, inferred_grounded
    from .task_recommendations import adopt_schedule, auto_period_grounded, source_reference_day
    from .task_semantics import proposal_deadline

    with store._write() as db:
        row=db.execute("""SELECT p.mode,r.input,r.memo,r.created_utc FROM ai_registration_policy p JOIN ai_registration_requests r
            ON r.id=p.request_id WHERE r.id=? AND r.state='ready' AND p.applied_utc IS NULL""",(source,)).fetchone()
        if not row: return 0
        db.execute("UPDATE ai_registration_policy SET applied_utc=? WHERE request_id=?",(_utc_now(),source))
        mode = min(row["mode"], registration_review_mode(store))
        if mode == 0:
            return 0
        if db.execute("SELECT 1 FROM ai_document_suggestions WHERE request_id=?",(source,)).fetchone() or matches(store,source):
            return 0
        documents=[r[0] for r in db.execute(
            "SELECT extracted_text FROM ai_registration_documents WHERE request_id=? AND status='extracted'",(source,))]
        text=row["input"]+"\n"+"\n".join(documents)
        if _AUTOREGISTRATION_HOLD.search(unicodedata.normalize("NFKC", text + "\n" + row["memo"])):
            return 0
        reference=source_reference_day(row["created_utc"])
        added=0
        proposals = store._proposals(db, source)
        originals = [row["input"], *documents]
        for p in proposals:
            if (p.get("dropped_time") and p["date_status"] == "explicit" and not p["approved"]
                    and _time_supported(p["due_date"], p["dropped_time"], p["dropped_time_evidence"])
                    and explicit_grounded(p["title"], p["due_date"], p["dropped_time_evidence"], originals)):
                # The review view ties a time to its task by title words; a notice's single deadline line is enough here.
                p = dict(p, due_time=p["dropped_time"], due_time_evidence=p["dropped_time_evidence"], time_grounded=True,
                         dropped_time=None, dropped_time_evidence=None)
            # Each detail that is kept must carry an original quotation that the source itself confirms.
            if (p["approved"] or p.get("dropped_time")
                    or (p.get("due_time") and not p.get("time_grounded"))
                    or (p.get("condition") and not p.get("condition_grounded"))
                    or (p.get("category_needs_review") and not p.get("category_grounded"))):
                continue
            date_confirmed=False
            if p.get("schedule"):
                if len(proposals) != 1:
                    continue
                originals, has_images = store._source_evidence(db, source)
                incomplete = db.execute("SELECT 1 FROM ai_registration_documents WHERE request_id=? AND status<>'extracted'",
                                        (source,)).fetchone()
                if incomplete or has_images or not auto_period_grounded(p, originals, memo=row["memo"], reference=reference):
                    continue
                title = _identity_value(p["title"])
                active_titles = db.execute("SELECT t.title FROM tasks t WHERE NOT EXISTS "
                                           "(SELECT 1 FROM task_archive a WHERE a.task_id=t.id)")
                if any(_identity_value(task[0]) == title for task in active_titles):
                    continue
            else:
                status = p["date_status"]
                computed = status == "inferred" or (status == "explicit" and not DATE_TOKEN.search(p["date_evidence"] or ""))
                if computed:
                    # Only a date the app itself computes from the reference day (내일, 이번 주 금요일, 12/20),
                    # judged for this proposal alone, whatever its sibling proposals are.
                    if not inferred_grounded(p["title"], p["due_date"], originals, reference):
                        continue
                    p = dict(p, date_status="inferred")
                elif status == "explicit" and (requires_date_confirmation(p) or not grounded(text, p, mode)):
                    if not explicit_grounded(p["title"], p["due_date"], p["date_evidence"], originals):
                        continue
                    date_confirmed = True
                elif status != "explicit" and (requires_date_confirmation(p) or not grounded(text, p, mode)):
                    continue
                title = _identity_value(p["title"])
                if any(_identity_value(task[0]) == title and (task[1] or "")[:10] == (p["due_date"] or "")
                       for task in db.execute(
                           "SELECT t.title,d.due_date FROM tasks t LEFT JOIN task_deadlines d ON d.task_id=t.id "
                           "WHERE t.completed_at IS NULL AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)")):
                    continue
            if annual_options(store, source, p["title"], p["due_date"], position=p["position"]):
                continue
            task = store._add_source_task(db, source, p["title"], p["due_date"], due_time=p.get("due_time"),
                                          condition=p.get("condition"), category=p.get("category"), position=p["position"])
            proposal_deadline(db, task, source, dict(p, date_grounded=True) if date_confirmed else p, p["due_date"],
                              clock=p.get("due_time"))
            adopt_schedule(db, task, source, p, p["due_date"])
            db.execute("""INSERT INTO ai_registration_auto_tasks(request_id,position,task_id,created_utc)
                SELECT ?,?,id,created_at FROM tasks WHERE id=?""",(source,p["position"],task))
            store._mark_approved(db,source,p["position"])
            added+=1
        if added: store._finish_source(db,source)
    if added:
        store.collect_attachment_objects()
    return added


def resume_startup(store):
    """What the desktop does when it opens a workspace: finish an interrupted command/reset and tidy empty reviews.

    The app no longer analyses anything itself, so it does not replay old AI responses (``resume_analyses``)."""
    from .command_store import CommandService

    CommandService(store).resume()
    store.restore_inconclusive_reviews()


def resume_analyses(store):
    """Replay committed local responses before opening the desktop."""
    from .command_store import CommandService

    CommandService(store).resume()
    store.restore_inconclusive_reviews()
    replayed = store.replay_pending_receipts()
    for record in store.sources():
        if record["state"] == "ready":
            apply_auto(store, record["id"])
    return replayed


def undo_auto(store, source):
    from .task_recommendations import auto_schedule_unchanged

    with store._write() as db:
        rows=list(db.execute("""SELECT a.task_id,a.position,i.title FROM ai_registration_auto_tasks a
            JOIN ai_registration_policy p ON p.request_id=a.request_id
            JOIN ai_registration_items i ON i.request_id=a.request_id AND i.position=a.position
            WHERE p.undone_utc IS NULL AND a.request_id=? AND a.task_id IS NOT NULL""",(source,)))
        def kept(table, columns, position):
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                return None
            return db.execute(f"SELECT {columns} FROM {table} WHERE request_id=? AND position=?",(source,position)).fetchone()

        for row in rows:
            ident=row[0]
            # Automatic registration sets the completion question and the verified time, condition and category.
            details=kept("ai_registration_deadline_details","due_time,condition",row[1])
            category=kept("ai_registration_categories","category",row[1])
            expected=(details[0] if details else None, (details[1] if details else None) or "", category[0] if category else "")
            valid=db.execute("""SELECT 1 FROM tasks t JOIN ai_registration_auto_tasks a ON a.task_id=t.id
              JOIN ai_registration_items i ON i.request_id=a.request_id AND i.position=a.position
              LEFT JOIN task_deadlines d ON d.task_id=t.id WHERE t.id=? AND t.title=i.title AND d.due_date IS i.due_date
              AND t.created_at=a.created_utc AND t.completed_at IS NULL AND t.reminder_at IS NULL AND t.scheduled_utc IS NULL
              AND (SELECT count(*) FROM ai_task_sources WHERE task_id=t.id)=1
              AND EXISTS(SELECT 1 FROM ai_task_sources s WHERE s.task_id=t.id AND s.request_id=a.request_id)
              AND (SELECT MAX(h.id) FROM task_history h WHERE h.task_id=t.id)=
                  (SELECT MAX(h.id) FROM task_history h WHERE h.task_id=t.id AND h.event='등록')
              AND NOT EXISTS(SELECT 1 FROM task_board WHERE task_id=t.id AND NOT (
                  state='할 일' AND category=? AND category<>'' AND recheck_date IS NULL AND waiting_prior_state IS NULL))
              AND NOT EXISTS(SELECT 1 FROM task_archive WHERE task_id=t.id)
              AND NOT EXISTS(SELECT 1 FROM task_plan WHERE anchor_task=t.id OR (task_id=t.id AND NOT (
                  internal_due IS NULL AND due_time IS ? AND condition=? AND completion_check=?
                  AND priority=0 AND lead_days=0 AND anchor_task IS NULL AND anchor_event IS NULL)))
              AND NOT EXISTS(SELECT 1 FROM recurrence_occurrences WHERE task_id=t.id)
              AND NOT EXISTS(SELECT 1 FROM notification_snoozes WHERE task_id=t.id)
              AND NOT EXISTS(SELECT 1 FROM missed_reminders WHERE task_id=t.id)""",
                 (ident, expected[2], expected[0], expected[1], completion_question(row["title"]))).fetchone()
            if not valid or not auto_schedule_unchanged(db, ident, source, row[1]):
                raise ValueError("등록 뒤 변경된 업무가 있어 일괄 취소할 수 없습니다.")
        for row in rows:
            ident=row[0]
            db.execute("UPDATE ai_registration_items SET approved=0 WHERE request_id=? AND position=?",(source,row[1]))
            db.execute("UPDATE ai_registration_auto_tasks SET task_id=NULL WHERE task_id=?",(ident,))
            db.execute("DELETE FROM ai_task_sources WHERE task_id=?",(ident,))
            db.execute("DELETE FROM task_deadlines WHERE task_id=?",(ident,))
            db.execute("DELETE FROM tasks WHERE id=?",(ident,))
            # Cancelling an automatic registration means the task was never registered: no record of it stays.
            db.execute("DELETE FROM task_history WHERE task_id=?",(ident,))
        if rows:
            db.execute("UPDATE ai_registration_requests SET state='ready' WHERE id=?",(source,))
            db.execute("UPDATE ai_registration_policy SET undone_utc=? WHERE request_id=?",(_utc_now(),source))
        return len(rows)


def calendar_entries(store, planning, year, tasks, current_day, *, preview_month=None, span=None):
    """Keep actual deadlines distinct from local planning dates and forecasts.

    `span` is the (first, last) day the calendar draws; recurrence previews and forecasts cover all of it,
    so a day shown in two months or weeks carries the same chips in both.
    """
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
    academic = defaultdict(list)
    for name, value in store._connection.execute("SELECT name,day FROM academic_events ORDER BY day"):
        academic[name].append(date.fromisoformat(value))
        add(value, name, "학사")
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
        explicit_anchors = {task_id: (event_day, frozen) for task_id, event_day, frozen in store._connection.execute("""
            SELECT a.task_id,e.day,a.frozen_preparation FROM task_academic_anchors a
            JOIN academic_event_ids e ON e.id=a.event_id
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
