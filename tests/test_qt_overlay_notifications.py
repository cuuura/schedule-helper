import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton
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

    def test_editing_keeps_actions_at_natural_height_inside_scrollable_card_list(self):
        with patch("schedule_helper.qt_overlay._WindowsInput", return_value=None):
            overlay = OverlayController(lambda: None, lambda: None, lambda _: None,
                                        open_task=lambda _: None, wait_task=lambda _: None)
        self.addCleanup(overlay.close)
        overlay.update([{"id": index, "title": f"확인서 제출 {index}", "due": "2026-12-09T18:00", "status": "24시간 이내"}
                        for index in range(5)])
        overlay.show()
        overlay._toggle_edit()
        self.app.processEvents()
        self.assertEqual(overlay.header.width(), 352)
        self.assertEqual(overlay.body.width(), 352)
        self.assertTrue(overlay.header.property("editing"))
        self.assertGreater(overlay._cards.height(), overlay.body.height() - 80)
        for card in overlay._cards.findChildren(QFrame, "taskCard"):
            if card.isVisible():
                self.assertGreaterEqual(card.height(), card.minimumSizeHint().height())
                self.assertEqual(len(card.findChildren(QPushButton)), 3)

    def test_persistent_card_exposes_deadline_and_detail_at_fixed_width(self):
        opened = []
        with patch("schedule_helper.qt_overlay._WindowsInput", return_value=None):
            overlay = OverlayController(lambda: None, lambda: None, lambda _: None, open_task=opened.append)
        self.addCleanup(overlay.close)
        self.assertTrue(overlay.show_reminder("확인서 제출", "마감 10분 전\n기한 2026-12-09 18:00\n제출 서류를 확인해 주세요.",
                                              mode="persistent", task_id=7, snooze=lambda: None))
        alert = overlay._alert
        self.assertEqual(alert.width(), 352)
        self.assertEqual(alert.findChild(QLabel, "alertBand").text(), "마감 10분 전")
        self.assertEqual(alert.findChild(QLabel, "alertDeadline").text(), "기한 2026-12-09 18:00")
        next(button for button in alert.findChildren(QPushButton) if button.text() == "상세").click()
        self.assertEqual(opened, [7])
