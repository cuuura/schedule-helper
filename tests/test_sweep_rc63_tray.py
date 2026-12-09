"""RC63 SW-02 / SW-05: tray balloons and undo offers while the main window is hidden (split from test_sweep_rc63)."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))

from test_sweep_rc63 import Rc63Base  # noqa: E402


class TrayMessages(Rc63Base):
    def hidden_registration(self, title="트레이 알림"):
        self.window.tray = MagicMock()
        self.addCleanup(setattr, self.window, "tray", None)
        self.window.hide()
        self.register(title, "2026-12-20")

    def test_sw02_a_click_on_another_message_never_undoes(self):
        self.hidden_registration()
        self.window._toast("업무 비서", "마감 알림")  # another balloon takes the slot
        self.window.tray_message_clicked()
        self.assertIsNotNone(self.task("트레이 알림"))
        self.assertFalse(self.window.isVisible())

    def test_sw02_a_newer_reminder_balloon_wins_the_click(self):
        self.hidden_registration()
        overlay = MagicMock()
        overlay.tray_message_at = 1e12
        overlay.handle_tray_click.return_value = True
        self.window.overlay = overlay
        self.addCleanup(setattr, self.window, "overlay", None)
        self.window.tray_message_clicked()
        overlay.handle_tray_click.assert_called_once()
        self.assertIsNotNone(self.task("트레이 알림"))
        self.assertFalse(self.window.isVisible())

    def test_sw02_a_late_click_does_nothing_to_the_task(self):
        self.hidden_registration()
        with patch("schedule_helper.desktop.time.monotonic", return_value=self.window._tray_undo[2] + 60):
            self.window.tray_message_clicked()
        self.assertIsNotNone(self.task("트레이 알림"))

    def test_sw02_clicking_the_registration_balloon_opens_the_undo_bar(self):
        self.hidden_registration()
        self.window.tray_message_clicked()
        self.assertTrue(self.window.isVisible())
        self.assertIsNotNone(self.task("트레이 알림"))
        self.assertIsNotNone(self.window.task_undo_button)
        self.window.tray_message_clicked()  # a second click is not a second chance: nothing changes
        self.assertIsNotNone(self.task("트레이 알림"))
        self.window.task_undo_button.click()
        self.assertIsNone(self.task("트레이 알림"))

    def test_sw05_a_change_made_while_hidden_is_announced_with_its_undo(self):
        task_id = self.store.add_manual("숨은 변경", "2026-12-20")
        self.window.tray = MagicMock()
        self.addCleanup(setattr, self.window, "tray", None)
        self.window.hide()
        from schedule_helper.command_store import CommandService

        self.store.set_status(task_id, "끝남")
        change = CommandService(self.store).recent_task_change(task_id)
        self.window.offer_task_undo(change["transaction"])
        self.window.tray.showMessage.assert_called_once()
        self.assertIn("완료함", self.window.tray.showMessage.call_args[0][0])
        self.window.tray_message_clicked()
        self.assertTrue(self.window.isVisible())
        self.window.task_undo_button.click()
        self.assertNotIn(self.task("숨은 변경")["status"], ("끝남", "완료"))

    def test_sw05_a_hidden_window_puts_the_undo_row_in_the_panel(self):
        task_id = self.store.add_manual("패널 행", "2026-12-20")
        from schedule_helper.command_store import CommandService

        overlay = MagicMock()
        self.window.overlay = overlay
        self.addCleanup(setattr, self.window, "overlay", None)
        self.window.hide()
        self.store.set_status(task_id, "끝남")
        change = CommandService(self.store).recent_task_change(task_id)
        self.window.offer_task_undo(change["transaction"])
        overlay.offer_registration_undo.assert_called_once()
        self.assertEqual(overlay.offer_registration_undo.call_args.kwargs["label"], "완료함")


if __name__ == "__main__":
    unittest.main()
