"""Opt-in reminders for briefing and reference events. These never create tasks."""
from datetime import date
from .desktop_timing import KST, NotificationPreferences
from .waiting import recheck_clock


def _exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_reminders'").fetchone()


def set_notice(store, kind, title, day, clock):
    if kind not in ("브리핑", "학사"):
        raise ValueError("알림 대상을 확인하세요.")
    clock = recheck_clock(clock)
    if kind == "학사":
        if not title or not day or date.fromisoformat(day).isoformat() != day:
            raise ValueError("학사 일정을 선택하세요.")
    else:
        title, day = "", ""
    with store._write() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS reference_reminders(
            kind TEXT NOT NULL,title TEXT NOT NULL,day TEXT NOT NULL,clock TEXT NOT NULL,
            last_day TEXT, PRIMARY KEY(kind,title,day))""")
        if clock:
            if kind == "학사" and not db.execute("SELECT 1 FROM academic_events WHERE name=? AND day=?",(title,day)).fetchone():
                raise ValueError("학사 일정이 변경되었습니다.")
            db.execute("""INSERT INTO reference_reminders(kind,title,day,clock) VALUES (?,?,?,?)
                ON CONFLICT(kind,title,day) DO UPDATE SET clock=excluded.clock""", (kind,title,day,clock))
        else:
            db.execute("DELETE FROM reference_reminders WHERE kind=? AND title=? AND day=?", (kind,title,day))


def notice_clock(store, kind, title="", day=""):
    db = store._connection
    if _exists(db):
        row = db.execute("SELECT clock FROM reference_reminders WHERE kind=? AND title=? AND day=?", (kind,title,day)).fetchone()
        if row:
            return row[0]
    return None


def claim_notices(store, now):
    local = now.astimezone(KST)
    if not _exists(store._connection) or NotificationPreferences(store).quiet_at(local):
        return []
    from .desktop_timing import read_workday_calendar

    day, clock = local.date().isoformat(), local.strftime("%H:%M")
    briefing = "" if read_workday_calendar(store).working(local.date()) else "kind<>'브리핑' AND "  # the briefing is for workdays
    with store._write() as db:
        rows = db.execute(f"""SELECT kind,title,day FROM reference_reminders r WHERE {briefing}clock<=?
            AND (last_day IS NULL OR last_day<>?) AND (kind='브리핑' OR
            (day=? AND EXISTS(SELECT 1 FROM academic_events e WHERE e.name=r.title AND e.day=r.day)))
            ORDER BY kind,title""", (clock,day,day)).fetchall()
        db.executemany("UPDATE reference_reminders SET last_day=? WHERE kind=? AND title=? AND day=?",
                       [(day,*row) for row in rows])
    return [tuple(row) for row in rows]


def academic_choices(rows, today):
    """(label, name, day) choices for the academic reminder list: upcoming first by date, past events last.
    A row is (name, first day) or (name, first day, end day); a period is listed as 'first~end'. The reminder is for the first day."""
    ordered = sorted(((row[0], row[1], row[2] if len(row) > 2 else None) for row in rows), key=lambda row: (row[1], row[0]))
    span = lambda day, end: f"{day}~{end}" if end else day  # noqa: E731
    upcoming = [row for row in ordered if row[1] >= today.isoformat()]
    past = [row for row in ordered if row[1] < today.isoformat()]
    return ([(f"{span(day, end)} · {name}", name, day) for name, day, end in upcoming]
            + [(f"지난 일정 · {span(day, end)} · {name}", name, day) for name, day, end in reversed(past)])


def toast_text(notices, today, counts=None):
    """Tray message for claimed notices: the briefing with its counts, a reference event with its day."""
    from .display_text import day_label

    parts = []
    for kind, name, day in notices:
        if kind == "브리핑" or not name:
            counts = counts or {}
            extra = [f"{label} {counts[key]}" for key, label in (("overdue", "마감 초과"), ("today", "오늘 마감")) if counts.get(key)]
            parts.append(" · ".join(["오늘 브리핑", *extra]))
        else:
            when = "오늘" if day == today.isoformat() else day_label(day, today)
            parts.append(f"{when} · {name}")
    return " · ".join(parts)


def edit_notices(window):
    from PySide6.QtCore import QTime
    from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QTimeEdit

    dialog = QDialog(window)
    dialog.setWindowTitle("브리핑·학사 일정 알림")
    form = QFormLayout(dialog)
    subject = QComboBox()
    subject.addItem("매일 브리핑 확인", ("브리핑", "", ""))
    from .desktop import today

    from .academic_events import AcademicEvents

    rows = [(event["title"], event["start"], event["end"]) for event in AcademicEvents(window.store).events()]
    for label, title, day in academic_choices(rows, today()):
        subject.addItem(label, ("학사",title,day))
    enabled = QCheckBox("선택한 항목 알림 사용")
    clock = QTimeEdit()
    clock.setDisplayFormat("HH:mm")
    def load():
        value = notice_clock(window.store, *subject.currentData())
        enabled.setChecked(value is not None)
        clock.setTime(QTime.fromString(value or "09:00", "HH:mm"))
        clock.setEnabled(bool(value))
    enabled.toggled.connect(clock.setEnabled)
    subject.currentIndexChanged.connect(load)
    load()
    form.addRow("알림 대상", subject)
    form.addRow(enabled)
    form.addRow("알림 시각", clock)
    buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec():
        set_notice(window.store, *subject.currentData(), clock.time().toString("HH:mm") if enabled.isChecked() else None)
