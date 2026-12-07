from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from schedule_helper.desktop_store import DesktopStore
from schedule_helper import working_database as profile_module
from schedule_helper.working_database import working_database


class ProductProfileMigrationTests(TestCase):
    def test_missing_published_database_does_not_remigrate_older_data(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            legacy = root / "ScheduleHelperSample" / "tasks.sqlite3"
            target = root / "ScheduleHelper" / "data" / "schedule.db"
            with DesktopStore(legacy) as old:
                old.add_manual("업데이트 전 업무")
            preserved = legacy.read_bytes()
            with working_database(target, legacy=legacy):
                with DesktopStore(target, product_profile=True) as latest:
                    latest.add_manual("업데이트 후 업무")
            target.unlink()
            with self.assertRaises(OSError):
                with working_database(target, legacy=legacy):
                    self.fail("A completed upgrade cannot silently reopen an older workspace.")
            self.assertFalse(target.exists())
            self.assertEqual(legacy.read_bytes(), preserved)

    def test_migrate_selected_legacy_database_without_changing_original(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "ScheduleHelperSample" / "tasks.sqlite3"
            same_user = root / "복원된 사본.sqlite3"
            target = root / "ScheduleHelper" / "data" / "schedule.db"
            legacy.parent.mkdir()
            with DesktopStore(legacy) as old:
                old.add_manual("원래 업무")
            with DesktopStore(same_user) as selected:
                selected.add_manual("사용 중인 업무")
                selected.set_setting("first_run_notice", "1")
            from schedule_helper.working_database import _write_choice
            if True:  # a profile written by an older release points straight at the chosen file
                _write_choice(legacy.parent / "working-database.json", same_user)
            previous = same_user.read_bytes()
            with working_database(target, legacy=legacy) as profile:
                self.assertTrue(profile.path.samefile(target))
                with DesktopStore(profile.path, product_profile=True) as migrated:
                    self.assertEqual([item["title"] for item in migrated.tasks()], ["사용 중인 업무"])
                    self.assertEqual(migrated.get_setting("first_run_notice"), "1")
                    self.assertTrue(migrated._connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_settings'"
                    ).fetchone())
            self.assertEqual(same_user.read_bytes(), previous)
            self.assertTrue(legacy.exists())

    def test_verified_published_profile_recovers_after_journal_commit_failure(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "ScheduleHelperSample" / "tasks.sqlite3"
            target = root / "ScheduleHelper" / "data" / "schedule.db"
            with DesktopStore(legacy) as old:
                ident = old.add_manual("한 번만 이전")
            callback = profile_module._write_profile_state

            def write_state(path, state):
                if state.get("state") == "published":
                    raise OSError("simulated journal write error")
                callback(path, state)

            with mock.patch.object(profile_module, "_write_profile_state", side_effect=write_state):
                with self.assertRaises(OSError):
                    with working_database(target, legacy=legacy):
                        self.fail("The interrupted migration was reported as successful.")
            journal = target.parent / "profile-migration.json"
            self.assertEqual(json.loads(journal.read_text(encoding="utf-8"))["state"], "verified")
            with working_database(target, legacy=legacy):
                with DesktopStore(target, product_profile=True) as restored:
                    self.assertEqual([(task["id"], task["title"]) for task in restored.tasks()], [(ident, "한 번만 이전")])
            self.assertEqual(json.loads(journal.read_text(encoding="utf-8"))["state"], "published")
