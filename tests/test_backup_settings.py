"""PHASE 4 (SN-20, SN-24): backup and restore live in the 백업·복원 settings category and share one job guard."""
import os
import re
import sqlite3
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog, QLabel, QMessageBox, QPushButton, QWidget
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore
from schedule_helper.qt_backups import BackupJob

from ui_ids import SETTINGS_CATEGORIES, nav_action, settings_category, show_settings_category

KST = timezone(timedelta(hours=9))
BUSY = "진행 중인 백업 또는 복원이 있습니다."


class BackupSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = DesktopStore(self.root / "work.db")
        self.addCleanup(self.store.close)
        self.adopted = MagicMock()

    def open_window(self):
        window = Workspace(self.store, adopt_restored=self.adopted)
        window.clock.stop()
        window.resize(1240, 820)
        window.show()
        nav_action(window, "settings").trigger()
        show_settings_category(window, "backup")
        self.app.processEvents()
        self.addCleanup(self.delete, window)
        return window

    def delete(self, widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def find(self, window, name, kind=QWidget):
        found = window.findChildren(kind, name)
        self.assertEqual(len(found), 1, name)
        return found[0]

    def wait_idle(self, window):
        deadline = time.monotonic() + 15
        while window.backup_guard.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        self.assertFalse(window.backup_guard.busy)

    def feedback(self, window):
        return self.find(window, "backup.feedback", QLabel).text()

    # SN-06 / SN-20 placement -----------------------------------------------------------------------------------
    def test_category_sits_between_ai_and_troubleshoot_with_its_own_page(self):
        window = self.open_window()
        self.assertEqual(SETTINGS_CATEGORIES, ("general", "sync", "categories", "habits", "academic", "ai", "backup", "troubleshoot"))
        self.assertEqual(window.settings_bar.keys, SETTINGS_CATEGORIES)
        self.assertEqual(self.find(window, "settingsCat.backup", QPushButton).text(), "백업·복원")
        self.assertEqual(settings_category(window), "backup")
        self.assertIs(window.settings_page.currentWidget(), window.settings_pages["backup"])
        for name in ("backup.automatic", "backup.todayBackup", "backup.save", "backup.restore", "backup.extraChoose",
                     "backup.extraClear", "backup.retention", "backup.feedback"):
            self.assertTrue(window.settings_pages["backup"].isAncestorOf(self.find(window, name)), name)

    def test_temporary_entries_and_old_locations_are_gone(self):
        window = self.open_window()
        self.assertEqual(window.findChildren(QWidget, "prefs.backup"), [])
        self.assertFalse(hasattr(window, "open_backup"))
        self.assertFalse(hasattr(window.preferences_panel, "backup_card"))
        show_settings_category(window, "troubleshoot")
        self.assertEqual([w for w in window.settings_pages["troubleshoot"].findChildren(QWidget)
                          if w.accessibleName() == "백업·복원"], [])
        for old in ("업무 보관…", "백업 저장…"):
            self.assertFalse(any(b.text() == old for b in window.plan_panel.findChildren(QPushButton)
                                 if "backup" in b.objectName()))

    def test_status_line_is_the_real_latest_backup_time_and_never_invented(self):
        from schedule_helper.qt_backup_settings import backup_status_text

        now = datetime(2026, 12, 6, 15, 0, tzinfo=KST)
        self.assertEqual(backup_status_text(None, now), "백업 없음")
        self.assertEqual(backup_status_text(datetime(2026, 12, 6, 9, 2, tzinfo=KST), now), "오늘 09:02")
        self.assertEqual(backup_status_text(datetime(2026, 12, 5, 23, 59, tzinfo=KST), now), "12월 5일")
        window = self.open_window()
        self.assertEqual(window.settings_bar.buttons["backup"].status_label.text(), "백업 없음")
        self.assertIsNone(PlanningStore(self.store).latest_backup_at())
        directory = PlanningStore(self.store).backup_directory
        directory.mkdir()
        older, newer = directory / "automatic-2026-01-01.sqlite3", directory / "automatic-2026-01-02.sqlite3"
        for path, stamp in ((older, datetime(2026, 1, 1, 8, 0)), (newer, datetime(2026, 1, 2, 9, 2))):
            path.write_bytes(b"x")
            seconds = stamp.replace(tzinfo=KST).timestamp()
            os.utime(path, (seconds, seconds))
        (directory / "notes.txt").write_text("not a backup")
        latest = PlanningStore(self.store).latest_backup_at()
        self.assertEqual(latest, datetime(2026, 1, 2, 9, 2, tzinfo=KST))
        window.refresh()
        self.assertEqual(window.settings_bar.buttons["backup"].status_label.text(), "1월 2일")

    # SN-20 normal / cancel / failure --------------------------------------------------------------------------
    def test_automatic_backup_choice_and_fixed_retention_note(self):
        window = self.open_window()
        combo = self.find(window, "backup.automatic", QComboBox)
        self.assertEqual(combo.currentData(), "on")
        notes = [label.text() for label in window.settings_pages["backup"].findChildren(QLabel)
                 if "30일" in label.text()]
        self.assertEqual(len(notes), 1)  # one retention sentence only
        self.assertTrue(notes[0].startswith("자동 백업은 하루에 한 파일이며 기본 30일"))
        combo.setCurrentIndex(combo.findData("off"))
        self.assertEqual(self.store.get_setting("automatic_backup"), "off")
        combo.setCurrentIndex(combo.findData("on"))
        self.assertEqual(self.store.get_setting("automatic_backup"), "on")

    def test_changing_the_plan_resets_the_retry_state_of_the_next_schedule(self):
        window = self.open_window()
        with patch.object(BackupJob, "start"):
            window._schedule_backup(datetime.now(KST))
        window.backup_job = None
        window.backup_guard.release("automatic")
        window.backup_day = datetime.now(KST).date()
        self.find(window, "backup.automatic", QComboBox).setCurrentIndex(1)
        with patch.object(BackupJob, "start") as start:
            window._schedule_backup(datetime.now(KST))
            start.assert_called_once()
        self.assertEqual(window.backup_plan[0], "off")

    def test_today_backup_button_publishes_the_automatic_file_and_updates_the_status(self):
        window = self.open_window()
        self.find(window, "backup.todayBackup", QPushButton).click()
        self.assertTrue(window.backup_guard.busy)
        self.wait_idle(window)
        files = list(PlanningStore(self.store).backup_directory.glob("automatic-*.sqlite3"))
        self.assertEqual(len(files), 1)
        self.assertRegex(self.feedback(window), r"^오늘 자동 백업을 최신 상태로 저장했습니다\. \(\d\d:\d\d\)$")
        self.assertRegex(window.settings_bar.buttons["backup"].status_label.text(), r"^오늘 \d\d:\d\d$")

    def test_save_backup_writes_a_verified_copy_and_cancel_changes_nothing(self):
        window = self.open_window()
        target = self.root / "saved.sqlite3"
        with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")) as dialog:
            self.find(window, "backup.save", QPushButton).click()
            dialog.assert_called_once()
        self.assertFalse(window.backup_guard.busy)
        self.assertFalse(target.exists())
        self.assertEqual(self.feedback(window), "")
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.find(window, "backup.save", QPushButton).click()
        self.wait_idle(window)
        self.assertIn("백업 파일을 저장했습니다.", self.feedback(window))
        self.assertTrue(target.exists())
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as copy:
            self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_additional_folder_choose_cancel_clear_and_invalid(self):
        window = self.open_window()
        extra = self.root / "extra"
        extra.mkdir()
        label = self.find(window, "backup.extraLabel", QLabel)
        self.assertEqual(label.text(), "추가 자동 백업 폴더 없음")
        with patch.object(QFileDialog, "getExistingDirectory", return_value=""):
            self.find(window, "backup.extraChoose", QPushButton).click()
        self.assertIsNone(self.store.get_setting("additional_backup_root"))
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(extra)):
            self.find(window, "backup.extraChoose", QPushButton).click()
        self.assertEqual(self.store.get_setting("additional_backup_root"), str(extra.resolve()))
        self.assertEqual(label.text(), str(extra.resolve()))
        window.backup_settings._save_extra_backup(str(self.root / "missing"))
        self.assertEqual(self.store.get_setting("additional_backup_root"), str(extra.resolve()))
        self.assertTrue(self.feedback(window))
        self.find(window, "backup.extraClear", QPushButton).click()
        self.assertIsNone(self.store.get_setting("additional_backup_root"))
        self.assertEqual(label.text(), "추가 자동 백업 폴더 없음")

    def make_backup(self):
        source = self.root / "good.sqlite3"
        PlanningStore(self.store).backup(source)
        return source

    def restore(self, window, source, destination):
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(source), "")), \
                patch.object(QFileDialog, "getSaveFileName", return_value=(str(destination), "")):
            self.find(window, "backup.restore", QPushButton).click()

    def test_restore_adopt_accept_and_decline(self):
        window = self.open_window()
        source = self.make_backup()
        accepted, declined = self.root / "yes.sqlite3", self.root / "no.sqlite3"
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as ask:
            self.restore(window, source, declined)
            self.wait_idle(window)
            ask.assert_called_once()
        self.assertTrue(declined.exists())
        self.adopted.assert_not_called()
        self.assertIn("복원 사본을 저장했습니다.", self.feedback(window))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as ask:
            self.restore(window, source, accepted)
            self.wait_idle(window)
            ask.assert_called_once()
        self.assertTrue(accepted.exists())
        self.adopted.assert_called_once_with(accepted.resolve())
        self.assertIn("다음 일반 실행부터", self.feedback(window))

    def test_restore_cancel_at_either_dialog_starts_nothing(self):
        window = self.open_window()
        source = self.make_backup()
        with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")), \
                patch.object(QFileDialog, "getSaveFileName") as save:
            self.find(window, "backup.restore", QPushButton).click()
            save.assert_not_called()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(source), "")), \
                patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
            self.find(window, "backup.restore", QPushButton).click()
        self.assertFalse(window.backup_guard.busy)
        self.adopted.assert_not_called()
        self.assertEqual(self.feedback(window), "")

    def test_corrupted_backup_is_refused_and_leaves_no_file(self):
        window = self.open_window()
        bad = self.root / "bad.sqlite3"
        bad.write_bytes(b"this is not a database" * 100)
        destination = self.root / "restored.sqlite3"
        with patch.object(QMessageBox, "question") as ask:
            self.restore(window, bad, destination)
            self.wait_idle(window)
            ask.assert_not_called()
        self.assertFalse(destination.exists())
        self.assertEqual(list(self.root.glob(".schedule-backup-*")), [])
        self.assertTrue(self.feedback(window))
        self.adopted.assert_not_called()
        self.assertEqual(len(self.store.tasks()), 0)

    def test_source_retention_choice_is_saved_with_the_next_intake_notice(self):
        window = self.open_window()
        combo = self.find(window, "backup.retention", QComboBox)
        self.assertEqual([combo.itemText(i) for i in range(3)], ["원본 복사 보관", "원본 파일 경로 연결", "추출 결과만"])
        combo.setCurrentIndex(combo.findData("path"))
        self.assertEqual(self.store.get_setting("source_retention"), "path")
        self.assertIn("다음에 접수하는 원본부터 적용", self.feedback(window))

    # SN-24 -----------------------------------------------------------------------------------------------------
    def test_manual_backup_blocks_the_automatic_schedule_and_the_other_way_round(self):
        window = self.open_window()
        with patch.object(BackupJob, "start"):
            window.backup_settings._backup_job(lambda planning: None, "x")
            self.assertTrue(window.backup_guard.busy)
            window._schedule_backup(datetime.now(KST))
            self.assertIsNone(window.backup_job)
        window.backup_settings._snapshot_job.completed.emit(None, "")
        self.wait_idle(window)
        with patch.object(BackupJob, "start") as start:
            window._schedule_backup(datetime.now(KST))
            start.assert_called_once()
            self.assertIsNotNone(window.backup_job)
            self.assertTrue(window.backup_guard.busy)
            with patch.object(QFileDialog, "getSaveFileName") as dialog:
                self.find(window, "backup.save", QPushButton).click()
                dialog.assert_not_called()
            self.assertEqual(self.feedback(window), BUSY)
            with patch.object(QFileDialog, "getOpenFileName") as dialog:
                self.find(window, "backup.restore", QPushButton).click()
                dialog.assert_not_called()
            self.assertEqual(self.feedback(window), BUSY)
            self.find(window, "backup.todayBackup", QPushButton).click()
            self.assertEqual(self.feedback(window), BUSY)
            start.assert_called_once()  # still only the automatic job
        window.backup_job.completed.emit(None, "")
        self.wait_idle(window)
        self.assertIsNone(window.backup_job)

    def test_restore_while_a_manual_backup_runs_is_refused_without_touching_files(self):
        window = self.open_window()
        source = self.make_backup()
        destination = self.root / "second.sqlite3"
        with patch.object(BackupJob, "start"):
            window.backup_settings._backup_job(lambda planning: None, "x")
            self.restore(window, source, destination)
            self.assertEqual(self.feedback(window), BUSY)
        self.assertFalse(destination.exists())
        window.backup_settings._snapshot_job.completed.emit(None, "")
        self.wait_idle(window)

    def test_automatic_failure_keeps_the_notice_and_retry_and_releases_the_guard(self):
        window = self.open_window()
        with patch.object(BackupJob, "start"):
            window._schedule_backup(datetime.now(KST))
        job = window.backup_job
        job.completed.emit(None, "대상 장치가 없습니다.")
        self.app.processEvents()
        self.assertIsNone(window.backup_job)
        self.assertFalse(window.backup_guard.busy)
        self.assertEqual(window.backup_failure, "자동 백업 확인 필요 · 대상 장치가 없습니다.")
        self.assertIsNotNone(window.backup_retry_at)
        self.assertIn("자동 백업 확인 필요", window.summary.text())

    def test_unexpected_exception_in_the_worker_still_completes_and_releases_the_guard(self):
        window = self.open_window()

        def boom(planning):
            raise TypeError("internal detail")

        window.backup_settings._backup_job(boom, "x")
        self.wait_idle(window)
        self.assertIn("다시 시도", self.feedback(window))
        self.assertNotIn("internal detail", self.feedback(window))
        with patch("schedule_helper.planning.PlanningStore.daily_backup", side_effect=MemoryError("detail")):
            window._schedule_backup(datetime.now(KST))
            self.wait_idle(window)
        self.assertIsNone(window.backup_job)
        self.assertTrue(window.backup_failure.startswith("자동 백업 확인 필요 · "))
        self.assertNotIn("detail", window.backup_failure)
        self.assertIsNotNone(window.backup_retry_at)
        self.assert_manual_backup_starts(window)

    def test_start_raising_synchronously_releases_the_guard(self):
        window = self.open_window()
        with patch.object(BackupJob, "start", side_effect=RuntimeError("can't start new thread")):
            window.backup_settings._backup_job(lambda planning: None, "x")
            self.assertFalse(window.backup_guard.busy)
            self.assertIsNone(window.backup_settings._snapshot_job)
            self.assertIn("시작하지 못했습니다", self.feedback(window))
            self.assert_not_busy_after_automatic_start_failure(window)
        self.assert_manual_backup_starts(window)

    def assert_not_busy_after_automatic_start_failure(self, window):
        window._schedule_backup(datetime.now(KST))
        self.assertFalse(window.backup_guard.busy)
        self.assertIsNone(window.backup_job)
        self.assertTrue(window.backup_failure.startswith("자동 백업 확인 필요 · "))
        self.assertIsNotNone(window.backup_retry_at)

    def assert_manual_backup_starts(self, window):
        target = self.root / "after.sqlite3"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            self.find(window, "backup.save", QPushButton).click()
        self.wait_idle(window)
        self.assertTrue(target.exists())
        self.assertIn("백업 파일을 저장했습니다.", self.feedback(window))

    def test_reset_waits_for_a_running_backup_through_the_shared_guard(self):
        window = self.open_window()
        self.assertNotIn("백업", window._workspace_reset_blocker())
        with patch.object(BackupJob, "start"):
            window.backup_settings._backup_job(lambda planning: None, "x")
            self.assertIn("진행 중인 백업 또는 복원", window._workspace_reset_blocker())
        window.backup_settings._snapshot_job.completed.emit(None, "")
        self.wait_idle(window)

    def test_guard_object_is_single_and_released_exactly_by_its_owner(self):
        from schedule_helper.backup_guard import BackupGuard

        guard = BackupGuard()
        self.assertTrue(guard.acquire("manual"))
        self.assertFalse(guard.acquire("automatic"))
        guard.release("automatic")  # not the owner: ignored
        self.assertTrue(guard.busy)
        guard.release("manual")
        self.assertFalse(guard.busy)
        self.assertTrue(guard.acquire("automatic"))

    def test_guidance_no_longer_names_the_old_backup_location(self):
        root = Path(__file__).resolve().parent.parent
        pattern = re.compile(r"보관·백업|보관 및 백업")
        offenders = [f"{p.name}:{n}" for p in (root / "schedule_helper").glob("*.py")
                     for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if pattern.search(line)]
        self.assertEqual(offenders, [])
        readme = (root / "README.md").read_text(encoding="utf-8")
        self.assertFalse("보관·백업" in readme)
        self.assertIn("설정 → 백업·복원", readme)


if __name__ == "__main__":
    unittest.main()
