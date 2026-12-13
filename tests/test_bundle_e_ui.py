"""Bundle E: quick popup date error, composer chip previews, folded 공문 정보, AI usage example cards."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFrame, QLabel, QLineEdit, QPushButton,
                                   QToolButton, QWidget)
except ImportError:
    QApplication = None


def png(width=64, height=48):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#5b8bd0"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return ("image/png", bytes(data))


class HeaderFieldsTests(unittest.TestCase):
    def test_a_complete_unambiguous_header_is_read(self):
        from schedule_helper.operations import header_document_fields

        self.assertEqual(header_document_fields(["공문번호: 교무-1\n발신: 교육청\n시행일: 2026. 12. 1.\n본문"]),
                         ("교무-1", "교육청", "2026-12-01"))

    def test_an_incomplete_or_conflicting_header_is_not_used(self):
        from schedule_helper.operations import header_document_fields

        self.assertIsNone(header_document_fields(["공문번호: 교무-1\n발신: 교육청"]))
        self.assertIsNone(header_document_fields(["공문번호: A-1\n발신: 교육청\n시행일: 2026-12-01\n공문번호: B-2"]))
        self.assertIsNone(header_document_fields(["공문번호: A-1\n발신: 교육청\n시행일: 곧"]))
        self.assertIsNone(header_document_fields(["", None]))


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class BundleETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["bundle-e", "-platform", "offscreen"])

    # 04 --------------------------------------------------------------------------------------------------
    def test_04_the_date_error_is_short_sits_under_the_date_and_the_popup_grows(self):
        from schedule_helper.qt_common import manual_form

        holder = self.holder = QWidget()
        dialog = manual_form(holder, quick=True, register=lambda fields: None)
        dialog.show()
        self.addCleanup(dialog.reject)
        dialog.findChild(QToolButton, "manual.linkToggle").setChecked(True)
        dialog.findChild(QLineEdit, "manual.name").setText("제출")
        dialog.findChild(QLineEdit, "manual.linkLabel").setText("양식")
        dialog.findChild(QLineEdit, "manual.due").setText("다음주")
        self.app.processEvents()
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
        self.app.processEvents()
        due_error = dialog.findChild(QLabel, "manual.dueError")
        self.assertTrue(due_error.isVisible())
        self.assertIn("알아보지 못했습니다", due_error.text())
        self.assertLess(len(due_error.text()), 60)
        self.assertEqual(dialog.findChild(QLabel, "manual.error").text(), "")
        self.assertIn("이번 주 금", due_error.toolTip())
        deadline = dialog.findChild(QLineEdit, "manual.due")
        self.assertLess(deadline.mapTo(dialog, deadline.rect().bottomLeft()).y(),
                        due_error.mapTo(dialog, due_error.rect().topLeft()).y())
        label = dialog.findChild(QLineEdit, "manual.linkLabel")
        self.assertTrue(label.isVisible())
        self.assertLessEqual(label.mapTo(dialog, label.rect().bottomLeft()).y(), dialog.height())
        deadline.setText("내일")
        self.assertFalse(due_error.isVisible())

    # 12 --------------------------------------------------------------------------------------------------
    def test_12_chips_open_previews_from_mouse_and_keyboard(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_input import QuickInput

        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "chips.sqlite3") as store:
            dialog = QuickInput(store)
            self.addCleanup(dialog.close)
            dialog.show()
            dialog.add(images=[png()], documents=[{"file_name": "계획.txt", "data": b"abc", "status": "extracted",
                                                  "extracted_text": "abc", "detail": ""}])
            self.app.processEvents()
            chips = [f for f in dialog.findChildren(QFrame) if f.objectName() == "quickChip"]
            self.assertEqual(len(chips), 2)
            self.assertEqual(chips[0].focusPolicy(), Qt.FocusPolicy.StrongFocus)
            QTest.keyClick(chips[0], Qt.Key.Key_Return)
            preview = dialog.chip_preview
            self.assertEqual(preview.objectName(), "quick.capturePreview")
            self.assertTrue(preview.isVisible())
            preview.close()
            QTest.keyClick(chips[1], Qt.Key.Key_Space)
            preview = dialog.chip_preview
            self.assertEqual(preview.objectName(), "quick.filePreview")
            texts = [label.text() for label in preview.findChildren(QLabel)]
            self.assertIn("계획.txt", texts)
            self.assertTrue(any("3바이트" in text for text in texts), texts)
            opener = preview.findChild(QPushButton, "quick.previewOpen")
            self.assertTrue(opener.isEnabled())
            with mock.patch("schedule_helper.qt_details.open_with_default_app", return_value=True) as opened:
                opener.click()
            self.assertEqual(opened.call_count, 1)
            preview.close()
            remove = dialog.findChildren(QPushButton, "quick.thumbRemove")[0]
            self.assertEqual(remove.accessibleName(), "캡처 1 빼기")

    # 17 --------------------------------------------------------------------------------------------------
    def test_17_document_fields_are_folded_and_prefilled_from_the_header(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_input import QuickInput

        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "inspect.sqlite3") as store:
            source = store.create_source("공문번호: 교무-9\n발신: 교육청\n시행일: 2026-12-01\n본문")
            dialog = QuickInput(store, source_id=source)
            self.addCleanup(dialog.close)
            seen = {}

            def modal(widget):
                widget.show()
                toggle = widget.findChild(QToolButton, "inspect.documentToggle")
                info = widget.findChild(QWidget, "inspect.documentInfo")
                seen["folded"] = not info.isVisible()
                seen["toggle"] = toggle.text()
                toggle.setChecked(True)
                seen["values"] = [e.text() for e in info.findChildren(QLineEdit)]
                return 0

            with mock.patch.object(QDialog, "exec", modal):
                dialog.inspect()
            self.assertTrue(seen["folded"])
            self.assertIn("공문 정보 (선택)", seen["toggle"])
            self.assertEqual(seen["values"], ["교무-9", "교육청", "2026-12-01"])
            self.assertIsNone(store._connection.execute("SELECT 1 FROM source_document_keys").fetchone())  # nothing saved by itself

    # 52 --------------------------------------------------------------------------------------------------
    def test_52_the_quoted_text_is_exactly_what_is_copied(self):
        from schedule_helper import qt_agent_connection as m

        buttons = []
        block = m.example_block(buttons)
        self.assertEqual(block.accessibleName(), "예시 문장 3개")
        quotes = [label.text() for label in block.findChildren(QLabel) if label.objectName() == "exQuote"]
        self.assertEqual(quotes, ["“" + copied + "”" for _, copied in m.EXAMPLES])
        self.assertFalse(any("(공문 붙여넣기)" in label.text() for label in block.findChildren(QLabel)))
        self.assertTrue(any("공문 글이나 캡처" in label.text() for label in block.findChildren(QLabel) if label.objectName() == "acMuted"))
        self.assertEqual([b.accessibleName() for b in buttons], ["복사: " + copied for _, copied in m.EXAMPLES])


if __name__ == "__main__":
    unittest.main()
