"""Old-data move: other spellings of the old folder, repair of a bare pointer, empty-database import, data-move.log."""
from contextlib import closing, ExitStack
import ctypes
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from schedule_helper import app_paths, profile_move
from schedule_helper.desktop_lock import database_lock
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.working_database import working_database


class MoveCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.local = self.root / "Local"
        self.local.mkdir()
        self.exe = self.root / "app"
        self.exe.mkdir()
        patcher = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.local)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(app_paths.ENV_HOME, None)
        app_paths._writable_cache.clear()
        self.addCleanup(app_paths._writable_cache.clear)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(app_paths, "frozen", lambda: True))
        stack.enter_context(mock.patch.object(app_paths, "executable_folder", lambda: self.exe))
        self.old = self.local / "ScheduleHelper"
        self.old_data = self.old / "data"
        self.old_db = self.old_data / "schedule.db"
        self.old_data.mkdir(parents=True)
        with DesktopStore(self.old_db, product_profile=True) as store:
            store.add_manual("옛 업무 하나")
            store.add_manual("옛 업무 둘")
        self.new_db = self.exe / "data" / "schedule.db"
        self.new_pointer = self.exe / "data" / "working-database.json"
        self.log_path = self.exe / "logs" / "data-move.log"

    def titles(self, path):
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            return sorted(row[0] for row in connection.execute("SELECT title FROM tasks"))

    def start(self, **options):
        with working_database(self.new_db, previous_root=app_paths.layout().previous_root, **options) as selection:
            return selection

    def old_pointer(self, location):
        (self.old_data / "working-database.json").write_text(json.dumps({"database": str(location)}), encoding="utf-8")

    def log_lines(self):
        if not self.log_path.is_file():
            return []
        return [line.split("\t") for line in self.log_path.read_text(encoding="utf-8").splitlines()]

    def assert_really_moved(self):
        selection = self.start()
        self.assertEqual(selection.path, self.new_db.resolve())
        self.assertTrue(self.new_db.is_file())
        self.assertEqual(self.titles(self.new_db), ["옛 업무 둘", "옛 업무 하나"])
        if self.new_pointer.exists():
            self.assertNotEqual(Path(json.loads(self.new_pointer.read_text(encoding="utf-8"))["database"]).resolve(),
                                self.old_db.resolve())
        return selection


class SpellingTests(MoveCase):
    def test_junction_spelling_of_the_old_folder_is_still_a_real_move(self):
        import _winapi
        junction = self.root / "Junction"
        try:
            _winapi.CreateJunction(str(self.old_data), str(junction))
        except OSError as error:
            self.skipTest(f"junction not available: {error}")
        self.old_pointer(junction / "schedule.db")
        selection = self.assert_really_moved()
        self.assertIn("옮겼습니다", selection.notice)
        self.assertTrue((self.old / app_paths.MOVED_MARKER).is_file())

    def test_short_8_3_spelling_of_the_old_folder_is_still_a_real_move(self):
        buffer = ctypes.create_unicode_buffer(1024)
        if not ctypes.windll.kernel32.GetShortPathNameW(str(self.old_db), buffer, 1024) or buffer.value == str(self.old_db):
            self.skipTest("no 8.3 short name for this folder")
        self.old_pointer(buffer.value)
        self.assert_really_moved()

    def test_upper_case_spelling_is_still_a_real_move(self):
        self.old_pointer(str(self.old_db).upper())
        self.assert_really_moved()

    def test_other_file_in_the_same_folder_stays_where_it_is(self):
        other = self.old_data / "other.db"
        with DesktopStore(other, product_profile=True) as store:
            store.add_manual("같은 폴더의 다른 DB")
        self.old_pointer(other)
        selection = self.start()
        self.assertEqual(selection.path, other.resolve())
        self.assertFalse(self.new_db.exists())
        self.assertEqual(json.loads(self.new_pointer.read_text(encoding="utf-8")), {"database": str(other)})

    def test_database_chosen_elsewhere_is_left_alone(self):
        custom = self.root / "mine" / "mine.db"
        custom.parent.mkdir()
        with DesktopStore(custom, product_profile=True) as store:
            store.add_manual("내가 고른 DB")
        self.old_pointer(custom)
        selection = self.start()
        self.assertEqual(selection.path, custom.resolve())
        self.assertFalse(self.new_db.exists())
        self.assertEqual(self.titles(custom), ["내가 고른 DB"])

    def test_same_path_helper(self):
        self.assertTrue(profile_move._same_path(self.old_db, Path(str(self.old_db).upper())))
        self.assertTrue(profile_move._same_path(self.old / "missing" / ".." / "x", self.old / "x"))
        self.assertFalse(profile_move._same_path(self.old_db, self.old_data / "other.db"))


