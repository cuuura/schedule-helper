"""Sync phase 2 server acceptance (docs/qa/SYNC-PHASE2.md T1-T10) through fastapi's TestClient.

Written from the specification alone. Every assumption about the server's interface lives in the ASSUMPTIONS block
below; adjust only there.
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
except ImportError:  # Windows app regression environment: server tests are skipped
    HAVE_FASTAPI = False

from schedule_helper import sync_journal
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import save_details

SETUP = "setup-token-" + "x" * 40

# ---------------------------------------------------------------------------------------------------------------
# ASSUMPTIONS (interface guesses the specification leaves open)
#   * create_app(data_dir: Path, setup_token: str); empty/None token raises.
#   * POST /v1/accounts {"setup_token": ...} -> {"account"|"account_id"|"id": ..., "token": ...}
#     (the setup token is also accepted in the Authorization bearer header).
#   * POST /v1/pairings (device token) -> {"code","expires_utc",...};  POST /v1/pairings/claim {"code","name"} -> {"token"}
#   * POST /v1/devices {"name","kind":"mcp"} (PC token) -> {"token"}
#   * GET /v1/devices -> list or {"devices":[...]} of {"id"|"device_id",...}; DELETE /v1/devices/{id}
#   * GET /v1/snapshot -> a bundle, or {"bundle": bundle, "server_seq": N}
#   * server files: <data>/server.sqlite3, <data>/workspaces/<account>.sqlite3; a pairing table whose name contains
#     "pairing" with an expiry column whose name contains "expire" (epoch number or ISO text).
# ---------------------------------------------------------------------------------------------------------------


def make_client(case, root, token=SETUP):
    from server.app import create_app

    client = TestClient(create_app(Path(root), token))
    client.__enter__()
    case.addCleanup(client.__exit__, None, None, None)
    return client


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def pick(data, *names):
    for name in names:
        if isinstance(data, dict) and data.get(name):
            return data[name]
    raise AssertionError(f"none of {names} in {data!r}")


def create_account(client, setup=SETUP):
    """-> (account id, device token)"""
    response = client.post("/v1/accounts", json={"setup_token": setup, "name": "PC A"}, headers=auth(setup))
    assert response.status_code in (200, 201), response.text
    body = response.json()
    return pick(body, "account", "account_id", "id"), pick(body, "token")


def new_pairing(client, token):
    response = client.post("/v1/pairings", json={}, headers=auth(token))
    assert response.status_code in (200, 201), response.text
    return response.json()


def claim(client, code, name="phone"):
    return client.post("/v1/pairings/claim", json={"code": code, "name": name})


def pair_device(client, token, name="phone"):
    response = claim(client, pick(new_pairing(client, token), "code"), name)
    assert response.status_code in (200, 201), response.text
    return pick(response.json(), "token")


def mcp_token(client, token):
    response = client.post("/v1/devices", json={"name": "AI", "kind": "mcp"}, headers=auth(token))
    assert response.status_code in (200, 201), response.text
    return pick(response.json(), "token")


def device_ids(client, token):
    body = client.get("/v1/devices", headers=auth(token)).json()
    items = body.get("devices", body) if isinstance(body, dict) else body
    return {str(pick(item, "id", "device_id")) for item in items}


def snapshot(client, token):
    body = client.get("/v1/snapshot", headers=auth(token)).json()
    if "changes" in body:
        return body, body.get("server_seq")
    return body["bundle"], body["server_seq"]


def server_copy_path(root):
    found = sorted((Path(root) / "workspaces").glob("*.sqlite3"))
    assert len(found) == 1, found
    return found[0]


def copy_rows(root, sql):
    db = sqlite3.connect(server_copy_path(root))
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def copy_titles(root):
    return sorted(row[0] for row in copy_rows(root, "SELECT title FROM tasks"))


def expire_pairings(root):
    """Move every pairing code's expiry into the past (the app has no injectable clock)."""
    db = sqlite3.connect(Path(root) / "server.sqlite3")
    try:
        tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'") if "pairing" in row[0]]
        assert tables, "no pairing table found in server.sqlite3"
        changed = 0
        for table in tables:
            for _, column, kind, *_ in db.execute(f"PRAGMA table_info({table})").fetchall():
                if "expire" not in column:
                    continue
                sample = db.execute(f"SELECT {column} FROM {table} LIMIT 1").fetchone()
                if sample is None:
                    continue
                past = 1.0 if isinstance(sample[0], (int, float)) else "2000-01-01T00:00:00+00:00"
                db.execute(f"UPDATE {table} SET {column}=?", (past,))
                changed += 1
        db.commit()
        assert changed, "no expiry column found"
    finally:
        db.close()


