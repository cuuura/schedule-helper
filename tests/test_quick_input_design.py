"""Verify that the styled review rows keep the Qt selection controls usable."""
from contextlib import ExitStack, closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QImage, QInputMethodEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class QuickInputDesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["schedule-input-design", "-platform", "offscreen"])

    def test_keyboard_capture_works_inside_text_and_memo_without_discarding_either(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_input import QuickInput

        image = QImage(str(Path(__file__).resolve().parents[1] / "poc2_fixtures" / "table.png"))
        self.assertFalse(image.isNull())
        clipboard = self.app.clipboard()
        self.addCleanup(clipboard.clear)
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "paste.sqlite3") as store:
            dialog = QuickInput(store)
            try:
                dialog.show()
                self.app.processEvents()
                for field, value in ((dialog.typed, "draft body"), (dialog.memo, "local memo")):
                    field.setFocus()
                    clipboard.setText(value)
                    QTest.keyClick(field, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
                    self.assertEqual(field.text(), value)
                    marked = image.copy()
                    marked.setPixel(0, 0, 0xff000000 + ord(value[0]))  # the same capture twice is refused (DI-03)
                    clipboard.setImage(marked)
                    QTest.keyClick(field, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
                    self.assertIsNotNone(dialog.source_id)
                    self.assertEqual(field.text(), value)
                saved = store.source(dialog.source_id)
                self.assertEqual(len(saved["images"]), 2)
                self.assertEqual(saved["memo"], "local memo")
                self.assertEqual(saved["input"], "")
                self.assertEqual(dialog.typed.text(), "draft body")
            finally:
                dialog.close()

    def test_two_capture_pages_keep_analysis_visible_and_show_only_existing_source_text(self):
        from schedule_helper.desktop import apply_theme
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_input import QuickInput
        from PySide6.QtWidgets import QLabel

        apply_theme(self.app)
        root = Path(__file__).resolve().parents[1] / "examples" / "registration"
        images = [("image/png", (root / f"notice-page-{index}.png").read_bytes()) for index in (1, 2)]
        body = "교육자료 배부 대상은 2학년입니다"
        memo = "두 페이지를 한 공문으로 등록"
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "captures.db") as store:
            store.set_setting("ai_engine", "claude-code")
            capture = store.create_source("", images, memo)
            mixed = store.create_source(body, images, memo)
            dialog = QuickInput(store, source_id=capture)
            try:
                dialog.show()
                dialog.resize(620, 570)

                def check_source(expected, *, preview):
                    dialog.source_id = expected
                    dialog.reload()
                    self.app.processEvents()
                    self.assertEqual(dialog.memo.text(), memo)
                    self.assertEqual([thumb.accessibleName() for thumb in dialog.findChildren(QLabel, "quickThumb")],
                                     ["원본 캡처 1", "원본 캡처 2"])
                    self.assertEqual(dialog.original.isVisible(), preview)
                    self.assertEqual(dialog.content_label.isVisible(), preview)
                    self.assertEqual(dialog.original.toPlainText(), body if preview else "")
                    control = dialog.analyze_button
                    bounds = control.rect().translated(control.mapTo(dialog, control.rect().topLeft()))
                    self.assertTrue(dialog.rect().contains(bounds), (dialog.rect(), bounds))
                    self.assertIs(dialog.childAt(bounds.center()), control)

                check_source(capture, preview=False)
                check_source(mixed, preview=True)
                check_source(capture, preview=False)
                self.assertEqual(store.tasks(), [])
                self.assertFalse(store.source(capture)["has_receipt"])
                self.assertFalse(store.source(mixed)["has_receipt"])
            finally:
                dialog.close()

    def test_enter_saves_original_once_without_ai_or_docking_chat_or_resizing(self):
        from PySide6.QtWidgets import QPushButton
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore

        root = Path(__file__).resolve().parents[1] / "examples" / "registration"
        images = [("image/png", (root / f"notice-page-{index}.png").read_bytes()) for index in (1, 2)]
        original = "교육자료 배부 대상은 2학년입니다"
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "workspace.db") as store, patch(
            "schedule_helper.claude.analyze_receipt"
        ) as analyze, patch("schedule_helper.qt_chat.propose_task_commands") as send_chat:
            source = store.create_source("", images, "두 페이지를 한 공문으로 등록")
            window = Workspace(store)
            window.show()
            window.toggle_chat()
            window.chat.question.setPlainText("이전 대화의 미전송 초안")
            window.open_input(source)
            dialog = window.dialog
            try:
                self.app.processEvents()
                before = dialog.size()
                dialog.typed.setFocus()
                composition = QInputMethodEvent()
                composition.setCommitString(original)
                self.app.sendEvent(dialog.typed, composition)
                QTest.keyClick(dialog.typed, Qt.Key.Key_Return)
                self.app.processEvents()
                saved = store.source(source)
                self.assertEqual(saved["input"], original)
                self.assertEqual(saved["images"], images)
                self.assertEqual(dialog.workspace.indexOf(window.chat), -1)
                self.assertEqual(dialog.size(), before)
                QTest.keyClick(dialog.typed, Qt.Key.Key_Enter)
                self.assertEqual(store.source(source)["input"], original)
                self.assertEqual(dialog.workspace.indexOf(window.chat), -1)
                dialog.memo.setFocus()
                dialog.memo.setText("보충 메모")
                QTest.keyClick(dialog.memo, Qt.Key.Key_Return)
                self.assertEqual(store.source(source)["memo"], "보충 메모")
                self.assertEqual(dialog.workspace.indexOf(window.chat), -1)
                open_chat = dialog.findChild(QPushButton, "quick.chat")
                self.assertEqual(open_chat.text(), "AI 대화")
                open_chat.setFocus()
                QTest.keyClick(open_chat, Qt.Key.Key_Return)
                self.assertGreaterEqual(dialog.workspace.indexOf(window.chat), 0)
                self.assertTrue(window.chat.isVisible())
                self.assertEqual(window.chat.question.toPlainText(), "이전 대화의 미전송 초안")
                analyze.assert_not_called()
                send_chat.assert_not_called()
            finally:
                dialog.close()
                window.clock.stop()
                window.close()

    def test_minimum_width_keeps_source_actions_and_native_checking_available(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_input import QuickInput

        image = (Path(__file__).resolve().parents[1] / "poc2_fixtures" / "table.png").read_bytes()
        evidence = "교무처 결과보고서를 작성한 뒤 2027-03-15까지 제출하세요."
        proposals = [
            {"title": "교무처 결과보고서 제출", "due_date": "2027-03-15",
             "date_status": "explicit", "date_evidence": evidence, "condition": "결과보고서를 작성한 뒤"},
            {"title": "별첨 서식 및 후속 일정을 담당자에게 확인",
             "due_date": None, "date_status": "none", "date_evidence": None},
        ]
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "design.sqlite3") as store, ExitStack() as stack:
            source = store.create_source(evidence, images=[("image/png", image)] * 5)
            dialog = stack.enter_context(closing(QuickInput(store, source_id=source, open_chat=lambda: None)))
            dialog.show()
            dialog.resize(540, 710)
            self.app.processEvents()
            self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)
            for control in (dialog.paste_button, dialog.attach_button, dialog.inspect_button, dialog.analyze_button):
                self.assertTrue(control.isVisible())
                bounds = control.rect().translated(control.mapTo(dialog, control.rect().topLeft()))
                self.assertTrue(dialog.rect().contains(bounds))
            self.assertGreater(dialog.previews.horizontalScrollBar().maximum(), 0)
            dialog.typed.setFocus()
            QTest.keyClicks(dialog.typed, "typed source text")
            QTest.keyClick(dialog.typed, Qt.Key.Key_Return)
            self.assertIn("typed source text", store.source(source)["input"])

            self.assertTrue(store.save_receipt(source, json.dumps({
                "document": {"number": None, "sender": "교무처", "issued": None, "evidence": "교무처"},
                "tasks": proposals,
            }, ensure_ascii=False)))
            self.assertEqual(store.replay_receipt(source), "applied")
            dialog.reload()
            dialog.grab()
            view = dialog.results
            self.assertIn("공문 정보 제안 · 교무처", dialog.source_identity.text())
            self.assertIn("공문 근거", dialog.source_evidence.text())
            first, second = view.item(0), view.item(1)
            self.assertIn("\n날짜 근거 · " + evidence, first.text())
            self.assertIn("원문 날짜 단서 · " + evidence, second.text())
            self.assertLessEqual(view.visualItemRect(first).right(), view.viewport().rect().right())
            self.assertGreater(view.visualItemRect(first).height(), view.visualItemRect(second).height())
            view.setCurrentRow(0)
            view.setFocus()
            QTest.keyClick(view, Qt.Key.Key_Space)
            self.assertEqual(first.checkState(), Qt.CheckState.Checked)
            dialog.grab()
            option = QStyleOptionViewItem()
            option.initFrom(view)
            option.rect = view.visualItemRect(first)
            option.widget = view
            view.itemDelegate().initStyleOption(option, view.indexFromItem(first))
            indicator = view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, view)
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=indicator.center())
            self.assertEqual(first.checkState(), Qt.CheckState.Unchecked)
            QTest.keyClick(view, Qt.Key.Key_Down)
            QTest.keyClick(view, Qt.Key.Key_Space)
            self.assertEqual(second.checkState(), Qt.CheckState.Checked)
            dialog.grab()

    def test_compact_screen_keeps_analysis_reachable_by_keyboard(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_input import QuickInput

        area = QRect(0, 0, 460, 350)
        screen = SimpleNamespace(availableGeometry=lambda: area)
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "compact.sqlite3") as store:
            store.set_setting("ai_engine", "claude-code")
            source = store.create_source("원문을 먼저 보관합니다.")
            dialog = QuickInput(store, source_id=source)
            try:
                dialog.show()
                self.app.processEvents()
                dialog._fit_to_screen(screen)
                self.app.processEvents()
                self.assertTrue(area.contains(dialog.frameGeometry()))
                self.assertGreater(dialog.scroll.verticalScrollBar().maximum(), 0)
                dialog.paste_button.setFocus()
                self.assertIs(dialog.focusWidget(), dialog.paste_button)
                for _ in range(20):
                    if dialog.focusWidget() is dialog.analyze_button:
                        break
                    self.assertTrue(dialog.focusNextChild())
                self.assertIs(dialog.focusWidget(), dialog.analyze_button)
                action_center = dialog.analyze_button.mapTo(dialog, dialog.analyze_button.rect().center())
                self.assertIs(dialog.childAt(action_center), dialog.analyze_button)
            finally:
                dialog.close()
                self.app.processEvents()
