"""'AI에 처리 요청' buttons of the inbox and the Enter-to-send composer of Quick Input (bundle C, items 31/32/34/35)."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf
from urllib.parse import parse_qs, unquote, urlparse

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from schedule_helper.desktop_store import DesktopStore

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from schedule_helper import qt_ai_request as ar
    from schedule_helper import qt_input, qt_inbox
except ImportError:
    QApplication = None


def connect(store, name):
    store.set_setting("agent.last_tool_call", json.dumps({"name": name, "at": datetime.now(timezone.utc).isoformat()}))


@skipIf(QApplication is None, "Qt requires PySide6")
class AiRequestTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["ai-request", "-platform", "offscreen"])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "w.sqlite3")
        self.addCleanup(self.store.close)
        self.opened = []
        self.guide = []

    def request(self, prompt="p"):
        return ar.request_ai(self.store, prompt, open_url=lambda url: self.opened.append(url) or True,
                             open_guide=lambda: self.guide.append(1), registered=lambda scheme: True)

    def test_prompts_use_real_tool_names_ids_only_and_stay_short(self):
        from schedule_helper.mcp_server import TOOLS
        names = {tool["name"] for tool in TOOLS}
        for text in (ar.item_prompt(7), ar.all_prompt(), ar.composed_prompt(7)):
            self.assertLess(len(text), 150, text)
            for word in ("list_inbox", "read_inbox_item", "file_inbox_item"):
                if word in text:
                    self.assertIn(word, names)
        self.assertIn("#7", ar.item_prompt(7))
        self.assertNotIn("#", ar.all_prompt())

    def test_connected_claude_opens_claude_link_with_the_prompt_and_copies_it(self):
        connect(self.store, "claude-ai")
        result = self.request(ar.item_prompt(3))
        self.assertEqual(result.outcome, "opened")
        self.assertEqual(result.message, "Claude 창에 요청을 써 두었습니다. 전송만 누르세요.")
        url = urlparse(self.opened[0])
        self.assertEqual((url.scheme, url.netloc, url.path), ("claude", "claude.ai", "/new"))
        self.assertEqual(parse_qs(url.query)["q"][0], ar.item_prompt(3))
        self.assertEqual(QApplication.clipboard().text(), ar.item_prompt(3))
        self.assertFalse(self.guide)

    def test_connected_codex_uses_the_codex_link(self):
        connect(self.store, "codex-mcp-client")
        self.assertEqual(self.request(ar.all_prompt()).outcome, "opened")
        self.assertTrue(self.opened[0].startswith("codex://new?prompt="))
        self.assertEqual(unquote(self.opened[0].split("prompt=", 1)[1]), ar.all_prompt())

    def test_not_connected_shows_the_guide_and_opens_no_link(self):
        result = self.request("x")
        self.assertEqual(result.outcome, "no_ai")
        self.assertEqual(self.guide, [1])
        self.assertEqual(self.opened, [])

    def test_missing_protocol_copies_the_prompt_and_shows_the_guide(self):
        connect(self.store, "claude-ai")
        result = ar.request_ai(self.store, "복사할 문장", open_url=lambda url: self.opened.append(url) or True,
                               open_guide=lambda: self.guide.append(1), registered=lambda scheme: False)
        self.assertEqual((result.outcome, self.opened, self.guide), ("copied", [], [1]))
        self.assertEqual(QApplication.clipboard().text(), "복사할 문장")
        self.assertIn("붙여 넣", result.message)

    def inbox(self):
        for text in ("첫 자료", "둘째 자료"):
            self.store.create_source(text, [], "")
        inbox = qt_inbox.MaterialsInbox(self.store, lambda i: None)
        self.addCleanup(inbox.deleteLater)
        inbox.refresh(self.store.sources(include_dismissed=True))
        inbox.show()
        return inbox

    def test_inbox_buttons_and_menu_request_the_selected_item_or_all(self):
        connect(self.store, "claude-ai")
        inbox = self.inbox()
        with mock.patch.object(qt_inbox, "request_ai", side_effect=lambda store, prompt, **kw: self.request(prompt)):
            inbox.rows.setCurrentRow(0)
            ident = inbox.selected_id()
            inbox.ask_one.click()
            self.assertEqual(parse_qs(urlparse(self.opened[-1]).query)["q"][0], ar.item_prompt(ident))
            self.assertIn("전송만 누르세요", inbox.ai_notice.text())
            self.assertFalse(inbox.ai_notice.isHidden())
            inbox.ask_all.click()
            self.assertEqual(parse_qs(urlparse(self.opened[-1]).query)["q"][0], ar.all_prompt())
            menu = inbox.build_menu(ident)
            action = next(a for a in menu.actions() if a.objectName() == "inbox.menu.askAi")
            action.trigger()
            self.assertEqual(len(self.opened), 3)

    def test_inbox_excluded_tab_has_no_request_buttons_and_all_needs_waiting_items(self):
        inbox = self.inbox()
        inbox.filters.setCurrentIndex(1)
        self.assertTrue(inbox.ask_one.isHidden() and inbox.ask_all.isHidden())
        empty = qt_inbox.MaterialsInbox(self.store, lambda i: None)
        empty.refresh([])
        self.assertFalse(empty.ask_all.isEnabled())

    def composer(self):
        dialog = qt_input.QuickInput(self.store)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        return dialog

    def test_enter_saves_first_then_sends_the_new_item_number(self):
        connect(self.store, "claude-ai")
        dialog = self.composer()
        with mock.patch.object(qt_input, "request_ai", side_effect=lambda store, prompt, **kw: self.request(prompt)), \
                mock.patch.object(qt_input, "SENT_CLOSE_MS", 10 ** 7):
            dialog.typed.setText("내일까지 보고서 제출")
            QTest.keyClick(dialog.typed, Qt.Key.Key_Return)
        ident = dialog.source_id
        self.assertEqual(self.store.source(ident)["input"], "내일까지 보고서 제출")
        self.assertEqual(parse_qs(urlparse(self.opened[0]).query)["q"][0], ar.composed_prompt(ident))
        self.assertIn(f"#{ident}", dialog.message.text())
        self.assertFalse(dialog.typed.isEnabled())

    def test_ctrl_enter_only_stores_and_shift_enter_is_a_newline(self):
        dialog = self.composer()
        with mock.patch.object(qt_input, "request_ai") as request:
            dialog.typed.setText("한 줄")
            QTest.keyClick(dialog.typed, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(dialog.typed.text(), "한 줄\n" if dialog.typed.textCursor().atEnd() else dialog.typed.text())
            self.assertIn("\n", dialog.typed.text())
            self.assertIsNone(dialog.source_id)
            QTest.keyClick(dialog.typed, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        request.assert_not_called()
        self.assertIsNotNone(dialog.source_id)
        self.assertFalse(dialog.isVisible())

    def test_enter_while_composing_korean_only_commits(self):
        dialog = self.composer()
        dialog.typed.setText("가")
        dialog.typed.composing = True
        with mock.patch.object(qt_input, "request_ai") as request, \
                mock.patch.object(qt_input.QApplication, "inputMethod") as method:
            QTest.keyClick(dialog.typed, Qt.Key.Key_Return)
        method.return_value.commit.assert_called_once()
        request.assert_not_called()
        self.assertIsNone(dialog.source_id)

    def test_pasted_screenshot_becomes_a_removable_chip_and_not_connected_still_saves(self):
        from PySide6.QtGui import QColor, QImage
        image = QImage(40, 30, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        QApplication.clipboard().setImage(image)
        dialog = self.composer()
        dialog.typed.setFocus()
        dialog.paste()
        self.assertEqual(len(dialog.thumb_remove_buttons), 1)
        with mock.patch.object(qt_input, "request_ai", side_effect=lambda store, prompt, **kw: self.request(prompt)):
            dialog.thumb_remove_buttons[0].click()
            self.assertEqual(len(dialog.thumb_remove_buttons), 0)
            dialog.typed.setText("글")
            dialog.send_button.click()
        self.assertEqual(self.guide, [1])
        self.assertEqual(self.opened, [])
        self.assertIsNotNone(self.store.source(dialog.source_id))
        self.assertIn("연결", dialog.message.text())

    def test_details_expander_holds_the_source_fields(self):
        dialog = self.composer()
        self.assertTrue(dialog.details.isHidden())
        dialog.details_button.click()
        self.assertFalse(dialog.details.isHidden())
        self.assertTrue(dialog.memo.isVisible())

    def test_expanding_details_on_a_small_screen_keeps_the_window_inside_and_the_memo_in_view(self):
        from PySide6.QtCore import QPoint, QRect

        class Screen:
            def availableGeometry(self):
                return QRect(0, 0, 1024, 720)

        with mock.patch.object(qt_input.QuickInput, "screen", return_value=Screen()):
            dialog = qt_input.QuickInput(self.store)
            self.addCleanup(dialog.deleteLater)
            dialog.move(0, 10)
            dialog.show()
            self.app.processEvents()
            dialog.details_button.click()
            for _ in range(3):
                self.app.processEvents()
            area = QRect(0, 0, 1024, 720)
            self.assertTrue(area.contains(dialog.geometry()), dialog.geometry())
            viewport = dialog.scroll.viewport()
            top_left = dialog.memo.mapTo(viewport, QPoint(0, 0))
            memo = QRect(top_left, dialog.memo.size())
            self.assertTrue(viewport.rect().contains(memo), (memo, viewport.rect()))
