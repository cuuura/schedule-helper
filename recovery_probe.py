"""SQLite recovery PoC using synthetic inputs only."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

SCHEMA = """
CREATE TABLE requests (
    id INTEGER PRIMARY KEY,
    material TEXT NOT NULL,
    response TEXT,
    applied INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE tasks (
    request_id INTEGER NOT NULL REFERENCES requests(id),
    command_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    PRIMARY KEY (request_id, command_index)
);
"""

RECURRENCE_SCHEMA = """
CREATE TABLE recurring_tasks (
    id INTEGER PRIMARY KEY,
    first_due_at TEXT NOT NULL,
    occurrence_count INTEGER NOT NULL
);
CREATE TABLE occurrences (
    task_id INTEGER NOT NULL REFERENCES recurring_tasks(id),
    occurrence_number INTEGER NOT NULL,
    due_at TEXT NOT NULL,
    PRIMARY KEY (task_id, occurrence_number)
);
"""


def connect(path):
    db = sqlite3.connect(path, isolation_level="IMMEDIATE")
    db.execute("PRAGMA foreign_keys = ON")
    return db


def apply(db, interrupt=False):
    with db:
        # Reserve the writer before reading the already-applied marker.
        db.execute("BEGIN IMMEDIATE")
        response, applied = db.execute(
            "SELECT response, applied FROM requests WHERE id = 1"
        ).fetchone()
        if applied or response is None:
            return False
        commands = json.loads(response)
        for command_index, command in enumerate(commands):
            # The caller selected material analysis. Model output cannot change that.
            if set(command) != {"action", "title"} or command["action"] != "CREATE_TASK":
                raise ValueError("Unsupported material-analysis action")
            title = command["title"]
            if not isinstance(title, str) or not title.strip():
                raise ValueError("Missing task title")
            db.execute("INSERT INTO tasks VALUES (1, ?, ?)", (command_index, title))
        db.execute("UPDATE requests SET applied = 1 WHERE id = 1")
        if interrupt:
            os._exit(71)
        return True


def check(condition, description):
    if not condition:
        raise AssertionError(description)
    print(f"PASS {description}")


def run(path):
    material = "synthetic notice"
    titles = ("Synthetic task", "Another synthetic task", "Synthetic task")
    commands = [{"action": "CREATE_TASK", "title": title} for title in titles]
    response = json.dumps(commands)
    invalid_response = json.dumps([*commands, {"action": "SET_STATUS", "title": titles[0]}])
    expected_tasks = [(1, index, title) for index, title in enumerate(titles)]
    child = [sys.executable, str(Path(__file__).resolve())]

    with closing(connect(path)) as db:
        db.executescript(SCHEMA)
        with db:
            db.execute("INSERT INTO requests (id, material) VALUES (1, ?)", (material,))

    result = subprocess.run([*child, "--interrupt", "before-response", str(path)])
    with closing(connect(path)) as db:
        check(
            result.returncode == 71 and not apply(db)
            and snapshot(db) == ([(1, material, None, 0)], []),
            "input survives exit before response",
        )
        with db:
            db.execute("UPDATE requests SET response = ? WHERE id = 1", (invalid_response,))
        try:
            apply(db)
        except ValueError:
            check(
                snapshot(db) == ([(1, material, invalid_response, 0)], []),
                "disallowed final action rolls back the entire task batch",
            )
        else:
            raise AssertionError("Document status action was accepted")
        with db:
            db.execute("UPDATE requests SET response = ? WHERE id = 1", (response,))

    result = subprocess.run([*child, "--interrupt", "during-apply", str(path)])
    with closing(connect(path)) as reopened:
        check(
            result.returncode == 71 and snapshot(reopened) == ([(1, material, response, 0)], []),
            "forced exit rolls back the entire uncommitted task batch",
        )
        expected = ([(1, material, response, 1)], expected_tasks)
        check(
            apply(reopened) and snapshot(reopened) == expected,
            "saved response applies all three tasks in order after restart",
        )
    with closing(connect(path)) as reopened:
        check(
            not apply(reopened) and snapshot(reopened) == expected,
            "replay preserves the batch without creating duplicates",
        )


def materialize_occurrences(db, interrupt=False):
    with db:
        db.execute("BEGIN IMMEDIATE")
        first_due_at, occurrence_count = db.execute(
            "SELECT first_due_at, occurrence_count FROM recurring_tasks WHERE id = 1"
        ).fetchone()
        first_due_at = datetime.fromisoformat(first_due_at)
        db.executemany(
            """
            INSERT INTO occurrences VALUES (1, ?, ?)
            ON CONFLICT (task_id, occurrence_number) DO NOTHING
            """,
            (
                (number, (first_due_at + timedelta(days=number - 1)).isoformat())
                for number in range(1, occurrence_count + 1)
            ),
        )
        if interrupt:
            os._exit(71)


def run_recurrence_case(path):
    first_due_at = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
    occurrence_count = 500
    with closing(connect(path)) as db:
        db.executescript(RECURRENCE_SCHEMA)
        with db:
            db.execute(
                "INSERT INTO recurring_tasks VALUES (1, ?, ?)",
                (first_due_at.isoformat(), occurrence_count),
            )
    child = [sys.executable, str(Path(__file__).resolve())]
    result = subprocess.run([*child, "--interrupt", "during-recurrence", str(path)])
    occurrences_query = (
        "SELECT task_id, occurrence_number, due_at FROM occurrences "
        "ORDER BY task_id, occurrence_number"
    )

    with closing(connect(path)) as reopened:
        check(
            result.returncode == 71
            and reopened.execute(occurrences_query).fetchall() == [],
            "forced exit rolls back all uncommitted occurrences",
        )
        materialize_occurrences(reopened)
        occurrences = reopened.execute(occurrences_query).fetchall()
        check(
            [row[:2] for row in occurrences] == [(1, number) for number in range(1, 501)]
            and occurrences[0][2] == "2026-01-01T09:00:00+00:00"
            and occurrences[-1][2] == "2027-05-15T09:00:00+00:00"
            and is_consistent(reopened),
            "restart restores 500 consecutive occurrence keys and the expected endpoints",
        )

    with closing(connect(path)) as reopened:
        materialize_occurrences(reopened)
        check(
            reopened.total_changes == 0
            and reopened.execute(occurrences_query).fetchall() == occurrences,
            "replay preserves all 500 occurrences without writing duplicates",
        )


def insert_pair(db, request_id, material, title):
    with db:
        db.execute("INSERT INTO requests VALUES (?, ?, NULL, 1)", (request_id, material))
        db.execute("INSERT INTO tasks VALUES (?, 0, ?)", (request_id, title))


def snapshot(db):
    return (
        db.execute("SELECT id, material, response, applied FROM requests ORDER BY id").fetchall(),
        db.execute(
            "SELECT request_id, command_index, title FROM tasks ORDER BY request_id, command_index"
        ).fetchall(),
    )


def is_consistent(db):
    return (
        db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        and not db.execute("PRAGMA foreign_key_check").fetchall()
    )


def restore_probe_candidate(candidate_path, target):
    candidate_uri = candidate_path.resolve().as_uri() + "?mode=ro"
    try:
        candidate = sqlite3.connect(candidate_uri, uri=True)
    except sqlite3.DatabaseError:
        return False

    with closing(candidate):
        try:
            candidate.execute("BEGIN")
            if not is_consistent(candidate):
                return False
            # SQLite accepts a zero-byte file as an empty database.
            snapshot(candidate)
        except sqlite3.DatabaseError:
            return False
        candidate.backup(target)
    return True


def run_backup_cases(directory):
    source_path = directory / "backup-source.sqlite3"
    backup_path = directory / "backup-valid.sqlite3"
    live_path = directory / "restore-target.sqlite3"
    corrupt_path = directory / "backup-corrupt.sqlite3"
    empty_path = directory / "backup-empty.sqlite3"

    committed_during_backup = False
    with closing(connect(source_path)) as source, closing(connect(backup_path)) as backup:
        source.executescript(SCHEMA)
        insert_pair(source, 1, "A" * (128 * 1024), "Baseline task")
        baseline_requests, baseline_tasks = snapshot(source)

        def write_between_steps(_status, remaining, total):
            nonlocal committed_during_backup
            if not committed_during_backup and 0 < remaining < total:
                with closing(connect(source_path)) as writer:
                    insert_pair(writer, 2, "Concurrent request", "Concurrent task")
                committed_during_backup = True

        source.backup(backup, pages=1, progress=write_between_steps, sleep=0)

    expected = (
        baseline_requests + [(2, "Concurrent request", None, 1)],
        baseline_tasks + [(2, 0, "Concurrent task")],
    )
    with closing(connect(source_path)) as source, closing(connect(backup_path)) as backup:
        check(
            committed_during_backup and snapshot(source) == expected
            and is_consistent(backup) and snapshot(backup) == expected,
            "incremental backup includes the committed request and task together",
        )

    shutil.copyfile(backup_path, corrupt_path)
    with corrupt_path.open("r+b") as damaged:
        damaged.write(b"corrupt database")
    empty_path.write_bytes(b"")

    with closing(connect(live_path)) as target:
        target.executescript(SCHEMA)
        insert_pair(target, 3, "Live request", "Live task")
        insert_pair(target, 4, "Live sentinel request", "Live sentinel task")
        before = snapshot(target)

    for invalid_candidate in (corrupt_path, empty_path):
        with closing(connect(live_path)) as target:
            if restore_probe_candidate(invalid_candidate, target):
                raise AssertionError(f"Accepted invalid backup: {invalid_candidate.name}")
        with closing(connect(live_path)) as target:
            if not is_consistent(target) or snapshot(target) != before:
                raise AssertionError(f"Live rows changed after {invalid_candidate.name}")

    with closing(connect(live_path)) as target:
        valid_restored = restore_probe_candidate(backup_path, target)

    with closing(connect(live_path)) as target:
        check(
            valid_restored and is_consistent(target) and snapshot(target) == expected,
            "invalid backups preserve live rows and a valid backup restores its snapshot",
        )


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--interrupt":
        connection = connect(sys.argv[3])
        if sys.argv[2] == "before-response":
            connection.execute("SELECT material FROM requests WHERE id = 1").fetchone()
            os._exit(71)
        if sys.argv[2] == "during-apply":
            apply(connection, interrupt=True)
        elif sys.argv[2] == "during-recurrence":
            materialize_occurrences(connection, interrupt=True)
        else:
            raise SystemExit(f"Unknown interruption stage: {sys.argv[2]}")
    else:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            run(root / "probe.sqlite3")
            run_recurrence_case(root / "recurrence.sqlite3")
            run_backup_cases(root)
