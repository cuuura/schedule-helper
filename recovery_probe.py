"""SQLite recovery PoC using synthetic inputs only."""
import json
import os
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


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--interrupt":
        connection = connect(sys.argv[3])
        if sys.argv[2] == "before-response":
            connection.execute("SELECT material FROM requests WHERE id = 1").fetchone()
            os._exit(71)
        apply(connection, interrupt=True)
    else:
        with TemporaryDirectory() as directory:
            run(Path(directory) / "probe.sqlite3")
