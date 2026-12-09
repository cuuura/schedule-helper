"""Date evidence and four-level importance alongside the legacy task schema."""

from datetime import date

from .task_recommendations import select_task_schedule


IMPORTANCE_LABELS = ("일반", "중요", "매우 중요", "낮음")
DEADLINE_LABELS = {"document": "원문 명시", "user": "사용자 지정", "recurrence": "반복 규칙", "legacy": "출처 미확인"}
_DEADLINE_SCHEMA = """CREATE TABLE IF NOT EXISTS task_deadline_data (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    source_kind TEXT CHECK(source_kind IN ('document','user','recurrence')),
    raw_expression TEXT CHECK(length(raw_expression)<=300),
    source_id INTEGER REFERENCES ai_registration_requests(id), source_position INTEGER,
    estimated_due TEXT, estimate_status TEXT CHECK(estimate_status IN ('inferred','unverified','unreadable')),
    CHECK((estimated_due IS NOT NULL) = COALESCE(estimate_status IN ('inferred','unverified'),0)),
    CHECK(source_position IS NULL OR (source_id IS NOT NULL AND source_position>=0))
)"""
_IMPORTANCE_SCHEMA = """CREATE TABLE IF NOT EXISTS task_importance (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    level INTEGER NOT NULL CHECK(level BETWEEN 0 AND 3)
)"""
_MEMO_SCHEMA = """CREATE TABLE IF NOT EXISTS task_memo (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    memo TEXT NOT NULL CHECK(length(memo) BETWEEN 1 AND 2000)
)"""
MEMO_LIMIT = 2000


def has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def task_semantics_query(db):
    deadline = has_table(db, "task_deadline_data")
    importance = has_table(db, "task_importance")
    memo = has_table(db, "task_memo")
    links = has_table(db, "task_links")
    schedule, schedule_join = select_task_schedule(db)
    joins = (
        (" LEFT JOIN task_deadline_data dd ON dd.task_id=t.id" if deadline else "") +
        (" LEFT JOIN task_importance tii ON tii.task_id=t.id" if importance else "") +
        (" LEFT JOIN task_memo tm ON tm.task_id=t.id" if memo else "") +
        (" LEFT JOIN task_links tl ON tl.task_id=t.id" if links else "") + schedule_join
    )
    rule = "EXISTS(SELECT 1 FROM recurrence_occurrences ro WHERE ro.task_id=t.id)"
    if has_table(db, "recurrence_slots"):
        rule = f"({rule} OR EXISTS(SELECT 1 FROM recurrence_slots rs WHERE rs.task_id=t.id))"
    legacy = f"CASE WHEN d.due_date IS NULL THEN NULL WHEN {rule} THEN 'recurrence' ELSE 'legacy' END"
    source = f"COALESCE(dd.source_kind,{legacy})" if deadline else legacy
    importance_value = "COALESCE(tii.level,p.priority,0)" if importance else "COALESCE(p.priority,0)"
    precision = ("CASE WHEN tr.period_start IS NOT NULL AND tr.period_end IS NOT NULL THEN 'period' ELSE 'undetermined' END"
                 if schedule_join else "'undetermined'")
    fields = (f"{source} AS deadline_source, {importance_value} AS importance, {'tm.memo' if memo else 'NULL'} AS memo, "
              f"{'tl.links' if links else 'NULL'} AS links_json, "
              f"CASE WHEN d.due_date IS NULL THEN {precision} WHEN p.due_time IS NULL THEN 'date' ELSE 'datetime' END AS deadline_precision, " +
              ("dd.raw_expression AS deadline_raw,dd.estimated_due,dd.estimate_status" if deadline else
               "NULL AS deadline_raw,NULL AS estimated_due,NULL AS estimate_status") + f",{schedule}")
    return fields, joins, importance_value


def save_importance(db, task_id, level):
    if type(level) is not int or level not in range(4):
        raise ValueError("일반·중요·매우 중요·낮음 중에서 선택하세요.")
    if level == 3:
        db.execute(_IMPORTANCE_SCHEMA)
        db.execute("INSERT INTO task_importance VALUES (?,?) ON CONFLICT(task_id) DO UPDATE SET level=excluded.level",
                   (task_id, level))
    elif has_table(db, "task_importance"):
        db.execute("DELETE FROM task_importance WHERE task_id=?", (task_id,))


def clean_memo(value):
    """The memo as stored: line ends normalised, outer blank space dropped; '' when empty."""
    if value is None:
        return ""
    if not isinstance(value, str) or "\0" in value:
        raise ValueError("메모를 확인하세요.")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > MEMO_LIMIT:
        raise ValueError(f"메모는 {MEMO_LIMIT:,}자까지 입력할 수 있습니다. (현재 {len(text):,}자)")
    return text


def save_memo(db, task_id, memo):
    text = clean_memo(memo)
    if text:
        db.execute(_MEMO_SCHEMA)
        db.execute("INSERT INTO task_memo VALUES (?,?) ON CONFLICT(task_id) DO UPDATE SET memo=excluded.memo",
                   (task_id, text))
    elif has_table(db, "task_memo"):
        db.execute("DELETE FROM task_memo WHERE task_id=?", (task_id,))


