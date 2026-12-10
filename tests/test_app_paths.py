"""Data, backups and logs beside the exe: path resolution, the one-time move from %LOCALAPPDATA%, MCP agreement."""
from contextlib import closing, ExitStack
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from schedule_helper import app_paths, crash_log
from schedule_helper.desktop_lock import database_lock
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.mcp_server import McpServer
from schedule_helper.planning import PlanningStore
from schedule_helper.store import TaskStore
from schedule_helper.working_database import working_database


class PathCase(unittest.TestCase):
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

    def packaged(self, writable=True):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(app_paths, "frozen", lambda: True))
        stack.enter_context(mock.patch.object(app_paths, "executable_folder", lambda: self.exe))
        if not writable:
            stack.enter_context(mock.patch.object(app_paths, "is_writable_folder", lambda folder: False))


class ResolutionTests(PathCase):
    def test_development_keeps_localappdata_layout(self):
        found = app_paths.layout()
        self.assertEqual((found.mode, found.backups, found.previous_root), ("dev", None, None))
        self.assertEqual(found.data, self.local / "ScheduleHelper" / "data")
        self.assertEqual(app_paths.logs_dir(), self.local / "ScheduleHelper" / "logs")
        db = app_paths.default_database_path()
        self.assertEqual(app_paths.backup_directory(db), db.parent / "schedule-automatic-backups")

    def test_packaged_uses_exe_folder_with_separate_subfolders(self):
        self.packaged()
        found = app_paths.layout()
        self.assertEqual(found.mode, "exe")
        self.assertEqual((found.data, found.logs, found.backups),
                         (self.exe / "data", self.exe / "logs", self.exe / "backups"))
        self.assertEqual(found.previous_root, self.local / "ScheduleHelper")
        db = app_paths.default_database_path()
        self.assertEqual(db, self.exe / "data" / "schedule.db")
        self.assertEqual(app_paths.backup_directory(db), self.exe / "backups")
        other = self.root / "chosen" / "work.db"  # a user-chosen file keeps its backups beside it
        self.assertEqual(app_paths.backup_directory(other), other.parent / "work-automatic-backups")

    def test_environment_override_wins_in_both_modes(self):
        home = self.root / "home"
        for packaged in (False, True):
            if packaged:
                self.packaged()
            with mock.patch.dict(os.environ, {app_paths.ENV_HOME: str(home)}):
                found = app_paths.layout()
                self.assertEqual((found.mode, found.data, found.logs, found.backups, found.previous_root),
                                 ("env", home / "data", home / "logs", home / "backups", None))

    def test_unwritable_exe_folder_falls_back_and_says_why(self):
        self.packaged(writable=False)
        found = app_paths.layout()
        self.assertEqual((found.mode, found.root, found.backups, found.previous_root),
                         ("fallback", self.local / "ScheduleHelper", None, None))
        text = "\n".join(app_paths.describe())
        self.assertIn(str(self.exe), found.reason)
        self.assertIn(str(found.data), text)
        self.assertIn(str(found.logs), text)
        self.assertIn("쓸 수 없어", text)

    def test_real_probe_detects_a_missing_folder(self):
        self.assertTrue(app_paths.is_writable_folder(self.exe))
        self.assertFalse(app_paths.is_writable_folder(self.exe / "missing"))

    def test_logs_are_written_under_the_logs_folder(self):
        self.packaged()
        crash_log.append("errors.log", "probe entry")
        self.assertIn("probe entry", (self.exe / "logs" / "errors.log").read_text(encoding="utf-8"))
        self.assertFalse((self.local / "ScheduleHelper").exists())

    def test_mcp_resolves_the_same_database_as_the_app(self):
        self.packaged()
        db = app_paths.default_database_path()
        with DesktopStore(db, product_profile=True) as store:
            store.add_manual("같은 DB")
        server = McpServer(notify=lambda: None)
        self.assertEqual(server.database_path(), db.resolve())
        from schedule_helper.desktop import default_path
        self.assertEqual(default_path(), db)


