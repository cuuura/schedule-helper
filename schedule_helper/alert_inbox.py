"""The 알림함: one durable list of the alerts a person may still want to act on.

The reminder engine keeps its own ledgers (`missed_reminders`, `notification_dispatch`, `notification_snoozes`) to
avoid sending the same alert twice. This table is the user-facing mirror of them: what was shown, what was missed,
what is postponed and what is done, with the text to show, so that a closed card or a Windows balloon is never lost.

Functions that take `db` (a sqlite3 connection) expect the caller to own the transaction (the reminder engine calls
them inside its write transaction); `AlertInbox` wraps them for the store when a user acts.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from .workspace_settings import TASK_NOTIFICATION_PREFIX, settings_table

UTC = timezone.utc
STATES = ("new", "seen", "snoozed", "done")
SOURCES = ("delivered", "missed", "unknown", "recheck", "overdue")
MISSED_SOURCES = ("missed", "recheck", "overdue")
RETENTION_DAYS = 30        # seen / done rows are dropped this long after they were created
OPEN_RETENTION_DAYS = 90   # new / snoozed rows are never kept longer than this
MAX_ROWS = 500
LEGACY_KEY = "alert_inbox_legacy_v1"
KIND_DUPLICATE = "duplicate"  # 동기화로 받은 업무가 이미 있는 업무와 제목·마감이 같을 때
KIND_LABELS = {KIND_DUPLICATE: "중복 의심"}  # 저장된 kind 중 보여 줄 글자가 따로 있는 것(나머지는 저장된 글자 그대로)

TABLE_SQL = (
    "CREATE TABLE alert_inbox (id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, kind TEXT NOT NULL, "
    "title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', intended_utc TEXT NOT NULL, created_utc TEXT NOT NULL, "
    "state TEXT NOT NULL DEFAULT 'new' CHECK(state IN ('new','seen','snoozed','done')), snooze_until_utc TEXT, "
    "source TEXT NOT NULL CHECK(source IN ('delivered','missed','unknown','recheck','overdue')), "
    "UNIQUE(task_id,intended_utc,kind))"
)
INDEX_SQL = "CREATE INDEX alert_inbox_state ON alert_inbox(state,task_id)"


def stamp(moment: datetime) -> str:
    """The same seven-decimal UTC text the reminder tables use (strings compare in time order)."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds")[:-6] + "0Z"


def parse(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC) if value else None
    except (AttributeError, ValueError):
        return None


