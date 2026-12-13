import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop import Workspace


from ui_ids import nav_action, plan_tab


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
        self.assertEqual(wizard.end_time.text(), "18:00")
        wizard.end_time.setText("")
        self.assertFalse(wizard.finish_setup())
        wizard.end_time.setText("26:00")
        self.assertFalse(wizard.finish_setup())
        self.assertTrue(setup_needed(self.store))
        wizard.end_time.setText("16:45")
        self.assertTrue(wizard.finish_setup())
        with DesktopStore(self.store.path) as reopened:
            self.assertFalse(setup_needed(reopened))
            self.assertEqual(reopened.get_setting("work_end"), "16:45")

    def test_end_time_prefill_uses_stored_value_and_defaults_to_1800(self):
        from schedule_helper.onboarding import SetupWizard, setup_needed
        wizard = SetupWizard(self.window)
        self.assertEqual(wizard.end_time.text(), "18:00")
        self.assertTrue(wizard.finish_setup())
        self.assertEqual(self.store.get_setting("work_end"), "18:00")
        self.assertFalse(setup_needed(self.store))
        self.store.set_setting("work_end", "17:30")
        self.assertEqual(SetupWizard(self.window).end_time.text(), "17:30")

    def test_resuming_optional_steps_preserves_back_navigation(self):
        from schedule_helper.onboarding import SetupWizard
        first = SetupWizard(self.window)
        first.show()
        for _ in range(5):  # 환영 -> 직군 -> 패널과 알림 -> 근무 시간 -> (반복 업무: no role, skipped) -> AI 연결 -> 기존 자료 가져오기
            first.next()
        first.reject()
        second = SetupWizard(self.window)
        second.show()
        self.assertEqual(second.currentId(), 3)  # the import page; the old voice page no longer exists
        second.back()
        self.assertEqual(second.currentId(), 1)
        second.reject()

    def test_records_navigation_preserves_shared_search_and_annual_selection(self):
        self.window.show()
        self.window.plan_panel.show_tab("repeat")
        nav_action(self.window, "records").trigger()
        self.app.processEvents()
        self.assertTrue(self.window.plan_panel.term.isVisible())
        self.window.plan_panel.term.setText("정산")
        nav_action(self.window, "annual").trigger()
        self.assertEqual(plan_tab(self.window), "repeat")
        self.assertFalse(self.window.plan_panel.term.isVisible())
        nav_action(self.window, "records").trigger()
        self.assertEqual(self.window.plan_panel.term.text(), "정산")

    def test_history_table_shows_local_time_and_allocates_space_to_titles(self):
        from PySide6.QtWidgets import QHeaderView
        self.store.add_manual("사업비 증빙자료 취합 및 학기말 연구비 정산")
        panel = self.window.plan_panel
        nav_action(self.window, "records").trigger()
        panel.record_kind.setCurrentText("업무 기록")
        panel._refresh_records()
        self.assertRegex(panel.records.item(0, 0).text(), r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertEqual(panel.records.horizontalHeader().sectionResizeMode(1), QHeaderView.Stretch)
