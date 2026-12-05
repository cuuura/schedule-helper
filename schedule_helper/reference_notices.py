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
    day, clock = local.date().isoformat(), local.strftime("%H:%M")
    with store._write() as db:
        rows = db.execute("""SELECT kind,title,day FROM reference_reminders r WHERE clock<=?
            AND (last_day IS NULL OR last_day<>?) AND (kind='브리핑' OR
            (day=? AND EXISTS(SELECT 1 FROM academic_events e WHERE e.name=r.title AND e.day=r.day)))
            ORDER BY kind,title""", (clock,day,day)).fetchall()
        db.executemany("UPDATE reference_reminders SET last_day=? WHERE kind=? AND title=? AND day=?",
                       [(day,*row) for row in rows])
    return [tuple(row) for row in rows]


def edit_notices(window):
    from PySide6.QtCore import QTime
    from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QTimeEdit

    dialog = QDialog(window)
    dialog.setWindowTitle("브리핑·학사 일정 알림")
    form = QFormLayout(dialog)
    subject = QComboBox()
    subject.addItem("매일 브리핑 확인", ("브리핑", "", ""))
    for title, day in window.store._connection.execute("SELECT name,day FROM academic_events ORDER BY day,name"):
        subject.addItem(f"{day} · {title}", ("학사",title,day))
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
