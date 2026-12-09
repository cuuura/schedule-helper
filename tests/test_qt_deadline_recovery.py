import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QMessageBox
except ImportError:
    QApplication = None
else:
    from schedule_helper.desktop import Workspace
    from schedule_helper.qt_board import CalendarDay
    from schedule_helper.qt_overlay import OverlayController

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, ReminderRuntime


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class DeadlineAndRecoveryTests(TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = DesktopStore(Path(folder.name) / "workspace.sqlite3")
        self.store = store
        self.addCleanup(store.close)
        self.now = datetime(2026, 6, 16, 17, 59, tzinfo=KST)
        now_patch = mock.patch("schedule_helper.desktop.today", side_effect=lambda: self.now.date())
        now_patch.start()
        self.addCleanup(now_patch.stop)

    def workspace(self):
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        with mock.patch("schedule_helper.qt_overlay._WindowsInput", return_value=None):
            overlay = OverlayController(window.open_dashboard, window.open_input, window.complete)
        self.addCleanup(overlay.close)
        window.attach_overlay(overlay)
        window.runtime = ReminderRuntime(self.store, overlay, clock=lambda: self.now)
        # Registered last, so it runs first: the first refresh starts the automatic backup on a worker thread that
        # holds workspace.sqlite3 (read-only) and writes beside it. Deleting the temp folder while it runs made the
        # cleanup fail on CI with PermissionError.
        self.addCleanup(window.finish_background_jobs)
        window.show()
        overlay.show()
        window.refresh()
        self.app.processEvents()
        return window, overlay

    def test_background_backup_is_finished_before_the_folder_is_removed(self):
        window, _ = self.workspace()
        # The first refresh starts the backup; on a fast machine it may already be done here (RC59 CI), so the
        # test only requires that nothing is left running or holding the folder afterwards.
        window.finish_background_jobs()
        self.assertIsNone(window.backup_job)
        self.assertFalse(window.backup_guard.busy)
        shutil.rmtree(self.store.path.parent / (self.store.path.stem + "-automatic-backups"))  # nothing holds it

    def test_today_at_cutoff_and_unknown_past_dates_agree_in_all_three_views(self):
        today_task = self.store.add_manual("오늘 업무", "2026-06-16")
        prior_task = self.store.add_manual("휴무일 업무", "2026-06-15")
        self.store.set_setting("work_end", "18:00")
        self.store.set_setting("workday_override:2026-06-15", "holiday")
        window, overlay = self.workspace()

        def marks():
            cards = [overlay._group(task[2], task[3]) for task in overlay._snapshot if task[0] == today_task]
            rows = window._dashboard_board_rows["할 일"]
            captions = {rows.item(i).data(Qt.ItemDataRole.UserRole):
                        rows.item(i).data(Qt.ItemDataRole.AccessibleDescriptionRole) for i in range(rows.count())}
            cells = [window.grid.itemAt(index).widget() for index in range(window.grid.count())]
            days = {cell.day: cell for cell in cells if isinstance(cell, CalendarDay)}
            return cards, captions, days

        groups, captions, days = marks()
        self.assertNotEqual(groups, [0])
        self.assertIn("마감 6/16(화) · 오늘", captions[today_task])
        self.assertNotIn("마감 초과", captions[today_task])
        self.assertIn("마감 초과 · 6/15(월) · 1일 지남", captions[prior_task])
        prior_day = days[self.now.date() - timedelta(days=1)].accessibleDescription()
        self.assertIn("마감 초과 · 휴무일 마감 · 휴무일 업무", prior_day)
        self.assertNotIn("마감 초과 · 오늘 업무", days[self.now.date()].accessibleDescription())
        old_cell = days[self.now.date()]

        self.now += timedelta(minutes=1)
        window.refresh()
        self.assertTrue(old_cell.isHidden())
        self.app.processEvents()
        groups, captions, days = marks()
        self.assertEqual(groups, [0])
        self.assertIn("마감 초과 · 6/16(화) · 오늘 · 근무 종료 지남", captions[today_task])
        self.assertIn("마감 초과 · 근무 종료 지남 · 오늘 업무", days[self.now.date()].accessibleDescription())
        self.assertTrue(any(label.text() == "마감 초과" for label in overlay.body.findChildren(QLabel) if label.isVisible()))

    def test_empty_recovery_is_user_opened_and_acknowledged_in_both_surfaces(self):
        window, overlay = self.workspace()
        self.assertTrue(window.recovery_button.isHidden())
        self.now += timedelta(days=3)
        window.runtime = ReminderRuntime(self.store, overlay, clock=lambda: self.now)
        with mock.patch.object(QMessageBox, "exec") as automatic:
            window.refresh()
            automatic.assert_not_called()
        self.assertFalse(overlay._recovery_button.isHidden())
        self.assertFalse(window.recovery_button.isHidden())

        def dismiss(box):
            next(control for control in box.buttons() if control.text() == "닫기").click()
            return box.result()

        overlay._toggle_edit()
        with mock.patch.object(QMessageBox, "exec", dismiss):
            overlay._recovery_button.click()
        self.assertTrue(overlay.recovery_available)
        overlay._leave_edit(False)

        def acknowledge(box):
            self.assertIn("3일 중단", box.windowTitle())
            self.assertIn("놓친 알림 0건", box.text())
            self.assertIn("새로 마감 초과 0건", box.text())
            next(control for control in box.buttons() if control.text() == "요약 확인").click()
            return box.result()

        with mock.patch.object(QMessageBox, "exec", acknowledge):
            window.recovery_button.click()
        self.assertTrue(window.recovery_button.isHidden())
        self.assertTrue(overlay._recovery_button.isHidden())
        self.assertFalse(overlay.recovery_available)
