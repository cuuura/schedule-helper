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


