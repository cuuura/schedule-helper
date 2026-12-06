"""Verify that the styled review rows keep the Qt selection controls usable."""
from contextlib import ExitStack, closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

try:
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QImage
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
                    clipboard.setImage(image)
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
                    self.assertTrue(dialog.scroll.focusNextChild())
                self.assertIs(dialog.focusWidget(), dialog.analyze_button)
                viewport = dialog.scroll.viewport()
                action_center = dialog.analyze_button.mapTo(viewport, dialog.analyze_button.rect().center())
                self.assertTrue(viewport.rect().contains(action_center))
            finally:
                dialog.close()
                self.app.processEvents()
