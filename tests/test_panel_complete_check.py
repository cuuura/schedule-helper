"""Panel task card: a completion box at the right, 대기/상세 below, 되돌리기 shown on the panel (docs/qa/PANEL-COMPLETE-CHECK.md)."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QPushButton

from schedule_helper.desktop import Workspace, apply_theme
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.overlay_placement import ScreenInfo
from schedule_helper.qt_overlay import OverlayController

S1 = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0, True)


class PanelCompleteCheckTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["complete-check", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "check.sqlite3")
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.addCleanup(self.window.close)
        self.opened, self.waited = [], []
        self.overlay = OverlayController(self.window.open_dashboard, self.window.open_input, self.window.complete,
                                         settings=self.store, screens=lambda: [S1], open_task=self.opened.append,
                                         wait_task=self.waited.append, undo_task=self.window.undo_task_change)
        self.addCleanup(self.overlay.close)
        self.window.attach_overlay(self.overlay)
        self.overlay.show()

    def flush(self):
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()

    def add(self, title, check=None):
        task = self.store.add_manual(title, "2026-12-30")
        if check:
            self.store._connection.execute("UPDATE task_plan SET completion_check=? WHERE task_id=?", (check, task))
        return task

    def edit(self):
        self.window.refresh()
        self.overlay._toggle_edit()
        self.flush()

    def box(self, title):
        return next(box for box in self.overlay.body.findChildren(QCheckBox) if box.accessibleName() == f"{title} 완료")

    def status(self, task):
        return next(item["status"] for item in self.store.tasks() if item["id"] == task) if any(
            item["id"] == task for item in self.store.tasks()) else "끝남"

    @staticmethod
    def undo_button(parent):
        return next(b for b in parent.findChildren(QPushButton) if b.property("role") == "undo")

    def buttons(self):
        return [button.text() for button in self.overlay.body.findChildren(QPushButton) if button.isVisibleTo(self.overlay.body)]

    def test_card_has_a_right_hand_box_and_only_wait_and_detail_buttons(self):
        task = self.add("보고서 제출")
        self.edit()
        box = self.box("보고서 제출")
        self.assertEqual(box.toolTip(), "완료로 표시")
        self.assertGreaterEqual(min(box.width(), box.height()), 20)
        self.assertTrue(box.isVisibleTo(self.overlay.body) and not box.isChecked())
        card = box.parent()
        while card.objectName() != "taskCard":
            card = card.parent()
        self.assertGreater(box.mapTo(card, box.rect().center()).x(), card.width() * 0.8)  # right side of the card
        self.assertEqual(sorted(text for text in self.buttons() if text in ("완료", "완료…", "대기", "대기…", "상세")), ["대기", "상세"])
        self.assertFalse([text for text in self.buttons() if text.endswith("…") and text != "빠른 입력…"])
        names = {button.accessibleName() for button in self.overlay.body.findChildren(QPushButton)}
        self.assertIn("보고서 제출 대기", names)
        self.assertIn("보고서 제출 상세", names)
        next(b for b in self.overlay.body.findChildren(QPushButton) if b.text() == "대기").click()
        next(b for b in self.overlay.body.findChildren(QPushButton) if b.text() == "상세").click()
        self.assertEqual((self.waited, self.opened), ([task], [task]))

    def test_checking_completes_without_a_dialog_and_the_panel_offers_to_undo(self):
        task = self.add("보고서 제출")
        self.edit()
        with mock.patch("schedule_helper.qt_details.confirm_completion", side_effect=AssertionError("no dialog")), \
                mock.patch("PySide6.QtWidgets.QMessageBox.exec", side_effect=AssertionError("no dialog")):
            self.box("보고서 제출").click()
        self.flush()
        self.assertEqual(self.status(task), "끝남")
        self.assertFalse([box for box in self.overlay.body.findChildren(QCheckBox) if box.accessibleName() == "보고서 제출 완료"])
        self.assertTrue(self.overlay.body.findChild(QFrame, "doneRow").isVisibleTo(self.overlay.body))
        undo = self.undo_button(self.overlay.body)
        self.assertEqual(undo.accessibleName(), "보고서 제출 완료 되돌리기")
        undo.click()
        self.flush()
        self.assertNotEqual(self.status(task), "끝남")
        self.assertIsNone(self.overlay.body.findChild(QFrame, "doneRow"))
        self.assertTrue(self.box("보고서 제출").isVisibleTo(self.overlay.body))

    def test_done_row_goes_away_by_itself(self):
        self.add("보고서 제출")
        self.edit()
        self.box("보고서 제출").click()
        self.flush()
        self.assertEqual(len(self.overlay._done_rows), 1)
        self.overlay._expire_done(self.overlay._done_rows[0])
        self.flush()
        self.assertIsNone(self.overlay.body.findChild(QFrame, "doneRow"))

    def test_space_toggles_the_focused_box(self):
        task = self.add("보고서 제출")
        self.edit()
        box = self.box("보고서 제출")
        box.setFocus()
        QTest.keyClick(box, Qt.Key.Key_Space)
        self.flush()
        self.assertEqual(self.status(task), "끝남")

    def test_a_configured_question_is_still_asked_and_no_unchecks(self):
        task = self.add("공문 발송", "공문을 실제로 발송했나요?")
        self.edit()
        box = self.box("공문 발송")
        with mock.patch("schedule_helper.qt_details.confirm_completion", return_value=False) as ask:
            box.click()
        ask.assert_called_once()
        self.assertEqual(ask.call_args.args[1], "공문을 실제로 발송했나요?")
        self.assertFalse(box.isChecked())
        self.assertNotEqual(self.status(task), "끝남")
        self.assertIsNone(self.overlay.body.findChild(QFrame, "doneRow"))
        with mock.patch("schedule_helper.qt_details.confirm_completion", return_value=True) as ask:
            box.click()
        ask.assert_called_once()
        self.flush()
        self.assertEqual(self.status(task), "끝남")

    def test_reminder_card_completes_at_once_and_can_undo(self):
        task = self.add("회신 확인")
        self.window.refresh()
        self.overlay.show_reminder("회신 확인", "마감 오늘", mode="normal", task_id=task)
        alert = self.overlay._alert
        complete = next(b for b in alert.findChildren(QPushButton) if b.text() == "완료")
        self.assertEqual(complete.accessibleName(), "회신 확인 완료")
        complete.click()
        self.flush()
        self.assertEqual(self.status(task), "끝남")
        self.assertTrue(alert.isVisible())
        self.undo_button(alert).click()
        self.flush()
        self.assertNotEqual(self.status(task), "끝남")
        self.assertFalse(alert.isVisible())

    def test_leaving_the_operating_mode_keeps_the_row_as_text_for_its_time(self):
        self.add("보고서 제출")
        self.edit()
        self.box("보고서 제출").click()
        self.overlay._toggle_edit()
        self.flush()
        self.assertEqual(len(self.overlay._done_rows), 1)  # EV-03: Esc must not take the row away
        row = self.overlay.body.findChild(QFrame, "doneRow")
        self.assertIsNotNone(row)
        self.assertFalse(self.undo_button(self.overlay.body).isVisibleTo(row))  # the panel ignores the mouse here
        self.assertIsNotNone(self.window.task_undo_button)  # 변경 취소 in the main window stays
        self.overlay._expire_done(self.overlay._done_rows[0])
        self.flush()
        self.assertEqual(self.overlay._done_rows, [])
