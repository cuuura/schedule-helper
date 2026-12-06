"""Product-side keyboard, persistence, and layout checks for general settings."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

try:
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QRadioButton, QToolButton, QWidget
except ImportError:
    QApplication = None


from ui_ids import preset_option


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class GeneralPreferencesTests(unittest.TestCase):
    def test_presets_are_visible_and_change_with_arrow_keys_while_advanced_settings_stay_folded(self):
        from schedule_helper.desktop import apply_theme
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_preferences import PreferencesPanel

        app = QApplication.instance() or QApplication(["general-preferences", "-platform", "offscreen"])
        apply_theme(app)
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "settings.sqlite") as store:
            panel = PreferencesPanel(store, lambda: None, ordinary_workspace=False)
            panel.resize(650, 600)
            panel.show()
            app.processEvents()
            radios = panel.findChildren(QRadioButton, "preferenceOption")  # the 표시할 화면 radios sit in a folded section
            self.assertEqual(len(radios), 14)
            self.assertTrue(all(option.isVisible() for option in radios))
            self.assertEqual(sum(option.isChecked() for option in radios), 4)
            normal = preset_option(panel, "notificationMode", 1)
            normal.setFocus()
            QTest.keyClick(normal, Qt.Key_Left)
            self.assertEqual(store.get_setting("notification_mode"), "0")
            self.assertTrue(preset_option(panel, "notificationMode", 0).isChecked())
            self.assertTrue(any("패널" in label.text() and label.isVisible() and label.objectName() == "presetHint"
                                for label in panel.findChildren(QLabel)))
            work_end = next(field for field in panel.findChildren(QLineEdit) if field.accessibleName() == "근무 종료 시각")
            self.assertTrue(work_end.isVisible())
            self.assertTrue(work_end.isEnabled())
            self.assertEqual(work_end.text(), "")  # empty means 설정 안 함
            self.assertIsNone(store.get_setting("work_end"))
            disclosure = panel.findChild(QToolButton, "prefs.sectionToggle.notify")
            advanced = panel.findChild(QWidget, "prefs.sectionBody.notify")
            self.assertTrue(advanced.isHidden())
            QTest.keyClick(disclosure, Qt.Key_Space)
            self.assertFalse(advanced.isHidden())
            self.assertTrue(advanced.isVisible())
            panel.close()
            panel.deleteLater()
            QCoreApplication.sendPostedEvents(panel, QEvent.Type.DeferredDelete)

    def test_narrow_settings_show_a_field_error_under_the_field_when_scrolled(self):
        from schedule_helper.desktop import Workspace, apply_theme
        from schedule_helper.desktop_store import DesktopStore
        from PySide6.QtWidgets import QLineEdit, QScrollArea

        app = QApplication.instance() or QApplication(["general-feedback", "-platform", "offscreen"])
        apply_theme(app)
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "settings.sqlite") as store:
            workspace = Workspace(store)
            workspace.resize(680, 760)  # the page footer (change line, undo scope) takes about 50 px; the AI가 바꿀 때 effect line about 40 px
            workspace.navigate("설정")
            workspace.show()
            app.processEvents()
            panel = workspace.preferences_panel
            scroll = workspace.findChild(QScrollArea, "preferencesScroll")
            disclosure = panel.findChild(QToolButton, "prefs.sectionToggle.notify")
            self.assertTrue(scroll.viewport().rect().contains(disclosure.mapTo(scroll.viewport(), disclosure.rect().center())))
            QTest.keyClick(disclosure, Qt.Key_Space)
            # Wait for the newly visible group to update the scroll range, and
            # constrain the viewport independently of platform font metrics.
            scroll.setMaximumHeight(240)
            app.processEvents()
            stages = next(field for field in panel.findChildren(QLineEdit) if field.accessibleName() == "적극적 알림 마감 전 분")
            self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
            scroll.ensureWidgetVisible(stages)
            self.assertGreater(scroll.verticalScrollBar().value(), 0)
            self.assertTrue(scroll.viewport().rect().contains(stages.mapTo(scroll.viewport(), stages.rect().center())))
            stages.setText("X")
            stages.editingFinished.emit()
            app.processEvents()
            error = panel.findChild(QLabel, "prefs.error.stages")
            self.assertTrue(error.isVisible())
            self.assertIn("쉼표", error.text())
            # The error sits directly under its field, so it scrolls into view with the field.
            self.assertEqual(error.parentWidget(), stages.parentWidget())
            self.assertGreater(error.mapTo(stages.parentWidget(), error.rect().topLeft()).y(), 0)
            scroll.ensureWidgetVisible(error)
            self.assertTrue(scroll.viewport().rect().contains(error.mapTo(scroll.viewport(), error.rect().center())))
            self.assertEqual(stages.text(), "X")
            self.assertIsNone(store.get_setting("notification_aggressive_minutes"))
            self.assertGreater(scroll.verticalScrollBar().value(), 0)
            workspace.close()
            workspace.deleteLater()
            QCoreApplication.sendPostedEvents(workspace, QEvent.Type.DeferredDelete)

    def test_updates_from_the_setup_wizard_and_new_tasks_show_in_the_existing_settings_panel(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QComboBox
        from schedule_helper.desktop import Workspace, apply_theme
        from schedule_helper.desktop_store import DesktopStore

        app = QApplication.instance() or QApplication(["general-wizard", "-platform", "offscreen"])
        apply_theme(app)
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "settings.sqlite") as store:
            workspace = Workspace(store)
            panel = workspace.preferences_panel
            workspace.resize(750, 700)
            workspace.navigate("설정")
            panel.findChild(QToolButton, "prefs.sectionToggle.notify").click()
            target = next(combo for combo in panel.findChildren(QComboBox) if combo.accessibleName() == "업무별 알림 대상")
            self.assertFalse(target.isEnabled())
            new_id = store.add_manual("신규 업무")

            def complete():
                store.set_setting("work_end", "16:45")
                store.set_setting("notification_mode", "0")
                return 1

            with patch("schedule_helper.onboarding.SetupWizard.exec", side_effect=complete):
                workspace.open_setup()
            work_end = next(field for field in panel.findChildren(QLineEdit) if field.accessibleName() == "근무 종료 시각")
            self.assertTrue(work_end.isEnabled())
            self.assertEqual(work_end.text(), "16:45")
            self.assertEqual(target.currentData(), str(new_id))
            self.assertTrue(preset_option(panel, "notificationMode", 0).isChecked())
            workspace.close()
            workspace.deleteLater()
            QCoreApplication.sendPostedEvents(workspace, QEvent.Type.DeferredDelete)
