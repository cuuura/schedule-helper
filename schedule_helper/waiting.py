"""Optional recheck times attached to the current waiting task revision."""

import re
from datetime import date, datetime, time


_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def recheck_clock(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise ValueError("재확인 시각을 HH:MM 형식(한국 시각)으로 입력하세요.")
    return value


def recheck_text(day: str | None, clock: str | None) -> str:
    return " ".join(filter(None, (day, clock))) if day else ""


def recheck_moment(day: str, clock: str | None, zone) -> datetime:
    return datetime.combine(date.fromisoformat(day), time.fromisoformat(clock) if clock else time.min, zone)


def _has_times(db) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='waiting_recheck_times'").fetchone() is not None


def waiting_join(db):
    if not _has_times(db):
        return "NULL", ""
    return ("w.local_time", "LEFT JOIN waiting_recheck_times w ON w.task_id=b.task_id "
            "AND w.revision=b.waiting_revision AND b.state='기다리는 중' AND b.recheck_date IS NOT NULL")


def set_recheck_clock(db, task_id: int, clock: str | None) -> None:
    if clock is None:
        if _has_times(db):
            db.execute("DELETE FROM waiting_recheck_times WHERE task_id=?", (task_id,))
        return
    db.execute("""
        CREATE TABLE IF NOT EXISTS waiting_recheck_times (
            task_id INTEGER PRIMARY KEY REFERENCES task_board(task_id) ON DELETE CASCADE,
            revision TEXT NOT NULL CHECK(length(revision)=32 AND revision NOT GLOB '*[^0-9A-F]*'),
            local_time TEXT NOT NULL CHECK(local_time GLOB '[0-2][0-9]:[0-5][0-9]' AND local_time < '24:00'),
            archived INTEGER NOT NULL CHECK(archived IN (0,1))
        )
        """)
    # Archiving changes the review revision, while the scheduled date and clock stay together.
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS sync_waiting_recheck_time
        AFTER UPDATE OF state,recheck_date,waiting_revision ON task_board
        WHEN OLD.state IS NOT NEW.state OR OLD.recheck_date IS NOT NEW.recheck_date
            OR OLD.waiting_revision IS NOT NEW.waiting_revision
        BEGIN
            UPDATE waiting_recheck_times SET revision=NEW.waiting_revision,
                archived=EXISTS(SELECT 1 FROM task_archive WHERE task_id=NEW.task_id)
            WHERE task_id=NEW.task_id AND OLD.state IS NEW.state AND OLD.recheck_date IS NEW.recheck_date
                AND archived<>EXISTS(SELECT 1 FROM task_archive WHERE task_id=NEW.task_id);
            DELETE FROM waiting_recheck_times WHERE task_id=NEW.task_id AND (
                OLD.state IS NOT NEW.state OR OLD.recheck_date IS NOT NEW.recheck_date OR revision IS NOT NEW.waiting_revision
            );
        END
        """)
    db.execute("""
        INSERT INTO waiting_recheck_times(task_id,revision,local_time,archived)
        SELECT task_id,waiting_revision,?,EXISTS(SELECT 1 FROM task_archive a WHERE a.task_id=task_board.task_id) FROM task_board
        WHERE task_id=? AND state='기다리는 중' AND recheck_date IS NOT NULL
        ON CONFLICT(task_id) DO UPDATE SET revision=excluded.revision,local_time=excluded.local_time,archived=excluded.archived
        """, (recheck_clock(clock), task_id))


WAIT_MODES = ("회신·결재 대기 (재확인)", "지정 시각까지 대기 (자동 복귀)")  # index 1 = auto-return


def auto_return_enabled(db, task_id) -> bool:
    """True when the task currently waits in auto-return mode (row keyed to its waiting revision)."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='waiting_auto_returns'").fetchone():
        return False
    return db.execute("""SELECT 1 FROM waiting_auto_returns a JOIN task_board b ON b.task_id=a.task_id
        AND a.revision=b.waiting_revision WHERE a.task_id=? AND b.state='기다리는 중'""", (task_id,)).fetchone() is not None


def set_auto_return(db, task_id, enabled):
    if not enabled and not db.execute("SELECT 1 FROM sqlite_master WHERE name='waiting_auto_returns'").fetchone():
        return
    db.execute("""CREATE TABLE IF NOT EXISTS waiting_auto_returns(
        task_id INTEGER PRIMARY KEY REFERENCES task_board(task_id) ON DELETE CASCADE, revision TEXT NOT NULL)""")
    db.execute("DELETE FROM waiting_auto_returns WHERE task_id=?", (task_id,))
    if enabled:
        db.execute("INSERT INTO waiting_auto_returns SELECT task_id,waiting_revision FROM task_board WHERE task_id=?",
                   (task_id,))


def wake_timed_tasks(db, now):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='waiting_auto_returns'").fetchone():
        return
    clock, joins = waiting_join(db)
    rows = db.execute(f"""SELECT b.task_id,t.title,b.waiting_prior_state FROM waiting_auto_returns a
        JOIN task_board b ON a.task_id=b.task_id AND a.revision=b.waiting_revision
        JOIN tasks t ON t.id=b.task_id {joins}
        WHERE t.completed_at IS NULL AND b.state='기다리는 중'
        AND NOT EXISTS(SELECT 1 FROM task_archive ar WHERE ar.task_id=b.task_id)
        AND b.recheck_date || ' ' || COALESCE({clock},'00:00')<=?""", (now.strftime("%Y-%m-%d %H:%M"),)).fetchall()
    for ident, title, prior in rows:
        db.execute("UPDATE task_board SET state=?,recheck_date=NULL,waiting_revision=NULL,waiting_prior_state=NULL WHERE task_id=?",
                   (prior or "할 일", ident))
        db.execute("DELETE FROM waiting_auto_returns WHERE task_id=?", (ident,))
        db.execute("""INSERT INTO task_history(task_id,title,event,at_utc)
                   VALUES(?,?,'지정 시각에 대기에서 복귀',strftime('%Y-%m-%dT%H:%M:%fZ','now'))""", (ident,title))


def sync_auto_return(db, task_id):
    """Keep the auto-return row on the task's current waiting revision after archive or restore."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='waiting_auto_returns'").fetchone():
        db.execute("""UPDATE waiting_auto_returns SET revision=(SELECT waiting_revision FROM task_board WHERE task_id=?)
            WHERE task_id=? AND EXISTS(SELECT 1 FROM task_board WHERE task_id=? AND state='기다리는 중'
                AND waiting_revision IS NOT NULL)""", (task_id, task_id, task_id))


def close_waiting(db, task_id):
    """A completed task no longer waits: clear the recheck date, clock and auto return kept on its board row."""
    row = db.execute("SELECT state,waiting_prior_state FROM task_board WHERE task_id=?", (task_id,)).fetchone()
    if row is None or row[0] != "기다리는 중":
        return
    db.execute("""UPDATE task_board SET state=?,recheck_date=NULL,waiting_prior_state=NULL,waiting_revision=NULL
        WHERE task_id=?""", (row[1] or "할 일", task_id))
    set_auto_return(db, task_id, False)
    set_recheck_clock(db, task_id, None)


def parse_recheck(day_text, clock_text=""):
    """Validate a typed recheck date and optional clock; Korean messages, returns (date, clock or None)."""
    day_text, clock_text = (day_text or "").strip(), (clock_text or "").strip()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day_text):
            raise ValueError
        day = date.fromisoformat(day_text)
    except ValueError:
        raise ValueError("재확인 날짜는 YYYY-MM-DD로 입력하세요. 예: 2026-12-10") from None
    return day, recheck_clock(clock_text or None)
