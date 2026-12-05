import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop import Workspace


class FirstRunRecordsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "test.db")
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.addCleanup(self.window.close)
        self.window.clock.stop()

    def test_end_time_requires_explicit_valid_input_and_survives_restart(self):
        from schedule_helper.onboarding import SetupWizard, setup_needed
        wizard = SetupWizard(self.window)
        self.assertEqual(wizard.end_time.text(), "")
        self.assertFalse(wizard.finish_setup())
        wizard.end_time.setText("26:00")
        self.assertFalse(wizard.finish_setup())
        self.assertTrue(setup_needed(self.store))
        wizard.end_time.setText("16:45")
        self.assertTrue(wizard.finish_setup())
        with DesktopStore(self.store.path) as reopened:
            self.assertFalse(setup_needed(reopened))
            self.assertEqual(reopened.get_setting("work_end"), "16:45")

    def test_resuming_optional_steps_preserves_back_navigation(self):
        from schedule_helper.onboarding import SetupWizard
        first = SetupWizard(self.window)
        first.show()
        first.next()
        first.next()
        first.reject()
        second = SetupWizard(self.window)
        second.show()
        self.assertEqual(second.currentId(), 2)
        second.back()
        self.assertEqual(second.currentId(), 1)
        second.reject()

    def test_records_navigation_preserves_shared_search_and_annual_selection(self):
        self.window.show()
        self.window.plan_panel.tabs.setCurrentIndex(2)
        self.window.links["업무 기록"].trigger()
        self.app.processEvents()
        self.assertTrue(self.window.plan_panel.term.isVisible())
        self.window.plan_panel.term.setText("정산")
        self.window.links["연간 업무"].trigger()
        self.assertEqual(self.window.plan_panel.tabs.currentIndex(), 2)
        self.assertFalse(self.window.plan_panel.term.isVisible())
        self.window.links["업무 기록"].trigger()
        self.assertEqual(self.window.plan_panel.term.text(), "정산")

    def test_history_table_shows_local_time_and_allocates_space_to_titles(self):
        from PySide6.QtWidgets import QHeaderView
        self.store.add_manual("사업비 증빙자료 취합 및 학기말 연구비 정산")
        panel = self.window.plan_panel
        self.window.links["업무 기록"].trigger()
        panel.record_kind.setCurrentText("업무 기록")
        panel._refresh_records()
        self.assertRegex(panel.records.item(0, 0).text(), r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertEqual(panel.records.horizontalHeader().sectionResizeMode(1), QHeaderView.Stretch)
