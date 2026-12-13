"""RP-07 / RP-08 (docs/qa/ROLE-PRESETS.md): the 설정 "show_academic" switch hides only the 학사 일정 tab."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QCheckBox
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore

from ui_ids import nav_action


class AcademicTabVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "test.db")
        self.addCleanup(self.store.close)

    def workspace(self):
        window = Workspace(self.store)
        self.addCleanup(window.close)
        window.clock.stop()
        window.resize(1400, 800)
        window.show()
        self.app.processEvents()
        return window

    def tab_shown(self, window):
        button = window.navbar.buttons["학사 일정"]
        return button.isVisibleTo(window) and nav_action(window, "academic").isVisible()

    def toggle(self, window):
        return window.preferences_panel.findChild(QCheckBox, "prefs.showAcademic")

    def test_rp08_missing_setting_keeps_the_tab(self):
        self.assertIsNone(self.store.get_setting("show_academic"))
        window = self.workspace()
        self.assertTrue(self.tab_shown(window))
        self.assertTrue(self.toggle(window).isChecked())

    def test_zero_hides_the_tab_after_refresh_and_one_restores_it(self):
        window = self.workspace()
        self.store.set_setting("show_academic", "0")
        window.refresh()
        self.assertFalse(self.tab_shown(window))
        self.assertNotIn("학사 일정", [a.text() for a in window.navbar.plan_menu.menu().actions() if a.isVisible()])
        window.preferences_panel.refresh_saved_settings()
        self.assertFalse(self.toggle(window).isChecked())
        self.store.set_setting("show_academic", "1")
        window.refresh()
        self.assertTrue(self.tab_shown(window))

    def test_rp07_the_general_setting_toggles_the_tab_and_can_be_undone(self):
        self.store.set_setting("show_academic", "0")
        window = self.workspace()
        self.assertFalse(self.tab_shown(window))
        toggle = self.toggle(window)
        self.assertEqual(toggle.text(), "학사 일정 탭 표시")
        self.assertFalse(toggle.isChecked())
        toggle.setChecked(True)
        self.app.processEvents()
        self.assertTrue(self.tab_shown(window))
        self.assertNotEqual(self.store.get_setting("show_academic"), "0")
        toggle.setChecked(False)
        self.app.processEvents()
        self.assertEqual(self.store.get_setting("show_academic"), "0")
        self.assertFalse(self.tab_shown(window))

    def test_hiding_while_on_the_page_goes_to_the_dashboard_but_explicit_navigation_still_works(self):
        window = self.workspace()
        window.navigate("학사 일정")
        self.assertEqual(window.section, "학사 일정")
        self.store.set_setting("show_academic", "0")
        window.refresh()
        self.assertEqual(window.section, "통합 현황")
        self.assertFalse(self.tab_shown(window))
        window.show_academic_today()  # a panel line / calendar menu still opens the page
        self.assertEqual(window.section, "학사 일정")
        self.assertTrue(window.academic_panel.isVisible())
        self.assertTrue(self.tab_shown(window))  # the current page keeps its tab while open
        window.refresh()
        self.assertEqual(window.section, "학사 일정")  # an unrelated refresh does not throw the user out
        window.navigate("달력")
        self.assertFalse(self.tab_shown(window))


if __name__ == "__main__":
    unittest.main()
