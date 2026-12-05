"""Exercise reminder recovery with a synthetic clock and SQLite display sink."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory


SCHEMA = """
CREATE TABLE checkpoint (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    through INTEGER NOT NULL
);
CREATE TABLE reminders (
    id INTEGER PRIMARY KEY,
    due_at INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'dispatching', 'sent', 'missed', 'unknown'))
);
"""
INTERRUPTED = 71


def dispatch(path, display_path, reminder_id, interrupt_at=None):
    with closing(sqlite3.connect(path)) as db:
        with db:
            claimed = db.execute(
                "UPDATE reminders SET state = 'dispatching' WHERE id = ? AND state = 'pending'",
                (reminder_id,),
            )
            if claimed.rowcount != 1:
                raise AssertionError(f"Could not claim reminder {reminder_id}")
        if interrupt_at == "before-display":
            os._exit(INTERRUPTED)

        # The display sink commits independently of the reminder database.
        with closing(sqlite3.connect(display_path)) as display, display:
            display.execute("INSERT INTO displayed VALUES (?)", (reminder_id,))
        if interrupt_at == "after-display":
            os._exit(INTERRUPTED)

        with db:
            db.execute("UPDATE reminders SET state = 'sent' WHERE id = ?", (reminder_id,))


def recover(path, now, interrupt=False):
    """Recover after the previous dispatch process has exited."""
    with closing(sqlite3.connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        with db:
            (previous,) = db.execute("SELECT through FROM checkpoint WHERE id = 1").fetchone()
            unknown = db.execute(
                "SELECT id FROM reminders WHERE state = 'dispatching' ORDER BY id"
            ).fetchall()
            missed = db.execute(
                """
                SELECT id FROM reminders
                WHERE state = 'pending' AND due_at > ? AND due_at <= ?
                ORDER BY id
                """,
                (previous, now),
            ).fetchall()
            db.execute("UPDATE reminders SET state = 'unknown' WHERE state = 'dispatching'")
            db.executemany("UPDATE reminders SET state = 'missed' WHERE id = ?", missed)
            db.execute("UPDATE checkpoint SET through = ? WHERE id = 1", (max(previous, now),))
            if interrupt:
                os._exit(INTERRUPTED)
    return [reminder_id for (reminder_id,) in missed], [reminder_id for (reminder_id,) in unknown]


def snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        (through,) = db.execute("SELECT through FROM checkpoint WHERE id = 1").fetchone()
        states = dict(db.execute("SELECT id, state FROM reminders"))
    return through, states


def check(condition, description):
    if not condition:
        raise AssertionError(description)
    print(f"PASS {description}")


def run(directory):
    path = directory / "reminders.sqlite3"
    display_path = directory / "synthetic-display.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA)
        with db:
            db.execute("INSERT INTO checkpoint VALUES (1, 100)")
            db.executemany(
                "INSERT INTO reminders (id, due_at) VALUES (?, ?)",
                [(1, 95), (2, 100), (3, 110), (4, 115), (5, 125), (6, 135), (7, 160), (8, 180)],
            )
    with closing(sqlite3.connect(display_path)) as display, display:
        display.execute("CREATE TABLE displayed (id INTEGER PRIMARY KEY)")

    dispatch(path, display_path, 4)
    child = [sys.executable, str(Path(__file__).resolve())]
    for reminder_id, point in [(5, "before-display"), (6, "after-display")]:
        result = subprocess.run(
            [*child, "--interrupt-dispatch", str(path), str(display_path), str(reminder_id), point]
        )
        if result.returncode != INTERRUPTED:
            raise AssertionError(f"Dispatch did not reach the {point} interruption")

    before_recovery = snapshot(path)
    result = subprocess.run([*child, "--interrupt-recovery", str(path), "160"])
    check(
        result.returncode == INTERRUPTED and snapshot(path) == before_recovery,
        "exit before the recovery commit rolls back reminder states and checkpoint together",
    )

    missed, unknown = recover(path, 160)
    through, states = snapshot(path)
    check(
        missed == [3, 7] and through == 160
        and states == {
            1: "pending", 2: "pending", 3: "missed", 4: "sent",
            5: "unknown", 6: "unknown", 7: "missed", 8: "pending",
        },
        "restart records unattempted reminders in the interval (100, 160] as missed",
    )
    with closing(sqlite3.connect(display_path)) as display:
        displayed = display.execute("SELECT id FROM displayed ORDER BY id").fetchall()
    check(
        unknown == [5, 6] and displayed == [(4,), (6,)],
        "both interrupted dispatches are unknown despite different display outcomes",
    )
    check(
        recover(path, 160) == ([], [])
        and recover(path, 120) == ([], [])
        and snapshot(path) == (through, states)
        and recover(path, 160) == ([], [])
        and snapshot(path) == (through, states),
        "clock rollback and revisiting the previous time preserve the checkpoint and summary",
    )
    check(
        recover(path, 180) == ([8], [])
        and snapshot(path) == (180, {**states, 8: "missed"})
        and recover(path, 180) == ([], []),
        "advancing beyond the checkpoint reports the next newly due reminder once",
    )


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--interrupt-dispatch":
        dispatch(sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5])
    elif len(sys.argv) == 4 and sys.argv[1] == "--interrupt-recovery":
        recover(sys.argv[2], int(sys.argv[3]), interrupt=True)
    else:
        with TemporaryDirectory() as temporary_directory:
            run(Path(temporary_directory))