class MoveTests(PathCase):
    def setUp(self):
        super().setUp()
        self.old = self.local / "ScheduleHelper"
        self.old_db = self.old / "data" / "schedule.db"
        self.old_db.parent.mkdir(parents=True)
        with DesktopStore(self.old_db, product_profile=True) as store:
            store.add_manual("옛 업무 하나")
            store.add_manual("옛 업무 둘")
        backups = self.old / "data" / "schedule-automatic-backups"
        backups.mkdir()
        (backups / "automatic-20260101.sqlite3").write_bytes(b"backup-bytes")
        objects = self.old / "data" / "attachments" / "schedule.db" / "ab"
        objects.mkdir(parents=True)
        (objects / ("ab" + "0" * 62)).write_bytes(b"object-bytes")
        (self.old / "logs").mkdir()
        (self.old / "logs" / "errors.log").write_text("old error", encoding="utf-8")
        self.packaged()
        self.new_db = self.exe / "data" / "schedule.db"

    def titles(self, path):
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            return sorted(row[0] for row in connection.execute("SELECT title FROM tasks"))

    def start(self):
        with working_database(self.new_db, previous_root=app_paths.layout().previous_root) as selection:
            return selection.path, selection.notice, selection.create

    def test_old_data_moves_once_verified_and_old_copy_is_kept(self):
        before = self.old_db.read_bytes()
        path, notice, create = self.start()
        self.assertEqual((path, create), (self.new_db.resolve(), False))
        self.assertIn("앱 폴더로 옮겼습니다", notice)
        self.assertEqual(self.titles(self.new_db), ["옛 업무 둘", "옛 업무 하나"])
        with closing(sqlite3.connect(self.new_db)) as connection:
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone(), ("ok",))
        self.assertEqual((self.exe / "backups" / "automatic-20260101.sqlite3").read_bytes(), b"backup-bytes")
        self.assertEqual((self.exe / "data" / "attachments" / "schedule.db" / "ab" / ("ab" + "0" * 62)).read_bytes(),
                         b"object-bytes")
        self.assertEqual((self.exe / "logs" / "errors.log").read_text(encoding="utf-8"), "old error")
        self.assertTrue((self.old / app_paths.MOVED_MARKER).is_file())
        self.assertIn(str(self.exe), (self.old / app_paths.MOVED_MARKER).read_text(encoding="utf-8"))
        self.assertEqual(self.old_db.read_bytes(), before)  # the old copy is untouched
        self.assertTrue((self.old / "logs" / "errors.log").is_file())

    def test_second_start_does_not_move_again(self):
        self.start()
        with DesktopStore(self.new_db, product_profile=True) as store:
            store.add_manual("새 위치에서 추가")
        old_bytes = self.old_db.read_bytes()
        path, notice, _ = self.start()
        self.assertEqual(notice, "")
        self.assertIn("새 위치에서 추가", self.titles(path))
        self.assertEqual(self.old_db.read_bytes(), old_bytes)

    def test_marker_prevents_a_later_install_from_pulling_stale_data(self):
        self.start()
        for item in (self.exe / "data").rglob("*"):
            pass
        self.new_db.unlink()
        (self.exe / "data" / "working-database.json").unlink(missing_ok=True)
        (self.exe / "backups" / "automatic-20260101.sqlite3").unlink()
        path, notice, create = self.start()
        self.assertTrue(create)  # a fresh workspace, nothing copied from the stale old folder
        self.assertEqual(notice, "")

    def test_selected_custom_database_stays_put_and_only_the_pointer_moves(self):
        custom = self.root / "내 업무" / "mine.db"
        custom.parent.mkdir()
        with DesktopStore(custom, product_profile=True) as store:
            store.add_manual("내가 고른 DB")
        (self.old / "data" / "working-database.json").write_text(json.dumps({"database": str(custom)}), encoding="utf-8")
        path, notice, create = self.start()
        self.assertEqual(path, custom.resolve())
        self.assertFalse(create)
        self.assertFalse(self.new_db.exists())  # nothing was copied for a user-chosen file
        self.assertEqual(json.loads((self.exe / "data" / "working-database.json").read_text(encoding="utf-8")),
                         {"database": str(custom)})
        self.assertTrue((self.exe / "logs" / "errors.log").is_file())
        self.assertEqual(self.titles(custom), ["내가 고른 DB"])

    def test_pointer_to_the_old_default_is_treated_as_the_default(self):
        (self.old / "data" / "working-database.json").write_text(json.dumps({"database": str(self.old_db)}), encoding="utf-8")
        path, _, _ = self.start()
        self.assertEqual(path, self.new_db.resolve())
        self.assertEqual(len(self.titles(self.new_db)), 2)

    def test_old_workspace_in_use_stops_the_start_without_creating_an_empty_one(self):
        with database_lock(self.old_db):
            with self.assertRaises(OSError) as raised:
                self.start()
        self.assertIn("옮기지 못했습니다", str(raised.exception))
        self.assertFalse(self.new_db.exists())
        self.assertFalse((self.old / app_paths.MOVED_MARKER).exists())
        path, _, _ = self.start()  # retry after closing the old app succeeds
        self.assertEqual(path, self.new_db.resolve())

    def test_automatic_backup_of_the_default_workspace_goes_to_backups_folder(self):
        self.start()
        with DesktopStore(self.new_db, product_profile=True) as store:
            planning = PlanningStore(store)
            self.assertEqual(planning.backup_directory, self.exe / "backups")
            created = planning.daily_backup()
        self.assertEqual(created.parent, self.exe / "backups")

    def test_legacy_085_profile_still_migrates_into_the_new_root(self):
        shutil_root = self.local / "ScheduleHelperSample"
        shutil_root.mkdir()
        legacy = shutil_root / "tasks.sqlite3"
        with TaskStore(legacy) as store:
            store.add("0.8.5 업무")
        # no old-layout data: only the 0.8.5 file exists
        for path in sorted(self.old.rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
        self.old.rmdir()
        with working_database(self.new_db, legacy=legacy, previous_root=app_paths.layout().previous_root) as selection:
            self.assertEqual(selection.path, self.new_db.resolve())
        self.assertEqual(self.titles(self.new_db), ["0.8.5 업무"])
        self.assertTrue(legacy.is_file())


if __name__ == "__main__":
    unittest.main()
