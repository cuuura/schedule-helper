"""RC59: first-run wizard, wording and list context menus of the 2026-12-09 UI audit (UA-14, 17, 24, 33-36)."""
import os
import re
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtGui import QAction, QContextMenuEvent
    from PySide6.QtWidgets import QApplication, QMessageBox, QWizard
except ImportError:
    QApplication = None

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class FirstRunTests(unittest.TestCase):
    """UA-14 and UA-17."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["rc59", "-platform", "offscreen"])

    def setUp(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "first.db")
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.addCleanup(self.window.close)

    def tearDown(self):
        from schedule_helper import window_fit
        window_fit.AVAILABLE_OVERRIDE = None

    def open_wizard(self, reopened, step):
        from schedule_helper.onboarding import SetupWizard
        self.store.set_setting("setup_step", step)
        wizard = SetupWizard(self.window, reopened=reopened)
        self.addCleanup(wizard.deleteLater)
        wizard.show()
        self.app.processEvents()
        return wizard

    def test_reopened_setup_always_starts_at_the_first_page(self):
        for step in ("0", "1", "2", "3", "4"):
            wizard = self.open_wizard(True, step)
            self.assertEqual(wizard.currentId(), 0, step)
            self.assertEqual(wizard.windowTitle(), "처음 설정 다시 열기")
            wizard.close()

    def test_an_interrupted_first_run_still_resumes(self):
        for step in ("1", "3"):
            wizard = self.open_wizard(False, step)
            self.assertEqual(wizard.currentId(), int(step))
            self.assertEqual(wizard.windowTitle(), "첫 실행 · 시작 안내")
            wizard.close()

    def test_first_run_wizard_fits_910x512_and_keeps_its_buttons(self):
        from schedule_helper import window_fit
        window_fit.AVAILABLE_OVERRIDE = QSize(910, 512)
        wizard = self.open_wizard(False, "4")
        self.assertLessEqual(wizard.height(), 472)
        self.assertLessEqual(wizard.width(), 896)
        for which in (QWizard.WizardButton.BackButton, QWizard.WizardButton.FinishButton, QWizard.WizardButton.CancelButton):
            button = wizard.button(which)
            bottom = button.mapTo(wizard, button.rect().bottomRight())
            self.assertTrue(wizard.rect().contains(bottom), which)
        wizard.close()

    def test_guide_dialog_fits_and_closes_with_a_button(self):
        from PySide6.QtWidgets import QDialog

        from schedule_helper import window_fit
        window_fit.AVAILABLE_OVERRIDE = QSize(910, 512)
        wizard = self.open_wizard(False, "1")
        seen = {}

        def look(dialog):
            seen["size"] = dialog.size()
            return 0
        with mock.patch.object(QDialog, "exec", look):
            wizard.agent_button.click()
        self.assertLessEqual(seen["size"].height(), 472)
        self.assertLessEqual(seen["size"].width(), 896)
        wizard.close()


class WordingTests(unittest.TestCase):
    """UA-33..36 and the leftovers of the removed in-app AI analysis."""

    def source(self, name):
        return (ROOT / "schedule_helper" / name).read_text(encoding="utf-8")

    def test_removed_analysis_wording_is_gone(self):
        self.assertNotIn("구독 사용량", self.source("qt_preferences.py"))
        self.assertIn("자료를 보내지 않습니다.", self.source("qt_preferences.py"))
        self.assertNotIn("분석 응답", self.source("qt_input.py"))
        self.assertNotIn("분석을 마친", self.source("qt_voice.py"))
        store = self.source("desktop_store.py")
        for old in ("이전 AI 분석이 실패", "앱 안의 AI 분석 기능이"):
            self.assertNotIn(old, store)

    def test_ui_modules_do_not_mention_the_removed_analysis(self):
        pattern = re.compile(r"구독 사용량|분석 응답|AI 분석|Codex CLI|전송 정책")
        for path in sorted(p for p in (ROOT / "schedule_helper").glob("*.py") if not p.name.startswith("mcp_")):  # the AI-facing server text may name the old proposals
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line) and not line.lstrip().startswith("#"):
                    self.fail(f"{path.name}:{number}: {line.strip()}")


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class ListMenuTests(unittest.TestCase):
    """UA-24: 확인함 and 미처리 자료함 rows have a right-click menu with their own actions."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["rc59-menu", "-platform", "offscreen"])

    def setUp(self):
        from schedule_helper import qt_task_menu
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "menu.db")
        self.addCleanup(self.store.close)
        self.menus = []
        patcher = mock.patch.object(qt_task_menu, "_run", lambda menu, point: self.menus.append(menu))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.Workspace = Workspace

    def window(self):
        window = self.Workspace(self.store)
        window.clock.stop()
        window.resize(1240, 760)
        window.show()
        self.addCleanup(window.close)
        self.app.processEvents()
        return window

    def right_click(self, view, row):
        item = view.item(row)
        view.scrollToItem(item)
        point = view.visualItemRect(item).center()
        self.menus.clear()
        QApplication.sendEvent(view.viewport(), QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, view.viewport().mapToGlobal(point)))
        self.assertEqual(len(self.menus), 1)
        self.assertEqual(view.currentRow(), row)
        return self.menus[0]

    @staticmethod
    def texts(menu):
        return [action.text() for action in menu.actions() if not action.isSeparator()]

    def test_inbox_menu_for_waiting_and_excluded_materials(self):
        first = self.store.create_source("공문 하나\n내용")
        second = self.store.create_source("공문 둘")
        window = self.window()
        window.navigate("미처리 자료함")
        self.app.processEvents()
        inbox = window.inbox
        self.assertEqual(inbox.filters.currentIndex(), 0)
        menu = self.right_click(inbox.rows, 0)
        self.assertEqual(menu.objectName(), "inbox.contextMenu")
        self.assertEqual(self.texts(menu), ["원본 보기", "처리 화면 열기 (직접 등록)", "AI에 처리 요청", "처리 제외"])
        # 처리 제외 asks first (the same question as the quick input), then moves the material to 제외함
        with mock.patch("schedule_helper.qt_inbox.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            menu.findChild(QAction, "inbox.menu.dismiss").trigger()
        self.assertEqual(len(self.store.sources()), 2)
        with mock.patch("schedule_helper.qt_inbox.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            menu.findChild(QAction, "inbox.menu.dismiss").trigger()
        self.app.processEvents()
        self.assertEqual(len(self.store.sources()), 1)
        inbox.filters.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(inbox.rows.count(), 1)
        menu = self.right_click(inbox.rows, 0)
        self.assertEqual(self.texts(menu), ["원본 보기", "제외 취소", "영구 삭제…"])
        with mock.patch.object(QMessageBox, "exec", lambda self: 0), mock.patch.object(QMessageBox, "clickedButton", lambda self: None):
            menu.findChild(QAction, "inbox.menu.purge").trigger()  # the confirmation box declines: nothing is deleted
        self.assertEqual(inbox.rows.count(), 1)
        menu.findChild(QAction, "inbox.menu.restore").trigger()
        self.app.processEvents()
        self.assertEqual(inbox.groups[0].__len__(), 2)
        del first, second

    def test_inbox_process_item_opens_the_manual_registration_of_that_row(self):
        ident = self.store.create_source("직접 처리할 공문")
        window = self.window()
        window.navigate("미처리 자료함")
        self.app.processEvents()
        opened = []
        window.inbox.process_source = opened.append
        menu = self.right_click(window.inbox.rows, 0)
        menu.findChild(QAction, "inbox.menu.process").trigger()
        self.assertEqual(opened, [ident])

    def test_review_menu_has_the_row_actions_and_task_rows_keep_the_task_menu(self):
        from schedule_helper.planning import today
        task = self.store.add_manual("수업 결재 확인")
        window = self.window()
        due = today() - timedelta(days=1)
        with mock.patch("schedule_helper.planning_ui.ask_wait_settings", return_value=(f"{due.isoformat()} 09:00", False)):
            window.wait_task(task)
        window.navigate("확인함")
        self.app.processEvents()
        self.assertEqual(window.review_items[0]["kind"], "waiting")
        menu = self.right_click(window.entries, 0)
        self.assertEqual(menu.objectName(), "review.contextMenu")
        self.assertEqual(self.texts(menu), ["계속 대기", "이전 상태 복귀", "완료"])
        menu.findChild(QAction, "review.menu.restore").trigger()  # the row's own action: the waiting task goes back
        self.app.processEvents()
        self.assertFalse([r for r in window.review_items if r["kind"] == "waiting"])
        window.navigate("일자별 업무")
        self.app.processEvents()
        if window.entries.count():
            first = next((i for i in range(window.entries.count()) if isinstance(window.entries.item(i).data(Qt.ItemDataRole.UserRole), int)), None)
            if first is not None:
                self.assertEqual(self.right_click(window.entries, first).objectName(), "task.contextMenu")

    def test_review_menu_for_other_kinds_opens_the_row(self):
        from schedule_helper.qt_list_menu import build_review_menu
        window = self.window()
        window.review_items = [{"kind": "annual_cancel", "target": 1, "title": "연간 업무 확인", "caption": "연간", "category": ""}]
        with mock.patch.object(window, "_sync_review_actions"), mock.patch.object(window, "open_row") as open_row:
            window.entries.addItem("연간 업무 확인")
            window.entries.item(window.entries.count() - 1).setData(Qt.ItemDataRole.UserRole, "review/0")
            window.entries.setCurrentRow(window.entries.count() - 1)
            menu = build_review_menu(window, "review/0")
            self.assertEqual(self.texts(menu), ["열기"])
            menu.findChild(QAction, "review.menu.open").trigger()
            open_row.assert_called_once()


if __name__ == "__main__":
    unittest.main()