def _now(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(UTC)


def ensure(db) -> None:
    """Create the table on a database that did not go through the store's migration (old tools, tests)."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alert_inbox'").fetchone() is None:
        db.execute(TABLE_SQL.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS", 1))
        db.execute(INDEX_SQL.replace("CREATE INDEX", "CREATE INDEX IF NOT EXISTS", 1))


def add(db, task_id: int, kind: str, title: str, detail: str, intended_utc: str, source: str,
        *, now: datetime | None = None) -> None:
    """Record one alert. The same alert (task, time, kind) is one row: a later delivery upgrades a missed row's source
    but never moves a row the user already handled back to `new`."""
    try:
        db.execute(
            """INSERT INTO alert_inbox(task_id,kind,title,detail,intended_utc,created_utc,state,source)
               VALUES (?,?,?,?,?,?, 'new', ?)
               ON CONFLICT(task_id,intended_utc,kind) DO UPDATE SET source=excluded.source,
                   title=excluded.title, detail=CASE WHEN excluded.detail<>'' THEN excluded.detail ELSE detail END
               WHERE excluded.source IN ('delivered','unknown') AND alert_inbox.source IN ('missed','recheck','overdue')""",
            (task_id, kind, title, detail, intended_utc, stamp(_now(now)), source))
    except sqlite3.OperationalError:
        ensure(db)
        add(db, task_id, kind, title, detail, intended_utc, source, now=now)


def mark_unknown(db, dispatch_ids: Iterable[int] = (), *, attempting: bool = False) -> None:
    """The Windows alert behind these dispatch rows may not have been seen: show them as 표시 여부 미상."""
    clause = "d.id=?" if not attempting else "d.state='attempting'"
    rows = [(i,) for i in dispatch_ids] if not attempting else [()]
    try:
        for row in rows:
            db.execute(f"""UPDATE alert_inbox SET source='unknown' WHERE source='delivered' AND state<>'done' AND EXISTS (
                SELECT 1 FROM notification_dispatch d WHERE d.task_id=alert_inbox.task_id
                AND d.intended_utc=alert_inbox.intended_utc AND {clause})""", row)
    except sqlite3.OperationalError:
        pass


def snooze_task(db, task_id: int, until_utc: str) -> None:
    try:
        db.execute("UPDATE alert_inbox SET state='snoozed',snooze_until_utc=? WHERE task_id=? AND state IN ('new','seen')",
                   (until_utc, task_id))
    except sqlite3.OperationalError:
        pass


def wake_task(db, task_id: int) -> None:
    """A postponed alert is due again."""
    try:
        db.execute("UPDATE alert_inbox SET state='new',snooze_until_utc=NULL WHERE task_id=? AND state='snoozed'", (task_id,))
    except sqlite3.OperationalError:
        pass


def reconcile(db, now: datetime | None = None) -> None:
    """Bring rows in line with what happened to their task elsewhere: deleted -> gone; completed, archived or
    muted -> done; a postponement whose time has passed -> new again."""
    try:
        db.execute("DELETE FROM alert_inbox WHERE task_id NOT IN (SELECT id FROM tasks)")
        done = ["task_id IN (SELECT id FROM tasks WHERE completed_at IS NOT NULL)"]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_archive'").fetchone():
            done.append("task_id IN (SELECT task_id FROM task_archive)")
        table = settings_table(db)
        prefix = TASK_NOTIFICATION_PREFIX
        done.append(f"task_id IN (SELECT CAST(substr(key,{len(prefix) + 1}) AS INTEGER) FROM {table} "
                    f"WHERE key GLOB '{prefix}*' AND value='0')")
        db.execute(f"UPDATE alert_inbox SET state='done',snooze_until_utc=NULL WHERE state<>'done' AND ({' OR '.join(done)})")
        db.execute("""UPDATE alert_inbox SET state='new',snooze_until_utc=NULL WHERE state='snoozed'
                      AND snooze_until_utc<=? AND NOT EXISTS (SELECT 1 FROM notification_snoozes s
                      WHERE s.task_id=alert_inbox.task_id AND s.due_utc>?)""", (stamp(_now(now)),) * 2)
    except sqlite3.OperationalError:
        pass


def purge(db, now: datetime | None = None) -> int:
    """Retention: seen/done after 30 days, anything after 90, and at most 500 rows (oldest handled rows first)."""
    moment = _now(now)
    removed = 0
    try:
        removed += db.execute("DELETE FROM alert_inbox WHERE state IN ('seen','done') AND created_utc<?",
                              (stamp(moment - timedelta(days=RETENTION_DAYS)),)).rowcount
        removed += db.execute("DELETE FROM alert_inbox WHERE created_utc<?",
                              (stamp(moment - timedelta(days=OPEN_RETENTION_DAYS)),)).rowcount
        removed += db.execute("""DELETE FROM alert_inbox WHERE id IN (SELECT id FROM alert_inbox
            ORDER BY state IN ('new','snoozed'), created_utc, id LIMIT MAX(0,(SELECT COUNT(*) FROM alert_inbox)-?))""",
                              (MAX_ROWS,)).rowcount
    except sqlite3.OperationalError:
        pass
    return removed


def import_legacy(db, now: datetime | None = None) -> int:
    """Once per workspace: unacknowledged missed / unknown alerts of an older version become `new` rows."""
    table = settings_table(db)
    try:
        if db.execute(f"SELECT 1 FROM {table} WHERE key=?", (LEGACY_KEY,)).fetchone():
            return 0
        ensure(db)
        created = stamp(_now(now))
        copied = db.execute(
            """INSERT OR IGNORE INTO alert_inbox(task_id,kind,title,detail,intended_utc,created_utc,state,source)
               SELECT m.task_id,'놓친 알림',m.title,'앱이 꺼져 있던 동안 놓침',m.reminder_utc,?,'new','missed'
               FROM missed_reminders m WHERE m.acknowledged=0 AND m.task_id IN (SELECT id FROM tasks)""", (created,)).rowcount
        copied += db.execute(
            """INSERT OR IGNORE INTO alert_inbox(task_id,kind,title,detail,intended_utc,created_utc,state,source)
               SELECT d.task_id,'알림',t.title,'Windows 알림이 떴는지 확인하지 못했습니다',d.intended_utc,?,'new','unknown'
               FROM notification_dispatch d JOIN tasks t ON t.id=d.task_id
               WHERE d.state='unknown' AND d.acknowledged=0""", (created,)).rowcount
        db.execute(f"INSERT OR REPLACE INTO {table}(key,value) VALUES (?,?)", (LEGACY_KEY, created))
        return copied
    except sqlite3.OperationalError:
        return 0


def _section(row: dict) -> str:
    if row["state"] == "done":
        return "history"
    return "missed" if row["source"] in MISSED_SOURCES else "now"


def entries(db, now: datetime | None = None) -> list[dict]:
    """The list the person sees: rows of one task fold into one line (`count` alerts), newest first.

    A line has `ids`, `task_id`, `title`, `kind`, `detail`, `at` (when the alert was meant to show), `state`
    (new if any folded row is new), `source`, `count`, `snooze_until` and `section` (now / missed / history).
    """
    reconcile(db, now)
    try:
        rows = db.execute("""SELECT id,task_id,kind,title,detail,intended_utc,state,snooze_until_utc,source FROM alert_inbox
                             ORDER BY intended_utc DESC,id DESC""").fetchall()
    except sqlite3.OperationalError:
        return []
    folded: dict[tuple[int, bool], dict] = {}
    for row in rows:
        row = dict(zip(("id", "task_id", "kind", "title", "detail", "intended", "state", "snooze", "source"), tuple(row)))
        key = (row["task_id"], row["state"] == "done")
        line = folded.get(key)
        if line is None:
            line = folded[key] = dict(ids=[], task_id=row["task_id"], title=row["title"], kind=KIND_LABELS.get(row["kind"], row["kind"]),
                                      detail=row["detail"], at=parse(row["intended"]), state=row["state"],
                                      source=row["source"], count=0, snooze_until=parse(row["snooze"]))
        line["ids"].append(row["id"])
        line["count"] += 1
        line.setdefault("_states", set()).add(row["state"])
        if row["state"] == "snoozed" and line["snooze_until"] is None:
            line["snooze_until"] = parse(row["snooze"])
    result = list(folded.values())
    for line in result:
        present = line.pop("_states")
        line["state"] = next(state for state in STATES if state in present)
        line["section"] = _section(line)
    return result


def unread(db) -> int:
    """The badge: tasks that have at least one new row (what `entries` shows as a new line)."""
    try:
        return db.execute("SELECT COUNT(DISTINCT task_id) FROM alert_inbox WHERE state='new'").fetchone()[0]
    except sqlite3.OperationalError:
        return 0


def set_state(db, ids: Iterable[int], state: str, snooze_until_utc: str | None = None) -> None:
    if state not in STATES:
        raise ValueError(state)
    db.executemany("UPDATE alert_inbox SET state=?,snooze_until_utc=? WHERE id=?",
                   [(state, snooze_until_utc if state == "snoozed" else None, i) for i in ids])


def states(db, ids: Iterable[int]) -> dict[int, tuple[str, str | None]]:
    ids = list(ids)
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return {row[0]: (row[1], row[2]) for row in db.execute(
        f"SELECT id,state,snooze_until_utc FROM alert_inbox WHERE id IN ({marks})", ids)}


class AlertInbox:
    """What the user does with the list. `store` is the workspace store (`_connection`, `_write`)."""

    def __init__(self, store, clock=None):
        self.store = store
        self._clock = clock or (lambda: datetime.now(UTC))

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

    def entries(self) -> list[dict]:
        with self.store._write() as db:
            reconcile(db, self._now())
            purge(db, self._now())
        return entries(self.store._connection, self._now())

    def unread(self) -> int:
        db = self.store._connection
        if not db.in_transaction:
            reconcile(db, self._now())
        return unread(db)

    def mark_seen(self, ids: Iterable[int] | None = None) -> None:
        with self.store._write() as db:
            if ids is None:
                db.execute("UPDATE alert_inbox SET state='seen' WHERE state='new'")
            else:
                db.executemany("UPDATE alert_inbox SET state='seen' WHERE id=? AND state='new'", [(i,) for i in ids])

    def mark_task_seen(self, task_ids: Iterable[int]) -> None:
        with self.store._write() as db:
            db.executemany("UPDATE alert_inbox SET state='seen' WHERE task_id=? AND state='new'", [(i,) for i in task_ids])

    def snooze(self, ids: Iterable[int], minutes: int) -> str:
        until = stamp(self._now() + timedelta(minutes=minutes))
        with self.store._write() as db:
            set_state(db, ids, "snoozed", until)
        return until

    def finish(self, ids: Iterable[int]) -> dict[int, tuple[str, str | None]]:
        """Mark done; returns the previous states for `restore` (the 되돌리기 of 끄기 / 완료)."""
        ids = list(ids)
        with self.store._write() as db:
            before = states(db, ids)
            set_state(db, ids, "done")
        return before

    def restore(self, before: dict[int, tuple[str, str | None]]) -> None:
        with self.store._write() as db:
            db.executemany("UPDATE alert_inbox SET state=?,snooze_until_utc=? WHERE id=?",
                           [(state, until, i) for i, (state, until) in before.items()])
