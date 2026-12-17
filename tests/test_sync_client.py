"""Sync phase 2 PC client acceptance (docs/qa/SYNC-PHASE2.md T3, T5, T6, T11, client side).

Written from the specification alone. The server is fastapi's TestClient wrapped in an injected transport
`transport(method, url, headers, body) -> (status, json)`. All interface guesses live in the ASSUMPTIONS block.
"""

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient
    HAVE_FASTAPI = True
except ImportError:
    HAVE_FASTAPI = False

from schedule_helper.desktop_store import DesktopStore

SETUP = "setup-token-" + "x" * 40
URL = "http://testserver"

# ---------------------------------------------------------------------------------------------------------------
# ASSUMPTIONS (the only place to adapt to the real sync_client)
#   * sync_client.connect(store, url, setup_token, transport=fn)   creates an account, stores url/token in the store.
#   * sync_client.pair(store, url, code, transport=fn)             claims a pairing code for another device (join()).
#   * sync_client.sync_once(store, transport=fn)                   never raises; returns a dict (maybe with "error").
#   * sync_client.status(store) -> dict with "error"/"last_error" and "last_success" (used if the result has none).
#   * a fresh joined device's first sync_once fetches the snapshot itself, then continues with ?after=.
#   * transport body: dict (JSON-serialisable) or None; returns (status:int, parsed json or None).
# ---------------------------------------------------------------------------------------------------------------


def sync_client():
    from schedule_helper import sync_client as module
    return module


def connect(store, transport):
    return sync_client().connect(store, URL, SETUP, transport=transport)


def join(store, code, transport):
    return sync_client().pair(store, URL, code, transport=transport)


def sync_once(store, transport):
    return sync_client().sync_once(store, transport=transport)


def error_of(store, result):
    for source in (result, _status(store)):
        if isinstance(source, dict):
            for key in ("error", "last_error"):
                if source.get(key):
                    return source[key]
    return None


def _status(store):
    func = getattr(sync_client(), "status", None)
    return func(store) if func else None


class Recorder:
    """Transport over a TestClient that remembers the number of changes pushed per call."""

    def __init__(self, client):
        self.client, self.sent, self.calls = client, [], []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url))
        payload = body if isinstance(body, (dict, list)) else (json.loads(body) if body else None)
        if method == "POST" and url.split("?")[0].endswith("/v1/changes") and payload is not None:
            self.sent.append(len(payload.get("changes", [])))
        response = self.client.request(method, url, headers=headers or {}, json=payload)
        try:
            data = response.json()
        except ValueError:
            data = None
        return response.status_code, data


def refused(method, url, headers, body):
    raise ConnectionRefusedError(111, "Connection refused")


@unittest.skipUnless(HAVE_FASTAPI, "fastapi/httpx not installed")
class ClientCase(unittest.TestCase):
    def setUp(self):
        from server.app import create_app

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.data = self.root / "data"
        self.http = TestClient(create_app(self.data, SETUP))
        self.http.__enter__()
        self.addCleanup(self.http.__exit__, None, None, None)
        self.net = Recorder(self.http)

    def open(self, name):
        store = DesktopStore(self.root / f"{name}.sqlite3", product_profile=True)
        self.addCleanup(store.close)
        return store

    def server_rows(self, sql):
        found = sorted((self.data / "workspaces").glob("*.sqlite3"))
        self.assertEqual(len(found), 1)
        db = sqlite3.connect(found[0])
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    def outbox(self, store):
        return store._connection.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0]

    def titles(self, store):
        return sorted(row[0] for row in store._connection.execute("SELECT title FROM tasks"))

    def trio(self):
        """Account made over raw HTTP; A and B join with pairing codes. -> (a, b)"""
        created = self.http.post("/v1/accounts", json={"setup_token": SETUP, "name": "seed"},
                                 headers={"Authorization": f"Bearer {SETUP}"}).json()
        token = created["token"]
        stores = []
        for name in ("a", "b"):
            code = self.http.post("/v1/pairings", json={}, headers={"Authorization": f"Bearer {token}"}).json()["code"]
            store = self.open(name)
            join(store, code, self.net)
            stores.append(store)
        return stores