class RepairTests(MoveCase):
    def mis_moved(self):
        self.new_pointer.parent.mkdir(parents=True)
        self.new_pointer.write_text(json.dumps({"database": str(self.old_db)}), encoding="utf-8")
        (self.old / app_paths.MOVED_MARKER).write_text("moved by an older release", encoding="utf-8")

    def test_pointer_only_state_is_repaired_and_the_old_copy_is_untouched(self):
        self.mis_moved()
        before = self.old_db.read_bytes()
        selection = self.start()
        self.assertEqual(selection.path, self.new_db.resolve())
        self.assertIn("다시 옮겼습니다", selection.notice)
        self.assertEqual(self.titles(self.new_db), ["옛 업무 둘", "옛 업무 하나"])
        self.assertEqual(json.loads(self.new_pointer.read_text(encoding="utf-8")), {"database": str(self.new_db.resolve())})
        self.assertEqual(self.old_db.read_bytes(), before)
        self.assertNotIn("moved by an older release", (self.old / app_paths.MOVED_MARKER).read_text(encoding="utf-8"))
        self.assertIn(("repair", "ok"), [(line[1], line[2]) for line in self.log_lines()])
        self.assertEqual(self.start().notice, "")  # settled: no second move

    def test_locked_old_database_does_not_block_the_start(self):
        self.mis_moved()
        with database_lock(self.old_db):
            # The old app is running: the repair gives up quietly and the start goes on with what the pointer says, which
            # only fails at the ordinary open of that (locked) file, not with a "could not move" error.
            with self.assertRaises(OSError) as raised:
                self.start()
        self.assertNotIn("옮기지 못했습니다", str(raised.exception))
        self.assertFalse(self.new_db.exists())
        self.assertEqual(json.loads(self.new_pointer.read_text(encoding="utf-8")), {"database": str(self.old_db)})
        self.assertIn(("repair", "fail"), [(line[1], line[2]) for line in self.log_lines()])
        selection = self.start()  # a later start with the old app closed repairs it
        self.assertEqual(selection.path, self.new_db.resolve())

    def test_pointer_to_a_database_elsewhere_is_not_repaired(self):
        custom = self.root / "mine.db"
        with DesktopStore(custom, product_profile=True) as store:
            store.add_manual("내가 고른 DB")
        self.new_pointer.parent.mkdir(parents=True)
        self.new_pointer.write_text(json.dumps({"database": str(custom)}), encoding="utf-8")
        (self.old / app_paths.MOVED_MARKER).write_text("moved", encoding="utf-8")
        self.assertEqual(self.start().path, custom.resolve())
        self.assertFalse(self.new_db.exists())

    def test_marker_without_pointer_or_database_still_moves_nothing(self):
        (self.old / app_paths.MOVED_MARKER).write_text("moved", encoding="utf-8")
        selection = self.start()
        self.assertTrue(selection.create)
        self.assertIn(("move-check", "skip"), [(line[1], line[2]) for line in self.log_lines()])


class ExistingFileTests(MoveCase):
    """Files the new app wrote before the move (logs, own backups) must never make the move fail."""

    def seed_old_log(self):
        (self.old / "logs").mkdir()
        (self.old / "logs" / "crash-native.log").write_text("old log, longer content\n", encoding="utf-8")

    def seed_new_log(self):
        new_log = self.exe / "logs" / "crash-native.log"
        new_log.parent.mkdir(parents=True, exist_ok=True)
        new_log.write_text("new", encoding="utf-8")
        return new_log

    def test_first_move_with_an_existing_new_log_succeeds(self):
        self.seed_old_log()
        new_log = self.seed_new_log()
        selection = self.assert_really_moved()
        self.assertIn("옮겼습니다", selection.notice)
        self.assertTrue((self.old / app_paths.MOVED_MARKER).is_file())
        self.assertEqual(new_log.read_text(encoding="utf-8"), "new")
        self.assertIn(("move", "skip"), [(line[1], line[2]) for line in self.log_lines()])

    def test_repair_with_an_existing_new_log_succeeds(self):
        self.seed_old_log()
        new_log = self.seed_new_log()
        self.new_pointer.parent.mkdir(parents=True, exist_ok=True)
        self.new_pointer.write_text(json.dumps({"database": str(self.old_db)}), encoding="utf-8")
        (self.old / app_paths.MOVED_MARKER).write_text("moved by an older release", encoding="utf-8")
        selection = self.assert_really_moved()
        self.assertTrue(selection.path.is_file())
        self.assertNotIn("moved by an older release", (self.old / app_paths.MOVED_MARKER).read_text(encoding="utf-8"))
        self.assertEqual(new_log.read_text(encoding="utf-8"), "new")

    def test_same_named_backup_of_a_different_size_does_not_fail(self):
        old_backups = self.old_data / "schedule-automatic-backups"
        old_backups.mkdir()
        (old_backups / "backup-1.sqlite3").write_bytes(b"old backup, longer")
        new_backups = app_paths.backup_directory(self.new_db)
        new_backups.mkdir(parents=True)
        (new_backups / "backup-1.sqlite3").write_bytes(b"new")
        self.assert_really_moved()
        self.assertTrue((self.old / app_paths.MOVED_MARKER).is_file())
        self.assertEqual((new_backups / "backup-1.sqlite3").read_bytes(), b"new")


