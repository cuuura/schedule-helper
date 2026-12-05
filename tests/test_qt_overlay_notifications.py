import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication, QLabel
except ModuleNotFoundError:
    QApplication = None
else:
    from schedule_helper.qt_overlay import OverlayController


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class OverlayNotificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_urgent_outline_clears_without_replacing_actual_due_and_preparation_labels(self):
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
        self.addCleanup(overlay.close)
        task = {"id": 1, "title": "확인서 제출", "due": "2026-12-09T18:00", "status": "1시간 이내",
                "recommended_start": "2026-12-07", "urgent_alert": True}

        overlay.update([task])
        self.assertTrue(overlay.header.property("urgent"))
        self.assertTrue(overlay.body.property("urgent"))
        self.assertEqual(overlay._count.text(), "미완료 1 · 임박 1")
        meta = overlay.body.findChild(QLabel, "taskMeta")
        prep = overlay.body.findChild(QLabel, "recommendedStart")
        self.assertIn("2026-12-09 18:00", meta.text())
        self.assertEqual(prep.text(), "권장 착수 · 2026-12-07")

        task["urgent_alert"] = False
        overlay.update([task])
        self.assertFalse(overlay.header.property("urgent"))
        self.assertFalse(overlay.body.property("urgent"))
        self.assertEqual(overlay._count.text(), "미완료 1")