class C03SyncOnce(ClientCase):
    def test_t03_two_tasks_then_nothing_to_send(self):
        a = self.open("a")
        connect(a, self.net)
        a.add_manual("업무 하나", "2030-05-01")
        a.add_manual("업무 둘", "2030-05-02")
        sync_once(a, self.net)
        self.assertEqual(sorted(r[0] for r in self.server_rows("SELECT title FROM tasks")), ["업무 둘", "업무 하나"])
        self.assertEqual(self.outbox(a), 0)
        self.net.sent.clear()
        sync_once(a, self.net)
        self.assertEqual(sum(self.net.sent), 0)
        self.assertEqual(self.outbox(a), 0)


class C05NewDevice(ClientCase):
    def test_t05_new_device_gets_same_state_and_no_echo(self):
        a, b = self.trio()
        a.add_manual("업무 하나", "2030-05-01")
        a.add_manual("업무 둘", "2030-05-02")
        sync_once(a, self.net)
        sync_once(b, self.net)
        self.assertEqual(self.titles(b), self.titles(a))
        self.net.sent.clear()
        sync_once(b, self.net)
        self.assertEqual(sum(self.net.sent), 0)
        self.assertEqual(self.outbox(b), 0)


def edit_title(store, task, title):
    from schedule_helper.operations import save_details

    original = next(item for item in store.tasks() if item["id"] == task)
    row = dict(store._connection.execute("SELECT * FROM task_plan WHERE task_id=?", (task,)).fetchone())
    details = {key: row[key] for key in ("condition", "completion_check", "priority", "lead_days", "internal_due",
                                          "due_time", "anchor_task", "anchor_event")}
    return save_details(store, original, title, original["due"], details, original["category"],
                        reminder=original["reminder_utc"])


def set_memo(store, task, text):
    from schedule_helper.task_semantics import save_memo

    with store._write() as db:
        save_memo(db, task, text)


def first(db, sql):
    row = db.execute(sql).fetchone()
    return row[0] if row else None


class C06Concurrent(ClientCase):
    def test_t06_title_and_memo_converge(self):
        a, b = self.trio()
        task = a.add_manual("원래 제목", "2030-05-01")
        sync_once(a, self.net)
        sync_once(b, self.net)
        edit_title(a, task, "새 제목")
        set_memo(b, first(b._connection, "SELECT id FROM tasks"), "새 메모")
        for store in (a, b, a, b):
            sync_once(store, self.net)
        for db in (a._connection, b._connection):
            self.assertEqual(first(db, "SELECT title FROM tasks"), "새 제목")
            self.assertEqual(first(db, "SELECT memo FROM task_memo"), "새 메모")
        self.assertEqual(self.server_rows("SELECT title FROM tasks"), [("새 제목",)])
        self.assertEqual(self.server_rows("SELECT memo FROM task_memo"), [("새 메모",)])


class C11ServerDown(ClientCase):
    def test_t11_refused_connection_is_contained(self):
        a = self.open("a")
        connect(a, self.net)
        a.add_manual("업무 하나", "2030-05-01")
        a.add_manual("업무 둘", "2030-05-02")
        result = sync_once(a, refused)  # must not raise
        self.assertTrue(error_of(a, result), "the failure must be recorded in the sync status")
        self.assertGreater(self.outbox(a), 0, "unacknowledged changes must stay in the outbox")
        self.assertEqual(self.titles(a), ["업무 둘", "업무 하나"])
        sync_once(a, self.net)  # server back: everything arrives, nothing lost
        self.assertEqual(sorted(r[0] for r in self.server_rows("SELECT title FROM tasks")), ["업무 둘", "업무 하나"])
        self.assertEqual(self.outbox(a), 0)
        self.assertFalse(error_of(a, _status(a)) if _status(a) is not None else None)


if __name__ == "__main__":
    unittest.main()
