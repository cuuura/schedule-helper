from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore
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
            self.assertEqual(selection.path, restored)
            with DesktopStore(selection.path) as store:
                self.assertEqual(store.tasks()[0]["due"], "2028-02-29")
        with working_database(self.original, explicit=self.original) as selection:
            self.assertEqual(selection.path, self.original)
            self.assertIsNone(selection.adopt)
        with working_database(self.original) as selection:
            self.assertEqual(selection.path, restored)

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


if __name__ == "__main__":
    unittest.main()
