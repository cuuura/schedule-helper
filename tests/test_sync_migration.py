"""기존 로컬 사용자의 서버 이관 (docs/qa/SYNC-PHASE2.md '이관'): 다시 올리기, 나눠 올리기, 진행 표시, 합류."""

import sqlite3
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from schedule_helper import sync_client, sync_journal
from schedule_helper.task_semantics import save_memo

try:
    from tests.test_sync_client import SETUP, URL, ClientCase, connect, join, sync_once
except ImportError:
    from test_sync_client import SETUP, URL, ClientCase, connect, join, sync_once


def rows(db, sql):
    return sorted(tuple(row) for row in db.execute(sql).fetchall())


def memo(store, task, text):
    with store._write() as db:
        save_memo(db, task, text)


def bulk_tasks(store, count):
    db = store._connection
    db.execute("BEGIN")
    db.executemany("INSERT INTO tasks(title,created_at) VALUES (?,?)",
                   ((f"대량 업무 {number:05d}", "2030-01-01T00:00:00+00:00") for number in range(count)))
    db.commit()


def add_category(store, name):
    db = store._connection
    return db.execute("INSERT INTO work_categories(name,color,sort_order,show_calendar,show_board,archived) "
                      "VALUES (?,'#123456',9,1,1,0)", (name,)).lastrowid


def categorize(store, task, category):
    name = store._connection.execute("SELECT name FROM work_categories WHERE id=?", (category,)).fetchone()[0]
    # 앱과 같이 진행판 행의 분류 이름을 바꾼다(work_category_tasks는 트리거가 맞춘다)
    store._connection.execute("INSERT INTO task_board(task_id,state,category) VALUES (?,'할 일',?) "
                              "ON CONFLICT(task_id) DO UPDATE SET category=excluded.category", (task, name))


CATEGORY_OF = ("SELECT t.title,c.name FROM tasks t JOIN work_category_tasks w ON w.task_id=t.id "
               "JOIN work_categories c ON c.id=w.category_id")
MEMOS = "SELECT t.title,m.memo FROM tasks t JOIN task_memo m ON m.task_id=t.id"


