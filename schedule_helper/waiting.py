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
