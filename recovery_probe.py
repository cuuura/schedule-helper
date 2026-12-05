"""SQLite recovery PoC using synthetic inputs only."""
from contextlib import closing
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
    request_id INTEGER PRIMARY KEY REFERENCES requests(id),
    title TEXT NOT NULL
);
"""


def connect(path):
    db = sqlite3.connect(path, isolation_level="IMMEDIATE")
    db.execute("PRAGMA foreign_keys = ON")
    return db


def apply(db, interrupt=False):
    # Reserve the writer before reading the already-applied marker.
    db.execute("BEGIN IMMEDIATE")
    with db:
        response, applied = db.execute(
            "SELECT response, applied FROM requests WHERE id = 1"
        ).fetchone()
        if applied or response is None:
            return False
        commands = json.loads(response)
        for command in commands:
            # The caller selected material analysis. Model output cannot change that.
            if set(command) != {"action", "title"} or command["action"] != "CREATE_TASK":
                raise ValueError("Unsupported material-analysis action")
            title = command["title"]
            if not isinstance(title, str) or not title.strip():
                raise ValueError("Missing task title")
            db.execute("INSERT INTO tasks VALUES (1, ?)", (title,))
        if interrupt:
            os._exit(71)
        db.execute("UPDATE requests SET applied = 1 WHERE id = 1")
        return True


def check(condition, description):
    if not condition:
        raise AssertionError(description)
    print(f"PASS {description}")


def run(path):
    db = connect(path)
    db.executescript(SCHEMA)
    with db:
        db.execute("INSERT INTO requests (id, material) VALUES (1, 'synthetic notice')")
    child = [sys.executable, str(Path(__file__).resolve())]
    result = subprocess.run([*child, "--interrupt", "before-response", str(path)])
    check(result.returncode == 71 and not apply(db), "input survives exit before response")
    with db:
        db.execute(
            "UPDATE requests SET response = ? WHERE id = 1",
            (json.dumps([{"action": "CREATE_TASK", "title": "Synthetic task"},
                         {"action": "SET_STATUS", "title": "Synthetic task"}]),),
        )
    try:
        apply(db)
    except ValueError:
        check(db.execute("SELECT count(*) FROM tasks").fetchone() == (0,),
              "document status action rejected and partial write rolled back")
    else:
        raise AssertionError("Document status action was accepted")
    with db:
        db.execute(
            "UPDATE requests SET response = ? WHERE id = 1",
            (json.dumps([{"action": "CREATE_TASK", "title": "Synthetic task"}]),),
        )
    result = subprocess.run([*child, "--interrupt", "during-apply", str(path)])
    check(result.returncode == 71 and db.execute(
        "SELECT applied, (SELECT count(*) FROM tasks) FROM requests"
    ).fetchone() == (0, 0), "forced exit rolls back an uncommitted task")
    db.close()

    with connect(path) as reopened:
        check(apply(reopened), "saved response applies after restart")
        check(not apply(reopened) and reopened.execute(
            "SELECT count(*) FROM tasks"
        ).fetchone() == (1,), "replay creates no duplicate")
    reopened.close()


def insert_pair(db, request_id, material, title):
    with db:
        db.execute("INSERT INTO requests VALUES (?, ?, NULL, 1)", (request_id, material))
        db.execute("INSERT INTO tasks VALUES (?, ?)", (request_id, title))


def snapshot(db):
    return (
        db.execute("SELECT id, material, response, applied FROM requests ORDER BY id").fetchall(),
        db.execute("SELECT request_id, title FROM tasks ORDER BY request_id").fetchall(),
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
        baseline_tasks + [(2, "Concurrent task")],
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
        apply(connection, interrupt=True)
    else:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            run(root / "probe.sqlite3")
            run_backup_cases(root)