def save_deadline(db, task_id, origin=None, *, expression=None, source_id=None, position=None,
                  estimate=None, estimate_status=None, retain_estimate=False):
    present = has_table(db, "task_deadline_data")
    if retain_estimate and present:
        old = db.execute("SELECT * FROM task_deadline_data WHERE task_id=?", (task_id,)).fetchone()
        if old and old["estimate_status"]:
            estimate, estimate_status = old["estimated_due"], old["estimate_status"]
            expression, source_id, position = old["raw_expression"], old["source_id"], old["source_position"]
    if origin is None and estimate_status is None:
        if present:
            db.execute("DELETE FROM task_deadline_data WHERE task_id=?", (task_id,))
        return
    if estimate is not None and date.fromisoformat(estimate).isoformat() != estimate:
        raise ValueError("추정 마감 날짜를 확인하세요.")
    if not present:
        db.execute(_DEADLINE_SCHEMA)
        db.execute("""CREATE TRIGGER IF NOT EXISTS discard_task_deadline_quote AFTER INSERT ON ai_deleted_sources
            BEGIN UPDATE task_deadline_data SET raw_expression=NULL,source_id=NULL,source_position=NULL
            WHERE source_id=NEW.request_id; END""")
    db.execute("""INSERT INTO task_deadline_data(task_id,source_kind,raw_expression,source_id,source_position,estimated_due,estimate_status)
        VALUES (?,?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET source_kind=excluded.source_kind,
            raw_expression=excluded.raw_expression,source_id=excluded.source_id,source_position=excluded.source_position,
            estimated_due=excluded.estimated_due,estimate_status=excluded.estimate_status""",
        (task_id, origin, expression, source_id, position, estimate, estimate_status))


def proposal_deadline(db, task_id, source_id, item, actual, *, corrected=False, clock=None):
    candidate = item.get("due_date")
    evidence = item.get("date_evidence")
    status = item.get("date_status")
    weak_date = status == "inferred" or (status == "explicit" and not item.get("date_grounded"))
    classification = ("inferred" if status == "inferred" else "unverified") if weak_date else status if status == "unreadable" else None
    grounded = status == "explicit" and item.get("date_grounded") and (clock is None or item.get("time_grounded"))
    origin = ("document" if grounded and not corrected else "user") if actual else None
    save_deadline(db, task_id, origin, expression=evidence, source_id=source_id, position=item.get("position"),
                  estimate=candidate if weak_date else None, estimate_status=classification)


def inferred_label(task):
    """"추론한 날짜(근거: …)" for a deadline the app calculated from a relative expression, else None."""
    day = task.get("due", task.get("due_date"))
    if (task.get("estimate_status") == "inferred" and day and task.get("estimated_due") == day[:10]):
        raw = task.get("deadline_raw")
        return f"추론한 날짜(근거: {raw})" if raw else "추론한 날짜"
    return None


def deadline_note(task, today=None, overdue=""):
    """Read-only deadline line; with `today` dates use the shared 7.2 format, otherwise ISO.

    `overdue` is the shared label (`마감 초과 · 근무 종료 지남`); the line then reads like the board card.
    """
    from .display_text import is_far, relative_day, schedule_date, schedule_with_relative, split_overdue

    day, clock = task.get("due", task.get("due_date")), task.get("due_time")
    if day:
        label = inferred_label(task) or DEADLINE_LABELS.get(task.get("deadline_source"))
        if task.get("deadline_source") == "user" and not inferred_label(task):
            label = None  # the user's own date needs no label on a list line (shown in the detail view)
        clock = clock or (day[11:16] if len(day) > 10 else None)
        if overdue and today:
            head, reason = split_overdue(overdue)
            relative = "" if is_far(day[:10], today) else relative_day(day[:10], today)
            shown = " · ".join(filter(None, (head, schedule_date(day[:10], today, clock), relative, reason)))
        else:
            shown = schedule_with_relative(day[:10], today, clock) if today else (f"{day} {clock}" if clock else day)
        return " · ".join(part for part in (shown, label) if part)
    if task.get("period_start") and today:
        return "기간 " + period_text(task["period_start"], task.get("period_end") or task["period_start"], today)
    if task.get("estimated_due"):
        return f"추정 {schedule_with_relative(task['estimated_due'], today) if today else task['estimated_due']}"
    if task.get("estimate_status") == "unreadable":
        return "기한 판독 불가"
    return "기한 미정"


def period_text(start, end, today):
    from .display_text import schedule_date

    first = schedule_date(start, today)
    return first if end == start else f"{first} ~ {schedule_date(end, today)}"


def board_order(tasks, overdue_ids, today):
    """Urgency order for a board lane: overdue, then by deadline (today, tomorrow, later), then no deadline."""
    def key(task):
        due = task.get("due")
        late = task["id"] in overdue_ids
        return (0 if late else 1 if due else 2, due or "", task.get("due_time") or "23:59", task["id"])
    return sorted(tasks, key=key)