def edit_title(store, task, title):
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


def one_task(db):
    row = db.execute("SELECT id,title FROM tasks").fetchone()
    return row


def memo_of(db):
    row = db.execute("SELECT memo FROM task_memo").fetchone()
    return row[0] if row else None


class Peer:
    """A device as the specification describes it: flush/export, POST, acknowledge, GET after, apply."""

    def __init__(self, case, client, token, name):
        self.client, self.token = client, token
        self.store = DesktopStore(case.root / f"{name}.sqlite3", product_profile=True)
        case.addCleanup(self.store.close)
        self.db = self.store._connection
        self.pos = 0

    def push(self):
        bundle = sync_journal.export_bundle(self.db)
        response = self.client.post("/v1/changes", json=bundle, headers=auth(self.token))
        assert response.status_code == 200, response.text
        if bundle["changes"]:
            sync_journal.acknowledge(self.db, response.json()["accepted_through"])
        return bundle, response.json()

    def pull(self):
        body = self.client.get(f"/v1/changes?after={self.pos}", headers=auth(self.token)).json()
        for bundle in body["bundles"]:
            sync_journal.apply_bundle(self.db, bundle)
        self.pos = body["server_seq"]
        return body

    def join_snapshot(self):
        bundle, seq = snapshot(self.client, self.token)
        sync_journal.apply_bundle(self.db, bundle)
        self.pos = seq


@unittest.skipUnless(HAVE_FASTAPI, "fastapi/httpx not installed")
class ServerCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.data = self.root / "data"
        self.client = make_client(self, self.data)

    def account(self):
        account, token = create_account(self.client)
        return Peer(self, self.client, token, "a")

    def peer(self, a, name="b"):
        return Peer(self, self.client, pair_device(self.client, a.token, name), name)


class T01StartRefused(ServerCase):
    def test_empty_setup_token_refuses_to_start(self):
        from server.app import create_app

        for bad in ("", "   ", None):
            with self.assertRaises(Exception, msg=repr(bad)):
                create_app(self.root / "other", bad)


class T02Unauthorized(ServerCase):
    def test_wrong_setup_token_and_missing_bearer(self):
        wrong = self.client.post("/v1/accounts", json={"setup_token": "wrong"}, headers=auth("wrong"))
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(self.client.get("/v1/changes?after=0").status_code, 401)
        self.assertEqual(self.client.post("/v1/changes", json={"format": 1, "changes": []}).status_code, 401)
        self.assertEqual(self.client.get("/v1/changes?after=0", headers=auth("nonsense")).status_code, 401)


class T03FirstSync(ServerCase):
    def test_two_tasks_reach_server_copy(self):
        a = self.account()
        a.store.add_manual("업무 하나", "2030-05-01")
        a.store.add_manual("업무 둘", "2030-05-02")
        bundle, body = a.push()
        self.assertEqual(copy_titles(self.data), ["업무 둘", "업무 하나"])
        self.assertEqual(body["accepted_through"], max(change["seq"] for change in bundle["changes"]))
        self.assertIn("server_seq", body)
        again, _ = a.push()
        self.assertEqual(again["changes"], [])


class T04PairingCodes(ServerCase):
    def test_claim_once_and_expiry(self):
        a = self.account()
        pairing = new_pairing(self.client, a.token)
        # the server returns the code and its expiry; the PC builds the QR address (schedulehelper://pair?...)
        for key in ("code", "expires_utc"):
            self.assertIn(key, pairing)
        first = claim(self.client, pairing["code"])
        self.assertIn(first.status_code, (200, 201))
        self.assertTrue(first.json()["token"])
        self.assertIn(claim(self.client, pairing["code"]).status_code, (401, 410))
        stale = new_pairing(self.client, a.token)
        expire_pairings(self.data)
        self.assertIn(claim(self.client, stale["code"]).status_code, (401, 410))
        self.assertIn(claim(self.client, "no-such-code").status_code, (401, 404, 410))


class T05Snapshot(ServerCase):
    def test_new_device_snapshot_then_continue(self):
        a = self.account()
        a.store.add_manual("업무 하나", "2030-05-01")
        a.store.add_manual("업무 둘", "2030-05-02")
        a.push()
        b = self.peer(a)
        b.join_snapshot()
        self.assertEqual(sorted(r[0] for r in b.db.execute("SELECT title FROM tasks")), ["업무 둘", "업무 하나"])
        self.assertEqual(sync_journal.flush(b.db), 0)
        self.assertEqual(b.pull()["bundles"], [])
        a.store.add_manual("업무 셋", "2030-05-03")
        a.push()
        b.pull()
        self.assertIn("업무 셋", [r[0] for r in b.db.execute("SELECT title FROM tasks")])


