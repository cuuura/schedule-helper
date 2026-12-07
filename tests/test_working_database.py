from contextlib import closing
import gzip
from pathlib import Path
import sqlite3
import tempfile
import unittest

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore
from schedule_helper.store import TaskStore
from schedule_helper.working_database import working_database


class WorkingDatabaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.original = self.root / "tasks.sqlite3"
        self.backup = self.root / "backup.sqlite3"
        with DesktopStore(self.original) as store:
            store.add_manual("현재 업무")
        with DesktopStore(self.backup) as store:
            store.add_manual("복원 업무", "2028-02-29")

    def test_adopt_a_verified_copy_on_next_startup_without_overwriting_original(self):
        original = self.original.read_bytes()
        backup = self.backup.read_bytes()
        restored = self.root / "restored.sqlite3"
        with working_database(self.original) as selection:
            self.assertEqual(selection.path, self.original)
            with DesktopStore(selection.path) as store:
                PlanningStore.copy_database(self.backup, restored)
                selection.adopt(restored)
                self.assertEqual(store.tasks()[0]["title"], "현재 업무")
            with self.assertRaises(OSError):
                with working_database(self.original):
                    self.fail("ordinary sessions must serialize their database choice")
        self.assertEqual(original, self.original.read_bytes())
        self.assertEqual(backup, self.backup.read_bytes())
        with working_database(self.original) as selection:
            self.assertEqual(selection.path, self.original)  # the restored copy replaced the workspace at this start
            self.assertIn("복원한 업무 파일로 시작", selection.notice)
            with DesktopStore(selection.path) as store:
                self.assertEqual(store.tasks()[0]["due"], "2028-02-29")
        with working_database(self.original, explicit=self.original) as selection:
            self.assertEqual(selection.path, self.original)
            self.assertIsNone(selection.adopt)
        with working_database(self.original) as selection:
            self.assertEqual(selection.path, self.original)

    def test_locked_or_invalid_copy_cannot_replace_ordinary_choice(self):
        bad = self.root / "bad.sqlite3"
        bad.write_bytes(b"not a database")
        with working_database(self.original) as selection:
            with working_database(self.original, explicit=self.backup):
                with self.assertRaises(OSError):
                    selection.adopt(self.backup)
            with self.assertRaises(ValueError):
                selection.adopt(bad)
        self.assertFalse((self.root / "working-database.json").exists())
        with working_database(self.original) as selection:
            self.assertEqual(selection.path, self.original)

    def test_invalid_calendar_row_is_rejected_without_publishing_copy(self):
        with closing(sqlite3.connect(self.backup)) as database:
            database.execute("UPDATE task_deadlines SET due_date='2028-02-30'")
            database.commit()
        destination = self.root / "failed-restore.sqlite3"
        with self.assertRaises(ValueError):
            PlanningStore.copy_database(self.backup, destination)
        self.assertFalse(destination.exists())

    def test_incompatible_workspace_table_cannot_be_published_or_selected(self):
        with closing(sqlite3.connect(self.backup)) as database:
            database.execute("DROP TABLE task_plan")
            database.execute("CREATE TABLE task_plan(task_id INTEGER PRIMARY KEY, internal_due TEXT)")
            self.assertEqual(database.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            database.commit()
        destination = self.root / "failed-schema.sqlite3"
        with self.assertRaisesRegex(ValueError, "task_plan.due_time"):
            PlanningStore.copy_database(self.backup, destination)
        self.assertFalse(destination.exists())
        with working_database(self.original) as selection:
            with self.assertRaisesRegex(ValueError, "task_plan.due_time"):
                selection.adopt(self.backup)
        self.assertFalse((self.root / "working-database.json").exists())
        with working_database(self.original) as selection:
            self.assertEqual(selection.path, self.original)

    def test_invalid_notification_clock_cannot_be_published(self):
        with closing(sqlite3.connect(self.backup)) as database:
            self.assertEqual(database.execute("UPDATE task_plan SET due_time='25:00' WHERE task_id=1").rowcount, 1)
            database.commit()
        destination = self.root / "failed-clock.sqlite3"
        with self.assertRaises(ValueError):
            PlanningStore.copy_database(self.backup, destination)
        self.assertFalse(destination.exists())

    def test_malformed_workday_or_quiet_settings_leave_original_workspace_selected(self):
        original = self.original.read_bytes()
        for key, value in (("work_end", "corrupt-clock"), ("workday_override:2028-02-29", "short:24:00"),
                           ("workday_override:2028-02-30", "holiday"), ("notification_quiet_hours", "21:00/")):
            with self.subTest(key=key, value=value):
                with closing(sqlite3.connect(self.backup)) as database:
                    database.execute("DELETE FROM sample_settings WHERE key IN ('work_end','notification_quiet_hours') "
                                     "OR key GLOB 'workday_override:*'")
                    database.execute("INSERT INTO sample_settings(key,value) VALUES (?,?)", (key, value))
                    self.assertEqual(database.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                    database.commit()
                destination = self.root / "invalid-schedule.sqlite3"
                with self.assertRaisesRegex(ValueError, "설정"):
                    PlanningStore.copy_database(self.backup, destination)
                self.assertFalse(destination.exists())
                with working_database(self.original) as selection:
                    with self.assertRaisesRegex(ValueError, "설정"):
                        selection.adopt(self.backup)
                self.assertFalse((self.root / "working-database.json").exists())
                self.assertEqual(self.original.read_bytes(), original)

    def test_online_wal_snapshot_keeps_committed_original_and_pending_receipt(self):
        path = self.root / "receipt-snapshot.sqlite3"
        with DesktopStore(self.original) as store:
            self.assertEqual(store._connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            source = store.create_source("업무 원본", memo="확정 메모")
            self.assertTrue(store.save_receipt(source, '{"tasks":[],"no_action_required":"참고 자료"}'))
            with store._write() as transaction:
                transaction.execute("UPDATE ai_registration_requests SET memo='동시 편집' WHERE id=?", (source,))
                PlanningStore(store).backup(path)
            self.assertEqual(store.source(source)["memo"], "동시 편집")
        with DesktopStore(path) as snapshot:
            record = snapshot.source(source)
            self.assertEqual((record["input"], record["memo"]), ("업무 원본", "확정 메모"))
            self.assertTrue(record["has_receipt"])
            self.assertEqual(snapshot.replay_receipt(source), "applied")
            self.assertEqual(snapshot.source(source)["no_action_required"], "참고 자료")

    def test_restore_accepts_original_csharp_and_additive_legacy_schemas(self):
        csharp = self.root / "csharp.sqlite3"
        fixture = Path(__file__).with_name("fixtures") / "csharp-v071.sqlite3.gz"
        csharp.write_bytes(gzip.decompress(fixture.read_bytes()))
        restored = PlanningStore.copy_database(csharp, self.root / "restored-csharp.sqlite3")
        with DesktopStore(restored) as store:
            self.assertIsNone(store.migration_backup)
            self.assertEqual(store.linked_sources(1)[0]["number"], "실습-2028-1")
            self.assertTrue(store.source(2)["has_receipt"])

        legacy = self.root / "legacy.sqlite3"
        original = TaskStore(legacy)
        with closing(original._connection):
            task = original.add("이전 버전 업무")
        restored = PlanningStore.copy_database(legacy, self.root / "restored-legacy.sqlite3")
        with DesktopStore(restored) as store:
            self.assertIsNotNone(store.migration_backup)
            self.assertEqual(store.tasks()[0]["id"], task.id)
            self.assertEqual(store.tasks()[0]["title"], task.title)


if __name__ == "__main__":
    unittest.main()
