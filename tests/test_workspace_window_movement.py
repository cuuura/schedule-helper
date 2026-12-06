import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication, QBoxLayout
    from schedule_helper.desktop import Workspace
except ImportError:
    QApplication = None
from schedule_helper.desktop_store import DesktopStore


from ui_ids import show_settings_category


@unittest.skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class WindowMovementTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        store = DesktopStore(Path(root.name) / "schedule.db")
        self.addCleanup(store.close)
        self.window = Workspace(store)
        self.addCleanup(self.window.close)
        self.window.show()
        self.app.processEvents()

    def test_native_move_does_not_navigate_calendar(self):
        month = self.window.view_month
        self.window.move(QPoint(5, 7))
        self.assertEqual(self.window.view_month, month)
        self.assertEqual(self.window.pos(), QPoint(5, 7))

    def test_settings_link_tracks_visible_page_and_lookup_has_one_answer(self):
        self.window.toggle_chat()
        chat = self.window.chat
        chat.question.setText("오늘 할 일 알려줘")
        chat.send_button.click()
        self.assertIn("찾은 업무가 없습니다", chat.history.toPlainText())
        self.assertNotIn("찾은 업무가 없습니다", chat.notice.text())
        self.window.navigate("설정")
        show_settings_category(self.window, "ai")
        self.assertTrue(chat.connection_button.isHidden())
        show_settings_category(self.window, "general")
        self.assertFalse(chat.connection_button.isHidden())
        self.window.navigate("통합 현황")
        self.assertFalse(chat.connection_button.isHidden())

    def test_new_workspace_fits_screen(self):
        area = self.window.screen().availableGeometry()
        frame = self.window.frameGeometry()
        self.assertLessEqual(frame.width(), area.width())
        self.assertLessEqual(frame.height(), area.height())

    def test_move_to_smaller_work_area_preserves_draft_and_fits_negative_origin(self):
        from unittest.mock import Mock
        self.window.toggle_chat()
        self.window.chat.question.setText("옮기는 중인 초안")
        self.window.resize(1240, 820)
        screen = Mock()
        screen.availableGeometry.return_value = QRect(-800, 0, 800, 600)
        self.window._on_screen_changed(screen)
        self.assertTrue(screen.availableGeometry().contains(self.window.frameGeometry()))
        self.assertEqual(self.window.chat.question.text(), "옮기는 중인 초안")

    def test_chat_dock_reflows_and_restores_draft_and_visibility(self):
        self.window.open_input()
        dialog = self.window.dialog
        self.window._chat_in_quick_input()
        chat = self.window.chat
        chat.question.setText("작성 중인 요청")
        dialog.resize(670, 560)
        self.app.processEvents()
        self.assertEqual(dialog.workspace.direction(), QBoxLayout.TopToBottom)
        self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)
        dialog.reject()
        self.assertTrue(chat.isHidden())
        self.window.toggle_chat()
        self.assertEqual(chat.question.text(), "작성 중인 요청")
