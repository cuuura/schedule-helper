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


from ui_ids import nav_action, preset_option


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
            everything = panel.findChildren(QRadioButton, "preferenceOption")  # the 표시할 화면 radios sit in a folded section
            rest = [option for option in everything if option.property("presetKey") == "panelEdgeRest"]
            self.assertEqual(len(rest), 2)  # 평소 상태 exists, but shows only for 가장자리로 비키기 (default: 화면 위에 띄우기)
            self.assertFalse(any(option.isVisible() for option in rest))
            radios = [option for option in everything if option not in rest]
            self.assertEqual(len(radios), 11)
            self.assertTrue(all(option.isVisible() for option in radios))
            self.assertEqual(sum(option.isChecked() for option in radios), 3)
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
        from PySide6.QtWidgets import QScrollArea

        app = QApplication.instance() or QApplication(["general-feedback", "-platform", "offscreen"])
        apply_theme(app)
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "settings.sqlite") as store:
            workspace = Workspace(store)
            workspace.clock.stop()
            workspace.resize(680, 760)
            workspace.show()
            try:
                nav_action(workspace, "settings").trigger()
                app.processEvents()
                panel = workspace.preferences_panel
                scroll = workspace.findChild(QScrollArea, "preferencesScroll")
                viewport = scroll.viewport()
                scrollbar = scroll.verticalScrollBar()

                def bounds(widget):
                    return widget.rect().translated(widget.mapTo(viewport, widget.rect().topLeft()))

                disclosure = panel.findChild(QToolButton, "prefs.sectionToggle.notify")
                for _ in range(4):
                    if viewport.rect().contains(bounds(disclosure).center()):
                        break
                    QTest.keyClick(scrollbar, Qt.Key_PageDown)
                    app.processEvents()
                self.assertTrue(viewport.rect().contains(bounds(disclosure).center()))
                QTest.mouseClick(disclosure, Qt.MouseButton.LeftButton)
                app.processEvents()
                stages = panel.findChild(QLineEdit, "prefs.stages")
                self.assertTrue(stages.isVisible())
                stages.setFocus()
                horizontal = scroll.horizontalScrollBar()

                def geometry():
                    return (f"viewport={viewport.rect()}, field={bounds(stages)}, "
                            f"horizontal={horizontal.value()}/{horizontal.minimum()}..{horizontal.maximum()}, "
                            f"vertical={scrollbar.value()}/{scrollbar.minimum()}..{scrollbar.maximum()}")

                def field_is_readable():
                    local = viewport.rect()
                    box = bounds(stages)
                    cursor = stages.mapTo(viewport, stages.cursorRect().center())
                    return local.top() <= box.top() and box.bottom() <= local.bottom() and local.contains(cursor)

                scroll.ensureWidgetVisible(stages, xmargin=0, ymargin=0)
                app.processEvents()
                # Scroll so the field is visible at the bottom of the actual viewport.
                scrollbar.setValue(scrollbar.value() + bounds(stages).bottom() - viewport.rect().bottom() + 1)
                app.processEvents()
                self.assertTrue(field_is_readable(), geometry())
                QTest.keyClick(stages, Qt.Key_A, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClicks(stages, "X")
                QTest.keyClick(stages, Qt.Key_Return)
                QTest.qWait(20)
                error = panel.findChild(QLabel, "prefs.error.stages")
                self.assertTrue(error.isVisible())
                self.assertIn("쉼표", error.text())
                self.assertEqual(error.parentWidget(), stages.parentWidget())
                self.assertGreater(bounds(error).top(), bounds(stages).bottom())
                self.assertTrue(field_is_readable(), geometry())
                flags = error.alignment().value | Qt.TextFlag.TextWordWrap.value
                error_text = error.fontMetrics().boundingRect(error.contentsRect(), flags, error.text())
                self.assertTrue(error.contentsRect().contains(error_text), (error_text, error.contentsRect(), geometry()))
                visible_text = error_text.translated(error.mapTo(viewport, error.rect().topLeft()))
                self.assertTrue(viewport.rect().contains(visible_text), (visible_text, geometry()))
                work_end_hint = panel.findChild(QLabel, "prefs.workEndHint")
                self.assertTrue(work_end_hint.isVisible())
                self.assertGreaterEqual(work_end_hint.height(), work_end_hint.heightForWidth(work_end_hint.width()))
                self.assertEqual(stages.accessibleDescription(), error.text())
                self.assertEqual(stages.text(), "X")
                self.assertIsNone(store.get_setting("notification_aggressive_minutes"))

                QTest.keyClick(stages, Qt.Key_A, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClicks(stages, "240,90,15")
                QTest.keyClick(stages, Qt.Key_Return)
                self.assertTrue(error.isHidden())
                self.assertEqual(store.get_setting("notification_aggressive_minutes"), "240,90,15")
            finally:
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
