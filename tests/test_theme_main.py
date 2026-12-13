"""Theme wiring in the main window group: palette, Settings > 일반 > 화면 모양, sparkle layer."""
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class ThemeMainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["theme-main", "-platform", "offscreen"])
        cls._settings = TemporaryDirectory()
        for fmt in (QSettings.Format.NativeFormat, QSettings.Format.IniFormat):
            QSettings.setPath(fmt, QSettings.Scope.UserScope, cls._settings.name)

    @classmethod
    def tearDownClass(cls):
        cls._settings.cleanup()

    def setUp(self):
        from schedule_helper import theme

        self.theme = theme
        self.saved_env = {name: os.environ.get(name) for name in ("SCHEDULEHELPER_EDITION", "SCHEDULEHELPER_THEME")}
        os.environ.pop("SCHEDULEHELPER_THEME", None)
        self.addCleanup(self.restore)

    def restore(self):
        for name, value in self.saved_env.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value
        self.theme.select("standard", "light", True)

    def panel(self, edition):
        from schedule_helper.desktop import apply_theme
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_preferences import PreferencesPanel

        os.environ["SCHEDULEHELPER_EDITION"] = edition
        self.theme.select(self.theme.default_theme(), "light", True)
        apply_theme(self.app)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = DesktopStore(Path(folder.name) / "theme.sqlite")
        self.addCleanup(store.close)
        panel = PreferencesPanel(store, lambda: None, ordinary_workspace=False)
        self.addCleanup(panel.deleteLater)
        panel.resize(660, 800)
        panel.show()
        self.app.processEvents()
        return panel, store

    def test_palette_follows_theme_and_mode(self):
        from schedule_helper.desktop import apply_theme

        os.environ["SCHEDULEHELPER_EDITION"] = "chorong"
        apply_theme(self.app)
        for key, mode in (("standard", "light"), ("forest", "dark"), ("chorong", "dark"), ("sunset", "light")):
            self.theme.select(key, mode)
            palette, table = self.app.palette(), self.theme.table()
            self.assertEqual(palette.color(QPalette.ColorRole.Window), QColor(table["bg"]), (key, mode))
            self.assertEqual(palette.color(QPalette.ColorRole.Base), QColor(table["surface"]))
            self.assertEqual(palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text), QColor(table["ink_disabled"]))
            self.assertIn(table["rail"], self.app.styleSheet())
            self.assertNotIn("@", self.app.styleSheet().replace("@ARROW", ""))
        self.theme.select("standard", "light")
        self.assertEqual(self.app.palette().color(QPalette.ColorRole.Window), QColor("#f3f6fa"))
        self.assertEqual(self.app.palette().color(QPalette.ColorRole.Highlight), QColor("#245c97"))

    def test_cards_list_only_the_editions_themes(self):
        standard, _ = self.panel("standard")
        names = {b.objectName() for b in standard.findChildren(QPushButton) if b.objectName().startswith("settings.theme.card.")}
        self.assertEqual(names, {f"settings.theme.card.{key}" for key in ("standard", "forest", "sunset")})
        self.assertFalse(standard.findChild(QCheckBox, "settings.theme.sparkle").isVisible())
        chorong, _ = self.panel("chorong")
        names = {b.objectName() for b in chorong.findChildren(QPushButton) if b.objectName().startswith("settings.theme.card.")}
        self.assertEqual(names, {f"settings.theme.card.{key}" for key in ("standard", "forest", "sunset", "chorong")})

    def test_choosing_a_card_saves_switches_and_is_logged(self):
        panel, store = self.panel("standard")
        card = panel.findChild(QPushButton, "settings.theme.card.forest")
        card.click()
        self.assertEqual(store.get_setting("ui_theme"), "forest")
        self.assertEqual(self.theme.current_key(), "forest")
        self.assertEqual(QSettings("ScheduleHelper", "ScheduleHelper").value("ui/theme"), "forest")
        self.assertEqual(panel.log.latest("general").label, "색 테마")
        panel.findChild(QPushButton, "settings.theme.mode.dark").click()
        self.assertEqual(store.get_setting("ui_mode"), "dark")
        self.assertEqual(self.theme.current_mode(), "dark")
        self.assertEqual(self.app.palette().color(QPalette.ColorRole.Window), QColor(self.theme.hex_("bg")))
        panel.log.undo("general")
        self.assertEqual(self.theme.current_mode(), "light")
        self.assertTrue(panel.findChild(QPushButton, "settings.theme.mode.light").isChecked())
        panel.findChild(QPushButton, "settings.theme.mode.system").click()
        self.assertEqual(self.theme.preferred_mode(), "system")
        self.assertTrue(card.isChecked())  # clicking the chosen card again cannot leave nothing chosen
        card.click()
        self.assertTrue(card.isChecked())

    def test_reset_restores_the_edition_default(self):
        from unittest.mock import patch

        panel, store = self.panel("chorong")
        panel.findChild(QPushButton, "settings.theme.card.sunset").click()
        panel.findChild(QPushButton, "settings.theme.mode.dark").click()
        sparkle = panel.findChild(QCheckBox, "settings.theme.sparkle")
        panel.findChild(QPushButton, "settings.theme.card.chorong").click()
        sparkle.click()
        self.assertEqual(store.get_setting("ui_sparkle"), "0")
        self.assertFalse(self.theme.sparkle_enabled())
        with patch("schedule_helper.qt_preferences.confirm_reset", return_value=True):
            self.assertTrue(panel.reset_defaults())
        self.assertEqual((self.theme.current_key(), self.theme.current_mode()), ("chorong", "light"))
        self.assertEqual((store.get_setting("ui_theme"), store.get_setting("ui_mode"), store.get_setting("ui_sparkle")),
                         ("chorong", "light", "1"))
        self.assertTrue(self.theme.sparkle_enabled())
        self.assertTrue(panel.findChild(QPushButton, "settings.theme.card.chorong").isChecked())
        standard, _ = self.panel("standard")
        with patch("schedule_helper.qt_preferences.confirm_reset", return_value=True):
            standard.findChild(QPushButton, "settings.theme.card.sunset").click()
            standard.reset_defaults()
        self.assertEqual(self.theme.current_key(), "standard")

    def test_sparkle_checkbox_is_chorong_only_and_enabled_with_the_theme(self):
        panel, store = self.panel("chorong")
        sparkle = panel.findChild(QCheckBox, "settings.theme.sparkle")
        self.assertTrue(sparkle.isVisible())
        self.assertTrue(sparkle.isEnabled())
        panel.findChild(QPushButton, "settings.theme.card.forest").click()
        self.assertTrue(sparkle.isVisible())
        self.assertFalse(sparkle.isEnabled())
        panel.findChild(QPushButton, "settings.theme.card.chorong").click()
        self.assertTrue(sparkle.isEnabled())

    def test_sparkle_layer_runs_only_while_visible_and_enabled(self):
        from PySide6.QtWidgets import QFrame
        from schedule_helper.qt_common import SparkleLayer

        os.environ["SCHEDULEHELPER_EDITION"] = "chorong"
        self.theme.select("chorong", "light", True)
        rail = QFrame()
        rail.resize(600, 48)
        layer = SparkleLayer(rail)
        self.addCleanup(rail.deleteLater)
        rail.show()
        self.app.processEvents()
        self.assertTrue(layer.isVisible())
        from schedule_helper.qt_common import animations_enabled
        self.assertEqual(layer._timer.isActive(), animations_enabled())  # Windows "animations off" draws the stars still
        self.theme.select(sparkle=False)
        self.assertFalse(layer.isVisible())
        self.assertFalse(layer._timer.isActive())
        self.theme.select("forest", sparkle=True)
        self.assertFalse(layer._timer.isActive())
        self.theme.select("chorong")
        self.assertEqual(layer._timer.isActive(), animations_enabled())
        rail.hide()
        self.app.processEvents()
        self.assertFalse(layer._timer.isActive())


if __name__ == "__main__":
    unittest.main()