class Migration(ClientCase):
    def account(self, token_from):
        """이미 연결한 PC의 토큰으로 같은 계정의 연결 코드를 만든다."""
        token = sync_client.unprotect_token(token_from.get_setting("sync_token"))
        return self.http.post("/v1/pairings", json={"kind": "pc"}, headers={"Authorization": f"Bearer {token}"}).json()["code"]

    def server_db(self, store):
        path = self.data / "workspaces" / f"{store.get_setting('sync_account_id')}.sqlite3"
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        return db

    def test_new_server_gets_everything_after_switching(self):
        a = self.open("a")
        connect(a, self.net)
        task = a.add_manual("업무 하나", "2030-05-01")
        memo(a, task, "메모")
        categorize(a, task, add_category(a, "내 분류"))
        a.set_setting("work_end", "17:30")
        gone = a.add_manual("지운 업무", "2030-05-02")
        sync_once(a, self.net)
        a._connection.execute("DELETE FROM task_board WHERE task_id=?", (gone,))
        a._connection.execute("DELETE FROM task_plan WHERE task_id=?", (gone,))
        a._connection.execute("DELETE FROM task_deadlines WHERE task_id=?", (gone,))
        a._connection.execute("DELETE FROM tasks WHERE id=?", (gone,))
        sync_once(a, self.net)
        gid = sync_journal.gid_for_task(a._connection, task)

        sync_client.disconnect(a)
        connect(a, self.net)  # 새 계정 = 빈 서버
        self.assertIsNone(sync_once(a, self.net)["error"])
        server = self.server_db(a)
        self.assertEqual(rows(server, "SELECT title FROM tasks"), [("업무 하나",)])
        self.assertEqual(rows(server, MEMOS), [("업무 하나", "메모")])
        self.assertEqual(rows(server, CATEGORY_OF), [("업무 하나", "내 분류")])
        self.assertEqual(rows(server, "SELECT value FROM settings WHERE key='work_end'") if rows(
            server, "SELECT 1 FROM sqlite_master WHERE name='settings'") else [("17:30",)], [("17:30",)])
        self.assertEqual(sync_journal.gid_for_task(a._connection, task), gid)  # 같은 항목은 같은 ID
        self.assertEqual(rows(server, "SELECT field FROM sync_shadow WHERE field='@deleted'"), [])  # 삭제는 보내지 않는다
        self.assertEqual(sync_client.status(a)["pending"], 0)

    def test_resend_all_keeps_identity_and_local_tombstones(self):
        a = self.open("a")
        keep, gone = a.add_manual("남는 업무", "2030-05-01"), a.add_manual("지운 업무", "2030-05-02")
        db = a._connection
        sync_journal.acknowledge(db, sync_journal.export_bundle(db)["changes"][-1]["seq"])
        for table in ("task_board", "task_plan", "task_deadlines"):
            db.execute(f"DELETE FROM {table} WHERE task_id=?", (gone,))
        db.execute("DELETE FROM tasks WHERE id=?", (gone,))
        sync_journal.acknowledge(db, sync_journal.export_bundle(db)["changes"][-1]["seq"])
        before = (sync_journal._meta(db, "device_id"), sync_journal.gid_for_task(db, keep))
        sync_journal.resend_all(db)
        changes = sync_journal.export_bundle(db)["changes"]
        self.assertFalse([c for c in changes if c["op"] == "delete"])
        self.assertEqual([c["fields"]["tasks.title"] for c in changes if c["entity"] == "task"], ["남는 업무"])
        self.assertEqual((sync_journal._meta(db, "device_id"), sync_journal.gid_for_task(db, keep)), before)
        self.assertTrue(db.execute("SELECT 1 FROM sync_shadow WHERE field='@deleted'").fetchone())

    def test_batches_keep_references_and_resume_after_failure(self):
        a = self.open("a")
        first = a.add_manual("앞 업무", "2030-05-01")
        later = a.add_manual("뒤 업무", "2030-05-02")
        a._connection.execute("UPDATE task_plan SET anchor_task=? WHERE task_id=?", (later, first))  # 뒤 번호를 가리킨다
        categorize(a, first, add_category(a, "내 분류"))
        connect(a, self.net)
        posts = []

        def flaky(method, url, headers, body):
            if method == "POST" and url.endswith("/v1/changes"):
                posts.append(len(body["changes"]))
                if len(posts) == 3:
                    raise sync_client.SyncError("끊김")
            return self.net(method, url, headers, body)

        with mock.patch.object(sync_client, "BATCH_CHANGES", 1):
            result = sync_client.sync_once(a, transport=flaky)
            self.assertEqual((result["error"], result["sent"]), ("끊김", 2))
            state = sync_client.status(a)
            self.assertGreater(state["pending"], 0)
            self.assertEqual(state["upload_total"], state["pending"] + 2)
            self.assertFalse(state["upload_done"])
            self.assertIsNone(sync_once(a, self.net)["error"])
        state = sync_client.status(a)
        self.assertEqual((state["pending"], state["upload_done"]), (0, True))
        server = self.server_db(a)
        anchor = ("SELECT t.title,o.title FROM tasks t JOIN task_plan p ON p.task_id=t.id JOIN tasks o ON o.id=p.anchor_task")
        self.assertEqual(rows(server, anchor), [("앞 업무", "뒤 업무")])
        self.assertEqual(rows(server, CATEGORY_OF), [("앞 업무", "내 분류")])
        sync_once(a, self.net)  # 완료 안내는 다음 성공한 동기화까지만
        self.assertEqual(sync_client.status(a)["upload_total"], 0)

    def test_batches_are_limited_by_encoded_size(self):
        changes = [dict(seq=n, fields={"x": "가" * 100}) for n in range(1, 11)]
        with mock.patch.object(sync_client, "BATCH_BYTES", 700):
            batches = sync_client.split_batches(changes)
        self.assertGreater(len(batches), 1)
        self.assertEqual([c["seq"] for batch in batches for c in batch], list(range(1, 11)))
        self.assertTrue(all(sum(map(sync_client._size, batch)) <= 700 for batch in batches))
        with mock.patch.object(sync_client, "BATCH_BYTES", 10):
            self.assertEqual([len(batch) for batch in sync_client.split_batches(changes)], [1] * 10)

    def test_single_oversize_change_reports_name_and_stops(self):
        a = self.open("a")
        connect(a, self.net)
        task = a.add_manual("아주 큰 업무", "2030-05-01")
        memo(a, task, "가" * 2000)
        with mock.patch.object(sync_client, "BATCH_BYTES", 100), mock.patch.object(sync_client, "SERVER_MAX_BYTES", 3000):
            result = sync_once(a, self.net)
        self.assertIn("업무 '아주 큰 업무'", result["error"])
        self.assertIn("8MB", result["error"])
        self.assertGreater(sync_client.status(a)["pending"], 0)

    def test_large_workspace_uploads_in_batches_and_second_pc_gets_all(self):
        a = self.open("a")
        bulk_tasks(a, 3000)
        connect(a, self.net)
        started = time.monotonic()
        result = sync_once(a, self.net)
        print(f"\n3000 tasks uploaded in {len(self.net.sent)} batches, {time.monotonic() - started:.1f}s")
        self.assertIsNone(result["error"])
        self.assertGreaterEqual(len(self.net.sent), 6)
        self.assertLessEqual(max(self.net.sent), sync_client.BATCH_CHANGES)
        server = self.server_db(a)
        self.assertEqual(server.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 3000)
        b = self.open("b")
        join(b, self.account(a), self.net)
        started = time.monotonic()
        self.assertIsNone(sync_once(b, self.net)["error"])
        print(f"second PC snapshot {time.monotonic() - started:.1f}s")
        self.assertEqual(rows(b._connection, "SELECT title FROM tasks"), rows(a._connection, "SELECT title FROM tasks"))

    def test_pc_with_local_data_joins_existing_account(self):
        a = self.open("a")
        task = a.add_manual("공통 업무", "2030-05-01")
        categorize(a, task, add_category(a, "공통 분류"))
        a.set_setting("work_end", "17:00")
        connect(a, self.net)
        sync_once(a, self.net)

        b = self.open("b")
        add_category(b, "B만의 분류")
        same = b.add_manual("공통 업무", "2030-05-01")  # 서버에 올리기 전에 따로 입력한 같은 업무
        own = b.add_manual("B 업무", "2030-05-03")
        categorize(b, same, add_category(b, "공통 분류"))
        categorize(b, own, b._connection.execute("SELECT id FROM work_categories WHERE name='공통 분류'").fetchone()[0])
        b.set_setting("work_end", "18:00")
        join(b, self.account(a), self.net)
        for store in (b, a, b):
            self.assertIsNone(sync_once(store, self.net)["error"])
        server = self.server_db(a)
        for db in (a._connection, b._connection, server):
            names = [name for (name,) in db.execute("SELECT name FROM work_categories")]
            self.assertEqual(len(names), len(set(names)), names)
            self.assertIn("B만의 분류", names)
            # 업무에는 자연 키가 없어 따로 입력한 같은 업무는 둘 다 남는다(알림함의 '중복 의심')
            self.assertEqual(rows(db, "SELECT title FROM tasks"), [("B 업무",), ("공통 업무",), ("공통 업무",)])
            self.assertEqual(rows(db, CATEGORY_OF),
                             [("B 업무", "공통 분류"), ("공통 업무", "공통 분류"), ("공통 업무", "공통 분류")])
        # 설정처럼 ID가 같은 항목은 계정의 값이 이긴다
        self.assertEqual((a.get_setting("work_end"), b.get_setting("work_end")), ("17:00", "17:00"))
        self.assertTrue(b._connection.execute("SELECT 1 FROM alert_inbox WHERE title='공통 업무'").fetchone())

    def test_rejoin_same_account_does_not_duplicate_or_resurrect(self):
        a = self.open("a")
        connect(a, self.net)
        a.add_manual("남는 업무", "2030-05-01")
        gone = a.add_manual("지울 업무", "2030-05-02")
        sync_once(a, self.net)
        code = self.account(a)
        sync_client.disconnect(a)
        for table in ("task_board", "task_plan", "task_deadlines"):
            a._connection.execute(f"DELETE FROM {table} WHERE task_id=?", (gone,))
        a._connection.execute("DELETE FROM tasks WHERE id=?", (gone,))
        join(a, code, self.net)
        self.assertIsNone(sync_once(a, self.net)["error"])
        for db in (a._connection, self.server_db(a)):
            self.assertEqual(rows(db, "SELECT title FROM tasks"), [("남는 업무",)])


del ClientCase  # 다른 파일의 시험 기반 클래스를 여기서 다시 모으지 않는다

if __name__ == "__main__":
    unittest.main()
