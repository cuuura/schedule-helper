"""Local task details, document identity and creation-only review policy."""
from datetime import date, time
import re
import unicodedata

from .desktop_store import _utc_now

DATE_TOKEN = re.compile(r"(?<!\d)(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?(?!\d)")


def task_plan(store, task_id):
    row = store._connection.execute("SELECT * FROM task_plan WHERE task_id=?",(task_id,)).fetchone()
    return dict(row) if row else {}


def iso_day(value):
    return date.fromisoformat(value).isoformat() if value else None


def save_details(store,original,title,due,details,category,recheck=None,reminder=None,status=None):
    title=title.strip()
    if not title or len(title)>200 or len(category)>100 or any(ord(c)<32 for c in title):
        raise ValueError("업무명과 분류 길이를 확인하세요.")
    due=iso_day(due)
    internal=iso_day(details.get("internal_due"))
    cutoff=details.get("due_time")
    if cutoff:
        cutoff=time.fromisoformat(cutoff).strftime("%H:%M")
        if not due:
            raise ValueError("마감 시각과 함께 마감 날짜를 지정하세요.")
    task_id=original["id"]
    with store._write() as db:
        actual=next((t for t in store.tasks() if t["id"]==task_id),None)
        if actual != original:
            raise ValueError("업무가 변경되었습니다. 상세 화면을 다시 여세요.")
        db.execute("UPDATE tasks SET title=?,reminder_at=?,scheduled_utc=CASE WHEN reminder_at IS ? THEN scheduled_utc ELSE NULL END WHERE id=?",
                   (title,reminder,reminder,task_id))
        if due:
            db.execute("INSERT OR REPLACE INTO task_deadlines VALUES(?,?)",(task_id,due))
        else:
            db.execute("DELETE FROM task_deadlines WHERE task_id=?",(task_id,))
        if status and status != original["status"]:
            if status == "끝남":
                db.execute("UPDATE tasks SET completed_at=? WHERE id=?",(_utc_now(),task_id))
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
        db.execute("UPDATE task_board SET category=?,recheck_date=? WHERE task_id=?",(category,
                   iso_day(recheck) if (status or original["status"])=="기다리는 중" else None,task_id))
        db.execute("""INSERT OR REPLACE INTO task_plan(task_id,internal_due,due_time,condition,completion_check,priority,
                    lead_days,anchor_task,anchor_event) VALUES(?,?,?,?,?,?,?,?,?)""",
                   (task_id,internal,cutoff,details["condition"][:500],details["completion_check"][:500],
                    details["priority"],details["lead_days"],details.get("anchor_task"),details.get("anchor_event")))
        event = (f"마감 {original['due'] or '없음'} → {due or '없음'} · 사용자 지정"
                 if original["due"] != due else "업무 상세 변경")
        db.execute("INSERT INTO task_history(task_id,title,event,at_utc) VALUES(?,?,?,?)",
                   (task_id,title,event,_utc_now()))


def confirm_key(store, source, number, sender, issued):
    def normalize(text):
        return "".join(unicodedata.normalize("NFKC",text).upper().split())
    number,sender=normalize(number),normalize(sender)
    if not number or not sender or max(len(number),len(sender))>160 or not issued:
        raise ValueError("공문번호, 발신처, 시행일을 모두 확인하세요.")
    with store._write() as db:
        if not db.execute("SELECT 1 FROM ai_registration_requests WHERE id=? AND state IN ('pending','ready')",(source,)).fetchone():
            raise ValueError("이미 처리한 자료입니다.")
        db.execute("INSERT OR REPLACE INTO source_document_keys VALUES(?,?,?,?)",(source,number,sender,iso_day(issued)))


def matches(store,source):
    return [dict(r) for r in store._connection.execute("""SELECT DISTINCT t.id,t.title FROM source_document_keys a
        JOIN source_document_keys b USING(number,sender,issued) JOIN ai_task_sources s ON s.request_id=b.request_id
        JOIN tasks t ON t.id=s.task_id WHERE a.request_id=? AND b.request_id<>a.request_id
        AND NOT EXISTS(SELECT 1 FROM task_archive x WHERE x.task_id=t.id)""",(source,))]


def link_source(store, source, task, position):
    with store._write() as db:
        if not db.execute("SELECT 1 FROM ai_registration_requests WHERE id=? AND state IN ('ready','pending')",(source,)).fetchone():
            raise ValueError("이미 처리한 자료입니다.")
        if not any(t["id"]==task for t in store.tasks()):
            raise ValueError("업무가 변경되었습니다.")
        items=store._proposals(db,source)
        if items and (type(position) is not int or position<0 or position>=len(items) or items[position]["approved"]):
            raise ValueError("연결할 미등록 제안을 선택하세요.")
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
    with store._write() as db:
        row=db.execute("""SELECT p.mode,r.input FROM ai_registration_policy p JOIN ai_registration_requests r
            ON r.id=p.request_id WHERE r.id=? AND r.state='ready' AND p.applied_utc IS NULL""",(source,)).fetchone()
        if not row: return 0
        db.execute("UPDATE ai_registration_policy SET applied_utc=? WHERE request_id=?",(_utc_now(),source))
        if matches(store,source) or db.execute("SELECT 1 FROM ai_document_suggestions WHERE request_id=?",(source,)).fetchone():
            return 0
        text=row["input"]+"\n"+"\n".join(r[0] for r in db.execute(
            "SELECT extracted_text FROM ai_registration_documents WHERE request_id=? AND status='extracted'",(source,)))
        added=0
        for p in store._proposals(db,source):
            if p["approved"] or p.get("details_need_review") or p.get("category") or not grounded(text,p,row["mode"]): continue
            task=store._insert_task(db,p["title"],p["due_date"])
            db.execute("INSERT INTO ai_task_sources(task_id,request_id) VALUES(?,?)",(task,source))
            db.execute("""INSERT INTO ai_registration_auto_tasks(request_id,position,task_id,created_utc)
                SELECT ?,?,id,created_at FROM tasks WHERE id=?""",(source,p["position"],task))
            store._mark_approved(db,source,p["position"])
            added+=1
        if added: store._finish_source(db,source)
        return added


