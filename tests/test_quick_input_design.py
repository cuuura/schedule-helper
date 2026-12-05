"""Verify that the styled review rows keep the Qt selection controls usable."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class QuickInputDesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["schedule-input-design", "-platform", "offscreen"])

    def test_minimum_width_keeps_source_actions_and_native_checking_available(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_input import QuickInput

        image = (Path(__file__).resolve().parents[1] / "poc2_fixtures" / "table.png").read_bytes()
        evidence = "교무처가 안내한 변경 사유를 확인한 뒤 2027-03-15까지 제출하세요."
        proposals = [
            {"title": "교무처 결과보고서 제출", "due_date": "2027-03-15",
             "date_status": "explicit", "date_evidence": evidence},
            {"title": "별첨 서식 및 후속 일정을 담당자에게 확인",
             "due_date": None, "date_status": "none", "date_evidence": None},
        ]
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "design.sqlite3") as store:
            source = store.create_source(evidence, images=[("image/png", image)] * 5)
            dialog = QuickInput(store, source_id=source, open_chat=lambda: None)
            self.addCleanup(dialog.close)
            dialog.show()
            dialog.resize(1, 640)
            self.app.processEvents()
            self.assertEqual(dialog.width(), dialog.minimumSizeHint().width())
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
