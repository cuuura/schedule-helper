"""3단계 서버 보완(docs/qa/SYNC-PHASE2.md '3단계 서버 보완'): 중복 의심 알림(A), last_seen(B), alert_plan은 PC만(C), 휴대폰 쓰기 제한(D)."""
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient
    HAVE_FASTAPI = True
except ImportError:
    HAVE_FASTAPI = False

from schedule_helper import alert_inbox, sync_client, sync_journal
from schedule_helper.desktop_store import DesktopStore

SETUP = "setup-token-" + "x" * 40
URL = "http://testserver"
FUTURE_HLC = "9999999999999-0000-{}"


def auth(token):
    return {"Authorization": f"Bearer {token}"}


class Net:
    def __init__(self, client):
        self.client = client

    def __call__(self, method, url, headers, body):
        response = self.client.request(method, url, headers=headers or {}, json=body)
        try:
            data = response.json()
        except ValueError:
            data = None
        return response.status_code, data


@unittest.skipUnless(HAVE_FASTAPI, "fastapi/httpx not installed")
class ServerCase(unittest.TestCase):
    def setUp(self):
        from server.app import create_app

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.data = self.root / "data"
        self.http = TestClient(create_app(self.data, SETUP))
        self.http.__enter__()
        self.addCleanup(self.http.__exit__, None, None, None)
        self.net = Net(self.http)
        created = self.http.post("/v1/accounts", json={"setup_token": SETUP, "name": "PC A"}, headers=auth(SETUP)).json()
        self.pc_token = created["token"]

    def open(self, name):
        store = DesktopStore(self.root / f"{name}.sqlite3", product_profile=True)
        self.addCleanup(store.close)
        return store

    def claim(self, kind=None, name="기기"):
        code = self.http.post("/v1/pairings", json={}, headers=auth(self.pc_token)).json()["code"]
        body = {"code": code, "name": name}
        if kind is not None:
            body["kind"] = kind
        response = self.http.post("/v1/pairings/claim", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["token"]

    def devices(self):
        return {item["name"]: item for item in self.http.get("/v1/devices", headers=auth(self.pc_token)).json()["devices"]}

    def push(self, token, bundle):
        response = self.http.post("/v1/changes", json=bundle, headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def seed_pc_task(self, title="보고서", due="2026-12-24"):
        """PC가 업무 하나와 알림함 행 하나를 서버에 올린다. -> (store, 업무 gid, 알림 gid)"""
        store = self.open("pc")
        sync_client.pair(store, URL, self.http.post("/v1/pairings", json={}, headers=auth(self.pc_token)).json()["code"],
                         transport=self.net)
        task = store.add_manual(title, due)
        with store._write() as db:
            alert_inbox.add(db, task, "마감 초과", title, "", "2026-12-24T00:00:00.0000000Z", "missed")
        self.assertTrue(sync_client.sync_once(store, transport=self.net)["ok"])
        db = store._connection
        alert = db.execute("SELECT id FROM alert_inbox").fetchone()[0]
        return store, sync_journal.gid_for_task(db, task), sync_journal.gid_for(db, "alert", alert)

    def server_rows(self, sql):
        (path,) = sorted((self.data / "workspaces").glob("*.sqlite3"))
        db = sqlite3.connect(path)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()


def phone_bundle(*changes):
    return dict(format=1, device="phone-device", generation="g", changes=[
        dict(seq=index, hlc=f"9999999999999-{index:04d}-phone-device", **change)
        for index, change in enumerate(changes, 1)])


class DuplicateAlertTests(ServerCase):
    """A. PC가 받은 묶음이 만든 업무가 이미 있는 업무와 제목·마감이 같으면 알림함에 '중복 의심'만 남긴다."""

    def two_pcs(self):
        a, b = self.open("a"), self.open("b")
        sync_client.pair(a, URL, self.http.post("/v1/pairings", json={}, headers=auth(self.pc_token)).json()["code"], transport=self.net)
        sync_client.pair(b, URL, self.http.post("/v1/pairings", json={}, headers=auth(self.pc_token)).json()["code"], transport=self.net)
        for store in (a, b):
            self.assertTrue(sync_client.sync_once(store, transport=self.net)["ok"])
        return a, b

    def lines(self, store):
        return [line for line in alert_inbox.entries(store._connection) if line["kind"] == "중복 의심"]

    def test_same_title_and_due_makes_one_alert_and_keeps_both_tasks(self):
        a, b = self.two_pcs()
        a.add_manual("보고서", "2026-12-24", due_time="17:00")
        existing = b.add_manual("보고서", "2026-12-24", due_time="17:00")
        self.assertTrue(sync_client.sync_once(a, transport=self.net)["ok"])
        self.assertTrue(sync_client.sync_once(b, transport=self.net)["ok"])
        self.assertEqual(b._connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 2)
        (line,) = self.lines(b)
        self.assertNotEqual(line["task_id"], existing)
        self.assertEqual((line["title"], line["detail"], line["source"]), ("보고서", "같은 제목·마감 업무가 이미 있습니다. 하나를 정리해 주세요.", "delivered"))
        row = b._connection.execute("SELECT kind,source FROM alert_inbox").fetchone()
        self.assertEqual(tuple(row), ("duplicate", "delivered"))
        self.assertEqual(self.lines(a), [])  # 먼저 보낸 쪽 PC에는 새로 만들어진 업무가 없다
        self.assertEqual(self.server_rows("SELECT COUNT(*) FROM alert_inbox WHERE kind='duplicate'"), [(0,)])  # 서버는 알리지 않는다
        sync_client.sync_once(b, transport=self.net)  # 다시 동기화해도 한 줄
        self.assertEqual(len(self.lines(b)), 1)

    def test_different_due_time_or_title_or_completed_is_not_flagged(self):
        a, b = self.two_pcs()
        a.add_manual("보고서", "2026-12-24", due_time="17:00")
        a.add_manual("회의", "2026-12-24")
        a.add_manual("점검", "2026-12-24")
        b.add_manual("보고서", "2026-12-24", due_time="18:00")
        b.add_manual("회의록", "2026-12-24")
        done = b.add_manual("점검", "2026-12-24")
        b._connection.execute("UPDATE tasks SET completed_at='2026-12-20T00:00:00Z' WHERE id=?", (done,))
        sync_client.sync_once(a, transport=self.net)
        sync_client.sync_once(b, transport=self.net)
        self.assertEqual(self.lines(b), [])

    def test_two_equal_tasks_created_by_one_bundle_alert_once(self):
        a, b = self.two_pcs()
        a.add_manual("보고서", "2026-12-24")
        a.add_manual("보고서", "2026-12-24")
        sync_client.sync_once(a, transport=self.net)
        sync_client.sync_once(b, transport=self.net)
        self.assertEqual(len(self.lines(b)), 1)

    def test_unknown_kind_is_shown_as_stored_and_duplicate_has_label(self):
        store = self.open("kinds")
        task = store.add_manual("보고서", "2026-12-24")
        with store._write() as db:
            alert_inbox.add(db, task, "새 종류", "보고서", "", "2026-12-24T00:00:00.0000000Z", "delivered")
        self.assertEqual({line["kind"] for line in alert_inbox.entries(store._connection)}, {"새 종류"})
        self.assertEqual(alert_inbox.KIND_LABELS.get("duplicate"), "중복 의심")
        self.assertEqual(alert_inbox.KIND_LABELS.get("모르는 종류", "모르는 종류"), "모르는 종류")

    def test_apply_bundle_reports_created_tasks(self):
        a, b = self.open("src"), self.open("dst")
        task = a.add_manual("보고서", "2026-12-24")
        result = sync_journal.apply_bundle(b._connection, sync_journal.export_bundle(a._connection))
        self.assertEqual(len(result["created"]), 1)
        again = sync_journal.apply_bundle(b._connection, sync_journal.export_bundle(a._connection))
        self.assertEqual(again["created"], [])
        self.assertTrue(task)


class LastSeenTests(ServerCase):
    def seen(self):
        return self.devices()["PC A"]["last_seen_utc"]

    def test_last_seen_is_written_at_most_once_a_minute(self):
        clock = ["2026-12-19T10:00:00Z"]
        with mock.patch("server.store.now_utc", lambda: clock[0]):
            self.http.get("/v1/devices", headers=auth(self.pc_token))
            self.assertEqual(self.seen(), "2026-12-19T10:00:00Z")
            clock[0] = "2026-12-19T10:00:30Z"
            self.http.get("/v1/devices", headers=auth(self.pc_token))
            self.assertEqual(self.seen(), "2026-12-19T10:00:00Z")  # 60초 안에는 다시 쓰지 않는다
            clock[0] = "2026-12-19T10:01:00Z"
            self.http.get("/v1/devices", headers=auth(self.pc_token))
            self.assertEqual(self.seen(), "2026-12-19T10:01:00Z")

    def test_other_device_has_its_own_last_seen_and_unused_is_none(self):
        self.claim("phone", "폰")
        self.assertIsNone(self.devices()["폰"]["last_seen_utc"])

    def test_old_database_without_the_column_is_migrated(self):
        from server.store import ServerStore

        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        db = sqlite3.connect(folder / "server.sqlite3")
        db.execute("CREATE TABLE accounts(id TEXT PRIMARY KEY, created_utc TEXT NOT NULL)")
        db.execute("""CREATE TABLE devices(id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
            name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('pc','mobile','mcp')), token_hash TEXT NOT NULL UNIQUE,
            created_utc TEXT NOT NULL)""")
        db.commit()
        db.close()
        store = ServerStore(folder)
        account, device, token = store.create_account("PC")
        self.assertIsNone(store.devices(account)[0]["last_seen_utc"])
        self.assertEqual(store.authenticate(token)["id"], device)
        self.assertIsNotNone(store.devices(account)[0]["last_seen_utc"])


class DeviceKindTests(ServerCase):
    def test_claim_kind(self):
        self.claim(None, "옛 클라이언트")
        self.claim("pc", "두 번째 PC")
        self.claim("phone", "폰")
        found = self.devices()
        self.assertEqual([found[name]["kind"] for name in ("옛 클라이언트", "두 번째 PC", "폰")], ["pc", "pc", "mobile"])
        code = self.http.post("/v1/pairings", json={}, headers=auth(self.pc_token)).json()["code"]
        self.assertEqual(self.http.post("/v1/pairings/claim", json={"code": code, "kind": "tablet"}).status_code, 422)
        self.assertEqual(self.http.post("/v1/pairings/claim", json={"code": code, "kind": "phone"}).status_code, 200)  # 코드는 소모되지 않았다

    def test_kind_fixed_by_the_code_wins_over_the_claim(self):
        code = self.http.post("/v1/pairings", json={"kind": "phone"}, headers=auth(self.pc_token)).json()["code"]
        self.assertEqual(self.http.post("/v1/pairings/claim", json={"code": code, "name": "폰인 척 PC", "kind": "pc"}).status_code, 200)
        self.assertEqual(self.devices()["폰인 척 PC"]["kind"], "mobile")
        code = self.http.post("/v1/pairings", json={"kind": "pc"}, headers=auth(self.pc_token)).json()["code"]
        self.http.post("/v1/pairings/claim", json={"code": code, "name": "새 PC"})
        self.assertEqual(self.devices()["새 PC"]["kind"], "pc")
        self.assertEqual(self.http.post("/v1/pairings", json={"kind": "tablet"}, headers=auth(self.pc_token)).status_code, 422)


class PlanWriteTests(ServerCase):
    def plan(self, gid="plan-gid"):
        return dict(gid=gid, entity="alert_plan", op="upsert", fields=dict(items=[]))

    def test_only_pc_devices_write_alert_plan(self):
        second_pc = self.claim("pc")
        phone = self.claim("phone")
        for token, device, accepted in ((self.pc_token, "dev-a", 1), (second_pc, "dev-b", 1), (phone, "dev-c", 0)):
            bundle = dict(format=1, device=device, generation="g", changes=[dict(seq=1, hlc=FUTURE_HLC.format(device), **self.plan(device))])
            reply = self.push(token, bundle)
            self.assertEqual(reply["rejected"]["count"], 1 - accepted, device)
            self.assertEqual(reply["accepted_through"], 1)
        rows = self.http.get("/v1/changes?after=0", headers=auth(self.claim("pc"))).json()["bundles"]
        self.assertEqual({b["device"] for b in rows}, {"dev-a", "dev-b"})  # 휴대폰 것은 로그에 없다
        reply = self.push(phone, dict(format=1, device="dev-c", generation="g", changes=[dict(seq=1, hlc=FUTURE_HLC.format("c"), **self.plan("c"))]))
        self.assertEqual(reply["rejected"]["items"], [dict(gid="c", entity="alert_plan", field=None, reason=reply["rejected"]["items"][0]["reason"])])


class PhoneWriteTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.pc, self.task, self.alert = self.seed_pc_task()
        self.phone = self.claim("phone", "폰")

    def title_on_server(self):
        return self.server_rows("SELECT title FROM tasks")

    def test_phone_can_complete_a_task_and_snooze_an_alert(self):
        reply = self.push(self.phone, phone_bundle(
            dict(gid=self.task, entity="task", op="upsert", fields={"tasks.completed_at": "2026-12-24T01:00:00Z"}),
            dict(gid=self.alert, entity="alert", op="upsert", fields={"state": "snoozed", "snooze_until_utc": "2026-12-24T02:00:00Z"})))
        self.assertEqual(reply["rejected"], dict(count=0, items=[]))
        self.assertEqual(reply["applied"], 2)
        self.assertEqual(self.server_rows("SELECT completed_at FROM tasks"), [("2026-12-24T01:00:00Z",)])
        self.assertEqual(self.server_rows("SELECT state,snooze_until_utc FROM alert_inbox"), [("snoozed", "2026-12-24T02:00:00Z")])
        self.assertTrue(sync_client.sync_once(self.pc, transport=self.net)["ok"])  # PC가 받는다
        self.assertEqual(self.pc._connection.execute("SELECT completed_at FROM tasks").fetchone()[0], "2026-12-24T01:00:00Z")

    def test_phone_cannot_edit_title_create_delete_or_touch_other_entities(self):
        reply = self.push(self.phone, phone_bundle(
            dict(gid=self.task, entity="task", op="upsert", fields={"tasks.title": "바꿈", "tasks.completed_at": "2026-12-24T01:00:00Z",
                                                                     "task_deadlines.due_date": "2030-01-01"}),
            dict(gid="brand-new-gid", entity="task", op="upsert", fields={"tasks.title": "새 업무", "tasks.created_at": "2026-12-24T00:00:00Z"}),
            dict(gid=self.task, entity="task", op="delete", fields={}),
            dict(gid=self.alert, entity="alert", op="delete", fields={}),
            dict(gid=self.alert, entity="alert", op="upsert", fields={"title": "바꿈", "state": "done"}),
            dict(gid="cat-gid", entity="category", op="upsert", fields={"name": "x"})))
        rejected = reply["rejected"]
        self.assertEqual(rejected["count"], 7)
        pairs = {(item["entity"], item["field"]) for item in rejected["items"]}
        self.assertEqual(pairs, {("task", "tasks.title"), ("task", "task_deadlines.due_date"), ("task", None), ("alert", None),
                                 ("alert", "title"), ("category", None)})
        self.assertTrue(all(item["reason"] for item in rejected["items"]))
        self.assertEqual(self.title_on_server(), [("보고서",)])  # 제목·삭제·새 업무 모두 반영되지 않았다
        self.assertEqual(self.server_rows("SELECT completed_at FROM tasks"), [("2026-12-24T01:00:00Z",)])  # 허용된 필드만 적용
        self.assertEqual(self.server_rows("SELECT state FROM alert_inbox"), [("done",)])
        self.assertEqual(self.server_rows("SELECT COUNT(*) FROM tasks"), [(1,)])
        bundles = self.http.get("/v1/changes?after=0", headers=auth(self.pc_token)).json()["bundles"]
        relayed = [change for bundle in bundles if bundle["device"] == "phone-device" for change in bundle["changes"]]
        self.assertEqual(sorted(len(change["fields"]) for change in relayed), [1, 1])  # 로그에는 허용된 필드만 남는다

    def test_rejected_items_are_capped_but_counted(self):
        changes = [dict(gid=f"new-{index}", entity="task", op="upsert", fields={"tasks.title": "x"}) for index in range(30)]
        reply = self.push(self.phone, phone_bundle(*changes))
        self.assertEqual(reply["rejected"]["count"], 30)
        self.assertEqual(len(reply["rejected"]["items"]), 20)
        self.assertEqual(reply["accepted_through"], 30)

    def test_pc_writes_are_not_limited_and_reply_has_empty_rejected(self):
        self.pc._connection.execute("UPDATE tasks SET title='PC가 바꿈'")
        reply = self.push(self.pc_token, sync_journal.export_bundle(self.pc._connection))
        self.assertEqual(reply["rejected"], dict(count=0, items=[]))
        self.assertEqual(self.title_on_server(), [("PC가 바꿈",)])


if __name__ == "__main__":
    unittest.main()