def resume_analyses(store):
    """Replay committed local responses before opening the desktop."""
    replayed = store.replay_pending_receipts()
    for record in store.sources():
        if record["state"] == "ready":
            apply_auto(store, record["id"])
    return replayed


def undo_auto(store, source):
    with store._write() as db:
        rows=list(db.execute("""SELECT a.task_id,a.position FROM ai_registration_auto_tasks a JOIN ai_registration_policy p
            ON p.request_id=a.request_id WHERE p.undone_utc IS NULL AND a.request_id=? AND a.task_id IS NOT NULL""",(source,)))
        for row in rows:
            ident=row[0]
            valid=db.execute("""SELECT 1 FROM tasks t JOIN ai_registration_auto_tasks a ON a.task_id=t.id
              JOIN ai_registration_items i ON i.request_id=a.request_id AND i.position=a.position
              LEFT JOIN task_deadlines d ON d.task_id=t.id WHERE t.id=? AND t.title=i.title AND d.due_date IS i.due_date
              AND t.created_at=a.created_utc AND t.completed_at IS NULL AND t.reminder_at IS NULL AND t.scheduled_utc IS NULL
              AND (SELECT count(*) FROM ai_task_sources WHERE task_id=t.id)=1
              AND EXISTS(SELECT 1 FROM ai_task_sources s WHERE s.task_id=t.id AND s.request_id=a.request_id)
              AND (SELECT MAX(h.id) FROM task_history h WHERE h.task_id=t.id)=
                  (SELECT MAX(h.id) FROM task_history h WHERE h.task_id=t.id AND h.event='등록')
              AND NOT EXISTS(SELECT 1 FROM task_board WHERE task_id=t.id)
              AND NOT EXISTS(SELECT 1 FROM task_archive WHERE task_id=t.id)
              AND NOT EXISTS(SELECT 1 FROM task_plan WHERE task_id=t.id OR anchor_task=t.id)
              AND NOT EXISTS(SELECT 1 FROM recurrence_occurrences WHERE task_id=t.id)
              AND NOT EXISTS(SELECT 1 FROM notification_snoozes WHERE task_id=t.id)
              AND NOT EXISTS(SELECT 1 FROM missed_reminders WHERE task_id=t.id)""",(ident,)).fetchone()
            if not valid: raise ValueError("등록 뒤 변경된 업무가 있어 일괄 취소할 수 없습니다.")
        for row in rows:
            ident=row[0]
            db.execute("UPDATE ai_registration_items SET approved=0 WHERE request_id=? AND position=?",(source,row[1]))
            db.execute("UPDATE ai_registration_auto_tasks SET task_id=NULL WHERE task_id=?",(ident,))
            db.execute("DELETE FROM ai_task_sources WHERE task_id=?",(ident,))
            db.execute("DELETE FROM task_deadlines WHERE task_id=?",(ident,))
            db.execute("DELETE FROM tasks WHERE id=?",(ident,))
        if rows:
            db.execute("UPDATE ai_registration_requests SET state='ready' WHERE id=?",(source,))
            db.execute("UPDATE ai_registration_policy SET undone_utc=? WHERE request_id=?",(_utc_now(),source))
        return len(rows)


def calendar_entries(store, planning, year, tasks, current_day):
    """Keep actual deadlines distinct from local planning dates and forecasts."""
    from collections import defaultdict
    from .desktop_timing import read_workday_calendar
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
        add(task["recheck_date"], task["title"], "재확인", task["id"])
    for row in store._connection.execute("SELECT * FROM task_plan"):
        ident = row["task_id"]
        if ident not in by_id:
            continue
        task = by_id[ident]
        add(row["internal_due"], task["title"], "내부 취합", ident)
        if not (row["lead_days"] or row["anchor_task"] or row["anchor_event"]):
            continue
        anchor = iso_day(deadlines.get(row["anchor_task"] or ident))
        basis = date.fromisoformat(anchor) if anchor else current_day
        if row["anchor_event"]:
            available = academic.get(row["anchor_event"], [])
            anchor = min(available, key=lambda day: abs(day-basis)).isoformat() if available else None
        if anchor:
            try:
                start = calendar.subtract_workdays(date.fromisoformat(anchor), row["lead_days"])
            except OverflowError:
                continue
            add(start, task["title"], "권장 착수", ident)
    for item in planning.annual_candidates(year):
        if item["state"] == "확인 대기":
            add(item["preparation"], item["title"], "예상")
    return result