class ImportTests(MoveCase):
    def setUp(self):
        super().setUp()
        with DesktopStore(self.new_db, product_profile=True):  # a fresh workspace: only seeded rows
            pass
        self.old_bytes = self.old_db.read_bytes()

    def test_offer_ignores_rows_seeded_on_creation(self):
        offer = profile_move.previous_data_offer(self.new_db, self.old)
        self.assertEqual(offer, {"old": str(self.old_data), "tasks": 2})

    def test_no_offer_when_the_new_database_has_tasks(self):
        with DesktopStore(self.new_db, product_profile=True) as store:
            store.add_manual("새 업무")
        self.assertIsNone(profile_move.previous_data_offer(self.new_db, self.old))

    def test_no_offer_when_the_old_database_is_empty_or_absent(self):
        self.assertIsNone(profile_move.previous_data_offer(self.new_db, None))
        self.assertIsNone(profile_move.previous_data_offer(self.new_db, self.local / "Nowhere"))
        self.old_db.unlink()
        with DesktopStore(self.old_db, product_profile=True):
            pass
        self.assertIsNone(profile_move.previous_data_offer(self.new_db, self.old))

    def test_no_offer_when_the_pointer_selects_another_database(self):
        self.new_pointer.write_text(json.dumps({"database": str(self.old_db)}), encoding="utf-8")
        self.assertIsNone(profile_move.previous_data_offer(self.new_db, self.old))
        self.new_pointer.write_text(json.dumps({"database": str(self.new_db)}), encoding="utf-8")
        self.assertIsNotNone(profile_move.previous_data_offer(self.new_db, self.old))

    def test_import_backs_up_the_empty_database_and_brings_the_tasks(self):
        selection = self.start(import_previous=True)
        self.assertEqual(selection.path, self.new_db.resolve())
        self.assertIn("2건을 가져왔습니다", selection.notice)
        self.assertEqual(self.titles(self.new_db), ["옛 업무 둘", "옛 업무 하나"])
        backups = list((self.exe / "backups").glob("before-previous-import-*.sqlite3"))
        self.assertEqual(len(backups), 1)
        with closing(sqlite3.connect(backups[0])) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM tasks").fetchone(), (0,))
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone(), ("ok",))
        self.assertEqual(self.old_db.read_bytes(), self.old_bytes)
        self.assertEqual(json.loads((self.exe / "data" / "previous-data-import.json").read_text(encoding="utf-8"))["decision"],
                         "imported")
        self.assertIsNone(profile_move.previous_data_offer(self.new_db, self.old))
        self.assertIn(("import", "ok"), [(line[1], line[2]) for line in self.log_lines()])

    def test_declining_is_remembered(self):
        selection = self.start(import_previous=False)
        self.assertEqual(selection.notice, "")
        self.assertEqual(self.titles(self.new_db), [])
        marker = self.exe / "data" / "previous-data-import.json"
        self.assertEqual(json.loads(marker.read_text(encoding="utf-8"))["decision"], "declined")
        self.assertIsNone(profile_move.previous_data_offer(self.new_db, self.old))
        self.assertIn(("import", "skip"), [(line[1], line[2]) for line in self.log_lines()])

    def test_not_asked_means_nothing_happens(self):
        self.start()
        self.assertEqual(self.titles(self.new_db), [])
        self.assertFalse((self.exe / "data" / "previous-data-import.json").exists())
        self.assertFalse((self.exe / "backups").exists() and list((self.exe / "backups").glob("before-previous-*")))

    def test_import_with_a_locked_old_database_changes_nothing(self):
        with database_lock(self.old_db):
            with self.assertRaises(OSError) as raised:
                self.start(import_previous=True)
        self.assertIn("가져오지 못했습니다", str(raised.exception))
        self.assertEqual(self.titles(self.new_db), [])
        self.assertFalse((self.exe / "data" / "previous-data-import.json").exists())
        self.assertFalse((self.exe / "backups").exists() and list((self.exe / "backups").glob("before-previous-*")))
        self.assertEqual(self.old_db.read_bytes(), self.old_bytes)
        self.assertIn(("import", "fail"), [(line[1], line[2]) for line in self.log_lines()])


class LogTests(MoveCase):
    def test_a_move_writes_tab_separated_lines(self):
        self.start()
        lines = self.log_lines()
        self.assertTrue(lines)
        for line in lines:
            self.assertEqual(len(line), 4)
            self.assertIn(line[2], {"ok", "fail", "skip"})
        details = "\n".join(line[3] for line in lines)
        self.assertIn("start", details)
        self.assertIn("tasks", details)

    def test_logging_never_raises(self):
        with mock.patch.object(app_paths, "logs_dir", side_effect=RuntimeError("boom")):
            profile_move.log("x", "ok", "detail")


if __name__ == "__main__":
    unittest.main()
