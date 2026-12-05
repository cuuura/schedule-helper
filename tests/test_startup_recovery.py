import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.workspace_recovery import LAST_LEGACY_RELEASE, LEGACY_UPGRADE_FIXTURE

try:
    from PySide6.QtWidgets import QApplication, QMessageBox
    from schedule_helper.desktop import _open_workspace_database
except ImportError:
    QApplication = None


@skipIf(QApplication is None, "Qt requires PySide6")
class StartupRecoveryTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["startup-recovery", "-platform", "offscreen"])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.default = root / "ScheduleHelper" / "data" / "schedule.db"
        self.legacy = root / "ScheduleHelperSample" / "tasks.sqlite3"
        self.track = self.default.parent / "working-database.json"
        for name, path in (("default_path", self.default), ("legacy_default_path", self.legacy)):
            patch = mock.patch(f"schedule_helper.desktop.{name}", return_value=path)
            patch.start()
            self.addCleanup(patch.stop)
        self.notices = []

        def notice(dialog):
            self.notices.append((dialog.text(), dialog.detailedText()))
            return QMessageBox.Close

        patch = mock.patch.object(QMessageBox, "exec", new=notice)
        patch.start()
        self.addCleanup(patch.stop)

    def test_missing_explicit_db_is_rejected_without_creating_a_file(self):
        missing = self.default.parent / "선택한 복구 사본.sqlite3"
        with _open_workspace_database(missing, False) as opened:
            self.assertIsNone(opened)
        self.assertFalse(missing.exists())
        message, details = self.notices[0]
        self.assertIn("시작을 중단", message)
        self.assertIn(str(missing), details)
        self.assertIn(str(self.legacy), details)
        self.assertIn(LAST_LEGACY_RELEASE, details)
        self.assertIn(LEGACY_UPGRADE_FIXTURE, details)

    def test_empty_existing_db_cannot_be_initialized_as_new(self):
        self.default.parent.mkdir(parents=True)
        self.default.touch()
        with _open_workspace_database(None, False) as opened:
            self.assertIsNone(opened)
        self.assertEqual(self.default.read_bytes(), b"")
        self.assertFalse(self.track.exists())
        self.assertIn("저장 구조가 없습니다", self.notices[0][1])

    def test_invalid_legacy_task_data_is_not_changed_before_open_failure(self):
        with DesktopStore(self.default) as old:
            task = old.add_manual("이전 업무", "2026-12-05")
            old._connection.execute("UPDATE task_deadlines SET due_date='2026-13-45' WHERE task_id=?", (task,))
        previous = self.default.read_bytes()
        with _open_workspace_database(None, False) as opened:
            self.assertIsNone(opened)
        self.assertEqual(self.default.read_bytes(), previous)
        self.assertFalse(self.track.exists())
        self.assertIn(str(self.default), self.notices[0][1])

    def test_successful_first_launch_records_db_and_later_loss_does_not_reset_it(self):
        with _open_workspace_database(None, False) as opened:
            self.assertIsNotNone(opened)
            opened[1].add_manual("처음 실행 때 만든 업무")
        first_choice = self.track.read_bytes()
        self.assertEqual(Path(json.loads(first_choice)["database"]), self.default)
        self.default.unlink()
        with _open_workspace_database(None, False) as opened:
            self.assertIsNone(opened)
        self.assertFalse(self.default.exists())
        self.assertEqual(self.track.read_bytes(), first_choice)

    def test_failed_legacy_upgrade_reports_original_selected_path_without_writing_it(self):
        self.legacy.parent.mkdir(parents=True)
        alternate = self.legacy.parent / "이전에 선택한 파일.sqlite3"
        bad = b"corrupted previous workspace"
        alternate.write_bytes(bad)
        (self.legacy.parent / "working-database.json").write_text(
            json.dumps({"database": str(alternate)}), encoding="utf-8"
        )
        with DesktopStore(self.legacy) as old:
            old.add_manual("이전 기본 DB의 다른 업무")
        preserved = self.legacy.read_bytes()
        with _open_workspace_database(None, False) as opened:
            self.assertIsNone(opened)
        self.assertEqual(alternate.read_bytes(), bad)
        self.assertEqual(self.legacy.read_bytes(), preserved)
        self.assertFalse(self.default.exists())
        self.assertIn(f"업데이트 전에 사용한 원본 DB  {alternate}", self.notices[0][1])
        self.assertIn("--db", self.notices[0][1])
