"""TypeScript 휴대폰 앱과 나눌 동기화 시험 자료(tests/fixtures/sync/*.json).

실제 코드(export_bundle, 서버 TestClient)로 시각·기기 ID·전역 ID를 고정해 만든다. 시험은 메모리에서 다시 만들어 파일과 비교한다.
형식을 일부러 바꿨다면 `REGENERATE=1 python -m pytest tests/test_sync_fixtures.py`로 파일을 다시 쓴다.
"""
import itertools
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient
    HAVE_FASTAPI = True
except ImportError:
    HAVE_FASTAPI = False

from schedule_helper import alert_inbox, sync_journal
from schedule_helper.desktop_store import DesktopStore

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sync"
NOW = datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc)  # 2026-12-16 10:00 KST
NOW_MS = int(NOW.timestamp() * 1000)
PC_DEVICE = "0" * 31 + "a"
PHONE_DEVICE = "0" * 31 + "b"
SETUP = "setup-token-" + "x" * 40


def _dump(value):
    return json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def _build_pc(folder):
    """업무 2건과 알림함 1건을 가진 PC의 묶음. 반환: (묶음, 업무 gid 2개, 알림 gid)."""
    counter = itertools.count(1)
    with mock.patch.object(sync_journal, "uuid4", lambda: UUID(int=next(counter))), \
            mock.patch("schedule_helper.sync_journal.time.time", lambda: NOW_MS / 1000), \
            mock.patch("schedule_helper.display_text._override", lambda: NOW.date()):
        store = DesktopStore(Path(folder) / "pc.sqlite3", product_profile=True)
        try:
            db = store._connection
            db.execute("UPDATE sync_meta SET value=? WHERE key='device_id'", (PC_DEVICE,))
            db.execute("UPDATE sync_meta SET value=? WHERE key='generation'", ("fixture-generation",))
            db.execute("UPDATE sync_meta SET value=? WHERE key='hlc'", (sync_journal._stamp(0, 0, PC_DEVICE),))
            first = store.add_manual("보고서 제출", "2026-12-17", due_time="17:00")
            second = store.add_manual("자료 정리", "2026-12-18")
            for task in (first, second):
                db.execute("UPDATE tasks SET created_at=? WHERE id=?", ("2026-12-15T00:00:00.000000+00:00", task))
            alert_inbox.add(db, first, "마감 초과", "보고서 제출", "마감이 지났습니다", "2026-12-15T08:00:00.0000000Z", "missed",
                            now=NOW)
            db.execute("UPDATE alert_inbox SET created_utc='2026-12-16T01:00:00.0000000Z'")
            for index, (entity, key) in enumerate(db.execute("SELECT entity,local_key FROM sync_dirty ORDER BY entity,local_key").fetchall()):
                db.execute("UPDATE sync_dirty SET changed_ms=? WHERE entity=? AND local_key=?", (NOW_MS + index, entity, key))
            bundle = sync_journal.export_bundle(db, now_utc=NOW)
            gids = [sync_journal.gid_for_task(db, first), sync_journal.gid_for_task(db, second),
                    sync_journal.gid_for(db, "alert", db.execute("SELECT id FROM alert_inbox").fetchone()[0])]
        finally:
            store.close()
    return bundle, gids


def build_fixtures():
    from server.app import create_app

    with tempfile.TemporaryDirectory() as folder:
        bundle, (task_a, task_b, alert) = _build_pc(folder)
        plan = next(change for change in bundle["changes"] if change["entity"] == "alert_plan")
        phone = dict(format=1, device=PHONE_DEVICE, generation="fixture-phone-generation", changes=[
            dict(seq=1, gid=task_a, entity="task", op="upsert", fields={"tasks.completed_at": "2026-12-16T02:00:00Z"},
                 hlc=f"{NOW_MS + 60000:013d}-0000-{PHONE_DEVICE}"),
            dict(seq=2, gid=alert, entity="alert", op="upsert", fields={"state": "snoozed", "snooze_until_utc": "2026-12-16T03:00:00Z"},
                 hlc=f"{NOW_MS + 60001:013d}-0000-{PHONE_DEVICE}"),
            dict(seq=3, gid=task_b, entity="task", op="upsert", fields={"tasks.title": "휴대폰이 바꾼 제목"},
                 hlc=f"{NOW_MS + 60002:013d}-0000-{PHONE_DEVICE}"),
            dict(seq=4, gid="0" * 31 + "c", entity="task", op="upsert", fields={"tasks.title": "휴대폰이 만든 업무"},
                 hlc=f"{NOW_MS + 60003:013d}-0000-{PHONE_DEVICE}"),
            dict(seq=5, gid=task_b, entity="task", op="delete", fields={}, hlc=f"{NOW_MS + 60004:013d}-0000-{PHONE_DEVICE}")])
        headers = lambda token: {"Authorization": f"Bearer {token}"}  # noqa: E731
        with TestClient(create_app(Path(folder) / "data", SETUP)) as http:
            created = http.post("/v1/accounts", json={"name": "PC"}, headers=headers(SETUP)).json()
            pc = created["token"]

            def claim(kind):
                code = http.post("/v1/pairings", json={}, headers=headers(pc)).json()["code"]
                return http.post("/v1/pairings/claim", json={"code": code, "name": kind, "kind": kind}).json()["token"]

            posted = http.post("/v1/changes", json=bundle, headers=headers(pc))
            assert posted.status_code == 200, posted.text
            changes_reply = http.get("/v1/changes?after=0", headers=headers(claim("pc"))).json()
            write_reply = http.post("/v1/changes", json=phone, headers=headers(claim("phone")))
            assert write_reply.status_code == 200, write_reply.text
        return {
            "bundle.json": bundle,
            "changes_reply.json": changes_reply,
            "alert_plan_record.json": plan,
            "phone_write_bundle.json": phone,
            "phone_write_reply.json": write_reply.json(),
        }


@unittest.skipUnless(HAVE_FASTAPI, "fastapi/httpx not installed")
class FixtureTests(unittest.TestCase):
    def test_fixtures_match_the_code(self):
        built = build_fixtures()
        if os.environ.get("REGENERATE") == "1":
            FIXTURES.mkdir(parents=True, exist_ok=True)
            for name, value in built.items():
                (FIXTURES / name).write_text(_dump(value), encoding="utf-8", newline="\n")
        for name, value in built.items():
            with self.subTest(name):
                path = FIXTURES / name
                self.assertTrue(path.exists(), f"{name} 없음: REGENERATE=1로 만드세요.")
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")), json.loads(_dump(value)),
                                 f"{name}이 코드와 다릅니다. 의도한 변경이면 REGENERATE=1로 다시 쓰세요.")

    def test_build_is_deterministic_and_phone_reply_shape(self):
        first, second = build_fixtures(), build_fixtures()
        self.assertEqual(_dump(first), _dump(second))
        reply = first["phone_write_reply.json"]
        self.assertEqual(reply["rejected"]["count"], 3)
        self.assertEqual({(item["entity"], item["field"]) for item in reply["rejected"]["items"]}, {("task", "tasks.title"), ("task", None)})
        self.assertEqual(reply["applied"], 2)
        self.assertEqual({change["entity"] for bundle in first["changes_reply.json"]["bundles"] for change in bundle["changes"]},
                         {"task", "alert", "alert_plan"})


if __name__ == "__main__":
    unittest.main()
