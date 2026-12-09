import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QPushButton
except ImportError:
    QApplication = None


from ui_ids import button, show_settings_category


@unittest.skipIf(QApplication is None, "Qt needs PySide6")
class WorkspaceMetadataUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["workspace-metadata", "-platform", "offscreen"])

    def delete_widget(self, widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)

    def test_settings_creates_category_by_dialog_and_isolates_other_tabs(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore

        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "settings.sqlite") as store:
            window = Workspace(store)
            try:
                window.navigate("설정")
                show_settings_category(window, "categories")
                window.show()
                self.app.processEvents()
                panel = window.metadata_settings
                self.assertEqual(panel.category_rows.count(), 3)
                self.assertEqual(panel.habit_rows.count(), 0)
                result = []

                def save():
                    editor = self.app.activeModalWidget()
                    if editor is None:
                        return
                    result.append(editor.windowTitle())
                    editor.findChildren(QLineEdit)[0].setText("행사 지원")
                    editor.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()

                QTimer.singleShot(30, save)
                button(window, "meta.categoryAdd").click()
                self.assertEqual(result, ["업무 구분 편집"])
                self.assertEqual(panel.category_rows.count(), 4)
                self.assertIn("행사 지원", store.ai_categories())
                self.assertEqual(window.ai_page.objectName(), "settingsPage.ai")
            finally:
                self.delete_widget(window)


    def test_workspace_refresh_redraws_the_category_page_after_an_outside_change_only(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore

        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "outside.sqlite") as store:
            window = Workspace(store)
            try:
                window.navigate("설정")
                show_settings_category(window, "categories")
                window.show()
                self.app.processEvents()
                panel = window.metadata_settings
                panel.category_rows.setCurrentRow(1)
                window.refresh()
                self.assertEqual(panel.category_rows.currentRow(), 1)  # nothing changed: the selection stays
                with DesktopStore(Path(directory) / "outside.sqlite") as other:  # the MCP server is another process
                    other.save_category("사내인프라")
                window.refresh()
                self.assertEqual(panel.category_rows.count(), 4)
                self.assertEqual(panel.category_rows.item(3).text(), "사내인프라")
                self.assertIn("사내인프라", [window.category.itemData(i) for i in range(window.category.count())])
            finally:
                self.delete_widget(window)

    def test_learned_suggestion_refreshes_on_reopen_and_can_be_approved_and_undone(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.operations import save_details
        from schedule_helper.qt_workspace_metadata import WorkspaceMetadataPanel

        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "habits.sqlite") as store:
            store.set_setting("rule_auto_learning", "1")
            panel = WorkspaceMetadataPanel(store, lambda: None)
            try:
                panel.show()
                self.assertIn("없습니다", panel.suggestion_rows.item(0).text())
                panel.hide()
                title = "담당자 회신 점검"
                details = dict(condition="", completion_check="", priority=0, lead_days=0, habit_start_days=3)
                for _ in range(3):
                    task_id = store.add_manual(title, "2030-12-31")
                    task = next(row for row in store.tasks() if row["id"] == task_id)
                    save_details(store, task, title, task["due"], details, "")
                panel.show()
                self.assertIn("3건 교정", panel.suggestion_rows.item(0).text())
                panel.suggestion_rows.setCurrentRow(0)
                buttons = {button.text(): button for button in panel.findChildren(QPushButton)}
                from PySide6.QtWidgets import QMessageBox
                with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                    buttons["제안 승인…"].click()
                self.assertEqual(store.habits_for(title)["effects"], {})
                with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                    buttons["제안 승인…"].click()
                self.assertEqual(store.habits_for(title)["effects"], {"reminder_start": "3"})
                self.assertIn("승인됨", panel.suggestion_rows.item(0).text())
                panel.suggestion_rows.setCurrentRow(0)
                buttons["제안 승인 취소"].click()
                self.assertEqual(store.habits_for(title)["effects"], {})
            finally:
                self.delete_widget(panel)
