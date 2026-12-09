"""RC62 settings UI / store fixes: ES-03..ES-12, ES-19, ES-20, ES-22, ES-23."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QMessageBox
except ImportError:  # pragma: no cover
    QApplication = None

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.display_text import korean_error
from schedule_helper.korean_text import attach, josa


class StoreRules(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.store = DesktopStore(self.dir / "w.sqlite3", product_profile=True)
        self.addCleanup(self.store.close)

    def test_es03_empty_habit_text_says_habit(self):
        for text in ("", "   "):
            with self.assertRaisesRegex(ValueError, "습관 문구"):
                self.store.save_habit("category", text, "1")

    def test_es04_name_errors_say_what_is_wrong(self):
        with self.assertRaisesRegex(ValueError, "100자까지"):
            self.store.save_category("가" * 101)
        with self.assertRaisesRegex(ValueError, "보이지 않는 문자"):
            self.store.save_category("가\n나")
        with self.assertRaisesRegex(ValueError, "입력하세요"):
            self.store.save_category("  ")

    def test_es07_the_app_stops_at_the_same_30_categories_as_the_ai(self):
        from schedule_helper.workspace_metadata import CATEGORY_LIMIT

        while len(self.store.categories()) < CATEGORY_LIMIT:
            self.store.save_category(f"구분 {len(self.store.categories())}")
        with self.assertRaisesRegex(ValueError, "30개까지"):
            self.store.save_category("하나 더")
        victim = self.store.categories()[-1]["id"]
        self.store.delete_category(victim, archive=True)
        self.store.save_category("보관 뒤에는 추가 가능")

    def test_es09_archived_category_error_names_it(self):
        category = self.store.save_category("학사 보관")
        self.store.delete_category(category, archive=True)
        with self.assertRaisesRegex(ValueError, "‘학사 보관’은 없는 구분이거나 보관된 구분"):
            self.store.add_manual("업무", category="학사 보관")

    def test_es10_long_file_names_get_plain_words(self):
        error = OSError(3, "지정된 경로를 찾을 수 없습니다", "C:\\tmp\\.schedule-backup-x.sqlite3", 3, "C:\\tmp\\" + "가" * 300)
        text = korean_error(error)
        self.assertNotIn("WinError", text)
        self.assertNotIn(".schedule-backup", text)
        self.assertIn("너무", text)

    def test_es11_product_name_in_restore_refusal(self):
        from schedule_helper._desktop_schema import workspace_schema_plan

        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE other(x)")
            with self.assertRaisesRegex(ValueError, "업무 비서 업무 데이터베이스"):
                workspace_schema_plan(db)

    def test_es12_extra_backup_folder_refuses_the_database_folder_and_drive_root(self):
        from schedule_helper.planning import PlanningStore

        planning = PlanningStore(self.store)
        with self.assertRaisesRegex(ValueError, "업무 파일이 있는 폴더"):
            planning.set_additional_backup(self.dir)
        with self.assertRaisesRegex(ValueError, "루트"):
            planning.set_additional_backup(Path(self.dir.anchor))
        other = self.dir / "other"
        other.mkdir()
        warning = planning.set_additional_backup(other)  # same disk here: allowed with a warning
        self.assertTrue(warning is None or "같은 디스크" in warning)

    def test_es22_particles_follow_the_last_sound(self):
        self.assertEqual(attach("알림 강도", "을/를"), "알림 강도를")
        self.assertEqual(attach("업무 구분", "을/를"), "업무 구분을")
        self.assertEqual(attach("ChatGPT(Codex)", "을/를"), "ChatGPT(Codex)를")
        self.assertEqual(attach("Claude", "은/는"), "Claude는")
        self.assertEqual(attach("#3", "이/가"), "#3이")
        self.assertEqual(josa("서울", "으로/로"), "로")
        self.assertEqual(josa("학교", "으로/로"), "로")
        self.assertEqual(josa("집", "으로/로"), "으로")
        self.assertEqual(josa("‘공문’", "이/가"), "이")


@unittest.skipIf(QApplication is None, "Qt needs PySide6")
class Screens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["rc62", "-platform", "offscreen"])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.store = DesktopStore(self.dir / "w.sqlite3", product_profile=True)
        self.addCleanup(self.store.close)

    def dispose(self, widget):
        """Delete a window before the store closes: a stray timer on a closed database would print tracebacks later."""
        from PySide6.QtCore import QCoreApplication, QEvent

        def gone():
            widget.close()
            widget.deleteLater()
            QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)
        self.addCleanup(gone)

    def test_es05_es06_es23_metadata_panel(self):
        from schedule_helper.qt_workspace_metadata import WorkspaceMetadataPanel, habit_sentence
        from schedule_helper.settings_changes import SettingsChangeLog

        log = SettingsChangeLog()
        panel = WorkspaceMetadataPanel(self.store, lambda: None)
        panel.log = log
        self.addCleanup(panel.deleteLater)
        panel.category_rows.clearSelection()
        panel.category_rows.setCurrentRow(-1)
        panel._remove_category(True)
        self.assertIn("선택한 항목이 없습니다", panel.category_notice.text())
        panel.habit_rows.setCurrentRow(-1)
        panel._stop_habit()
        self.assertIn("선택한 항목이 없습니다", panel.notice.text())
        self.assertNotIn("저장했습니다", panel.notice.text())
        self.store.save_habit("category", "공문", str(self.store.categories()[0]["id"]), priority=0)
        self.store.save_habit("category", "공문", str(self.store.categories()[0]["id"]), priority=5)
        rows = self.store.work_habits()
        names = {str(r["id"]): r["name"] for r in self.store.categories()}
        sentences = {habit_sentence(r, names) for r in rows}
        self.assertEqual(len(sentences), len(rows))
        self.assertTrue(any("우선순위 5" in s for s in sentences))
        panel.refresh()
        panel.habit_rows.setCurrentRow(0)
        panel._stop_habit()
        panel.refresh()
        panel.habit_rows.setCurrentRow(0)
        stopped = panel._selected(panel.habit_rows)
        if stopped["enabled"]:
            panel.habit_rows.setCurrentRow(1)
        panel._stop_habit()
        self.assertIn("이미 중지", panel.notice.text())
        panel.reset_habit_defaults()  # nothing is switched on
        self.assertEqual(log.info[0], "habits")
        self.assertIn("이미 기본값", log.info[1])

    def test_es23_footer_shows_the_already_default_message(self):
        from schedule_helper.qt_settings_nav import SettingsFooter
        from schedule_helper.settings_changes import SettingsChangeLog

        log = SettingsChangeLog()
        footer = SettingsFooter("general", log, lambda: log.tell("general", "이미 기본값입니다. 바꿀 것이 없습니다."))
        self.addCleanup(footer.deleteLater)
        footer.reset_button.click()
        self.assertIn("이미 기본값입니다", footer.line.text())

    def test_es08_es09_open_quick_form_follows_settings(self):
        from schedule_helper import metadata_bus
        from schedule_helper.qt_common import manual_form

        category = self.store.save_category("학사")
        self.store.save_habit("category", "공문", str(category))
        from PySide6.QtWidgets import QWidget

        parent = QWidget()
        parent.store = self.store
        self.addCleanup(parent.deleteLater)
        form = manual_form(parent, quick=True)
        self.addCleanup(form.deleteLater)
        name = form.findChild(QLineEdit, "manual.name")
        combo = form.findChild(QComboBox, "manual.category")
        name.setText("공문 회신")
        self.assertEqual(combo.currentText(), "학사")
        habit = [h for h in self.store.work_habits()][0]
        self.store.save_habit(habit["kind"], habit["match_text"], habit["effect"], enabled=False, habit_id=habit["id"],
                              expected_revision=habit["revision"])
        metadata_bus.notify()  # the settings page announces the change
        self.assertEqual(combo.currentText(), "미분류")  # the stopped habit no longer fills the category
        self.store.save_category("다른 구분")
        metadata_bus.notify()
        self.assertGreaterEqual(combo.findText("다른 구분"), 0)
        combo.setCurrentIndex(combo.findText("다른 구분"))
        self.store.delete_category(self.store.categories()[-1]["id"], archive=True)
        metadata_bus.notify()
        self.assertEqual(combo.findText("다른 구분"), -1)
        self.assertEqual(combo.currentText(), "미분류")

    def test_es19_reopened_setup_keeps_a_completed_user_completed(self):
        from schedule_helper import onboarding

        self.store.set_setting("setup_completed_version", "1")
        from schedule_helper.desktop import Workspace

        workspace = Workspace(self.store)
        self.dispose(workspace)
        wizard = onboarding.SetupWizard(workspace, reopened=True)
        self.addCleanup(wizard.deleteLater)
        wizard.next()
        wizard.reject()
        row = self.store._connection.execute("SELECT disposition,completed_utc IS NOT NULL FROM onboarding_state").fetchone()
        self.assertEqual(tuple(row), ("completed", 1))

    def test_es20_inbox_has_a_dismiss_button(self):
        from schedule_helper.qt_inbox import MaterialsInbox

        source = self.store.create_source("자료 하나")
        from schedule_helper.desktop import Workspace

        window = Workspace(self.store)
        self.dispose(window)
        window.navigate("미처리 자료함")
        window.show()
        self.app.processEvents()
        inbox = window.findChild(MaterialsInbox)
        self.assertIsNotNone(inbox)
        window.refresh()
        self.assertEqual(inbox.rows.count(), 1)
        inbox.rows.setCurrentRow(0)
        inbox.sync_actions()
        self.assertTrue(inbox.dismiss.isEnabled() and not inbox.dismiss.isHidden())
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            inbox.dismiss.click()
        self.assertEqual(self.store.source(source)["state"], "dismissed")


if __name__ == "__main__":
    unittest.main()
