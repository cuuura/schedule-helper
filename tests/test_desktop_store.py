import gzip
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.store import TaskStore


FIXTURE = Path(__file__).with_name("fixtures") / "csharp-v071.sqlite3.gz"
PNG = b"\x89PNG\r\n\x1a\nfixture bytes"


def proposal(title, due=None, status="none", evidence=None):
    return {"title": title, "due_date": due, "date_status": status, "date_evidence": evidence}


class DesktopStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "schedule.sqlite3"

    def test_csharp_v071_reads_without_migration_and_replays_existing_receipt(self):
        original = gzip.decompress(FIXTURE.read_bytes())
        self.path.write_bytes(original)
        with DesktopStore(self.path) as store:
            self.assertIsNone(store.migration_backup)
            self.assertEqual([(row["id"], row["status"], row["due"]) for row in store.tasks()],
                             [(1, "기다리는 중", "2028-02-29"), (2, "끝남", None)])
            self.assertEqual(store.linked_sources(1)[0]["number"], "실습-2028-1")
            self.assertEqual(store.source(1)["proposals"][0],
                             {"title": "시설 점검표 제출", "due_date": "2028-02-29", "date_status": "explicit",
                              "date_evidence": "마감 2028년 2월 29일", "approved": True, "position": 0})
            self.assertTrue(store.source(2)["has_receipt"])
        self.assertEqual(self.path.read_bytes(), original)
        with DesktopStore(self.path) as store:
            self.assertEqual(store.replay_receipt(2), "applied")
            self.assertEqual(store.approve(2, [0]), 1)
            self.assertEqual(store.approve(2, [0]), 0)
            self.assertEqual([row["id"] for row in store.tasks()], [1, 2, 4])
            self.assertEqual(store.linked_sources(4)[0]["id"], 2)
        with DesktopStore(self.path, read_only=True) as store:
            self.assertEqual(store.tasks()[-1]["title"], "가상 자료 검토")

    def test_legacy_upgrade_snapshots_before_changes_including_wal(self):
        legacy = TaskStore(self.path)
        try:
            legacy._connection.execute("PRAGMA journal_mode=WAL")
            old = legacy.add("기존 데이터")
            with DesktopStore(self.path) as store:
                self.assertEqual(store.tasks()[0]["id"], old.id)
                self.assertIsNotNone(store.migration_backup)
                with closing(sqlite3.connect(store.migration_backup)) as backup:
                    self.assertEqual(backup.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                    self.assertEqual(backup.execute("SELECT id,title FROM tasks").fetchall(), [(old.id, old.title)])
                    self.assertNotIn("scheduled_utc", [r[1] for r in backup.execute("PRAGMA table_info(tasks)")])
                backup_path = store.migration_backup
            with DesktopStore(self.path) as reopened:
                self.assertIsNone(reopened.migration_backup)
                self.assertEqual(reopened.tasks()[0]["title"], old.title)
            self.assertEqual(len(list(self.path.parent.glob("*.pre-python-migration-*.sqlite3"))), 1)
            self.assertTrue(backup_path.exists())
        finally:
            legacy._connection.close()

    def test_source_revisions_and_partial_approval_transaction(self):
        with DesktopStore(self.path) as store:
            source = store.create_source("원본", [("image/png", PNG)], "메모")
            self.assertTrue(store.save_receipt(source, "{잘못된 응답", 0))
            self.assertTrue(store.append_source(source, "추가 원문"))
            self.assertEqual(store.replay_receipt(source), "missing")
            self.assertFalse(store.save_receipt(source, "{}", 0))
            self.assertTrue(store.save_receipt(source, "{형식 오류", 1))
            self.assertEqual(store.replay_receipt(source, 1), "rejected")
            self.assertTrue(store.source(source)["failed"])
            proposed = [proposal("제출", "2028-02-29", "explicit", "원문 날짜"),
                        proposal("후속 점검", "2028-03-01", "inferred", "다음 날")]
            self.assertTrue(store.save_receipt(source, json.dumps({"tasks": proposed}), 1))
        with DesktopStore(self.path) as store:
            self.assertEqual(store.replay_receipt(source, 1), "applied")
            self.assertEqual(store.source(source)["images"], [("image/png", PNG)])
            with self.assertRaises(ValueError):
                store.approve(source, [0, 1])
            self.assertEqual(store.tasks(), [])
            self.assertEqual(store.approve(source, [0, 0]), 1)
            self.assertEqual(store.source(source)["state"], "ready")
            self.assertEqual(store.approve(source, [0]), 0)
            self.assertEqual(store.approve(source, [1], {1: None}), 1)
            self.assertEqual(store.approve(source, [0, 1]), 0)
            self.assertEqual([row["due"] for row in store.tasks()], ["2028-02-29", None])

    def test_reference_and_source_deletion_are_revision_scoped(self):
        with DesktopStore(self.path) as store:
            source = store.create_source("참고 자료")
            raw = json.dumps({"tasks": [], "no_action_required": "참고용으로 표시된 자료입니다."})
            self.assertTrue(store.save_receipt(source, raw, 0))
            self.assertEqual(store.replay_receipt(source), "applied")
            self.assertEqual(store.source(source)["no_action_required"], "참고용으로 표시된 자료입니다.")
            self.assertTrue(store.dismiss_source(source))
            self.assertIsNone(store.source(source)["no_action_required"])
            self.assertEqual(store.tasks(), [])

    def test_manual_tasks_validate_dates_and_keep_completed_timestamp(self):
        with DesktopStore(self.path) as store:
            task = store.add_manual("시설 점검표", "2028-02-29")
            with self.assertRaises(ValueError):
                store.add_manual("유효하지 않은 날짜", "2026-02-29")
            self.assertTrue(store.set_status(task, "하는 중"))
            self.assertTrue(store.set_status(task, "끝남"))
            completed = store.tasks()[0]["completed_utc"]
            self.assertTrue(store.set_status(task, "완료"))
            self.assertEqual(store.tasks()[0]["completed_utc"], completed)
            self.assertTrue(store.set_status(task, "할 일"))
            self.assertIsNone(store.tasks()[0]["completed_utc"])


if __name__ == "__main__":
    unittest.main()