class T06BothEdit(ServerCase):
    def test_title_and_memo_merge_everywhere(self):
        a = self.account()
        task = a.store.add_manual("원래 제목", "2030-05-01")
        a.push()
        b = self.peer(a)
        b.join_snapshot()
        edit_title(a.store, task, "새 제목")
        set_memo(b.store, one_task(b.db)[0], "새 메모")
        a.push()
        b.push()
        a.pull()
        b.pull()
        a.push()  # nothing new, but must not disturb the result
        for db in (a.db, b.db):
            self.assertEqual(one_task(db)[1], "새 제목")
            self.assertEqual(memo_of(db), "새 메모")
        self.assertEqual(copy_rows(self.data, "SELECT title FROM tasks"), [("새 제목",)])
        self.assertEqual(copy_rows(self.data, "SELECT memo FROM task_memo"), [("새 메모",)])


class T07Idempotent(ServerCase):
    def test_same_bundle_twice_logs_once(self):
        a = self.account()
        a.store.add_manual("업무 하나", "2030-05-01")
        bundle = sync_journal.export_bundle(a.db)
        first = self.client.post("/v1/changes", json=bundle, headers=auth(a.token))
        second = self.client.post("/v1/changes", json=bundle, headers=auth(a.token))
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(first.json()["accepted_through"], second.json()["accepted_through"])
        b = self.peer(a)
        logged = self.client.get("/v1/changes?after=0", headers=auth(b.token)).json()
        total = sum(len(item["changes"]) for item in logged["bundles"])
        self.assertEqual(total, len(bundle["changes"]))
        self.assertEqual(copy_titles(self.data), ["업무 하나"])


class T08Revoke(ServerCase):
    def test_disconnected_token_is_dead(self):
        a = self.account()
        before = device_ids(self.client, a.token)
        b = self.peer(a)
        added = device_ids(self.client, a.token) - before
        self.assertEqual(len(added), 1)
        self.assertEqual(self.client.get("/v1/changes?after=0", headers=auth(b.token)).status_code, 200)
        removed = self.client.delete(f"/v1/devices/{added.pop()}", headers=auth(a.token))
        self.assertIn(removed.status_code, (200, 204))
        self.assertEqual(self.client.get("/v1/changes?after=0", headers=auth(b.token)).status_code, 401)
        self.assertEqual(self.client.get("/v1/changes?after=0", headers=auth(a.token)).status_code, 200)


def mcp_call(client, token, method, params=None, ident=1):
    message = {"jsonrpc": "2.0", "id": ident, "method": method}
    if params is not None:
        message["params"] = params
    response = client.post("/mcp", json=message, headers={**auth(token), "Accept": "application/json, text/event-stream"})
    assert response.status_code == 200, response.text
    return response.json()


class T09T10Mcp(ServerCase):
    def setUp(self):
        super().setUp()
        self.a = self.account()
        self.a.store.add_manual("서버가 읽을 업무", "2030-05-01")
        self.a.push()
        self.mcp = mcp_token(self.client, self.a.token)

    def test_t09_initialize_list_and_read(self):
        init = mcp_call(self.client, self.mcp, "initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
        self.assertIn("result", init)
        tools = mcp_call(self.client, self.mcp, "tools/list", ident=2)["result"]["tools"]
        self.assertIn("list_tasks", {tool["name"] for tool in tools})
        listed = mcp_call(self.client, self.mcp, "tools/call", {"name": "list_tasks", "arguments": {"status": "전체"}}, 3)
        self.assertIn("서버가 읽을 업무", json.dumps(listed, ensure_ascii=False))
        self.assertNotEqual(self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 9, "method": "ping"}).status_code, 200)

    def test_t10_mcp_write_reaches_device(self):
        result = mcp_call(self.client, self.mcp, "tools/call",
                          {"name": "add_task", "arguments": {"title": "AI가 추가한 업무", "due": "2030-06-01"}}, 4)
        self.assertFalse(result["result"].get("isError"), result)
        self.a.pull()
        self.assertIn("AI가 추가한 업무", [row[0] for row in self.a.db.execute("SELECT title FROM tasks")])
        self.assertIn("AI가 추가한 업무", copy_titles(self.data))
        self.assertEqual(sync_journal.flush(self.a.db), 0)


if __name__ == "__main__":
    unittest.main()
