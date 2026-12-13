"""알림함 UI: the bell and its badge, the panel's chip and the tray item, the list and its row actions."""
import os
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QFrame, QLabel, QMenu, QPushButton, QToolButton
except ImportError:
    QApplication = None
else:
    from schedule_helper.desktop import Workspace
    from schedule_helper.qt_overlay import OverlayController

from schedule_helper import alert_inbox
from schedule_helper.alert_inbox import stamp
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, ReminderRuntime


@unittest.skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class AlertInboxUiTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "workspace.sqlite3")
        self.addCleanup(self.store.close)
        self.now = datetime(2026, 12, 7, 10, 0, tzinfo=KST)
        patcher = mock.patch("schedule_helper.desktop.today", side_effect=lambda: self.now.date())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.addCleanup(self.window.close)
        self.completed, self.snoozed, self.opened = [], [], []
        with mock.patch("schedule_helper.qt_overlay._WindowsInput", return_value=None):
            self.overlay = OverlayController(
                self.window.open_dashboard, self.window.open_input, self.complete, settings=self.store,
                open_task=self.opened.append, undo_task=lambda transaction: self.completed.append(("undo", transaction)),
                snooze_task=lambda task, when: (self.snoozed.append((task, when)), True)[1])
        self.addCleanup(self.overlay.close)
        self.window.attach_overlay(self.overlay)
        self.addCleanup(self.window.finish_background_jobs)
        self.window.show()
        self.app.processEvents()

    def complete(self, task):
        self.completed.append(task)
        self.store._connection.execute("UPDATE tasks SET completed_at=? WHERE id=?", (stamp(self.now), task))
        return 77

    def alert(self, title, source="delivered", kind="마감 시각 도달", hours_ago=1, detail=""):
        task = self.store.add_manual(title)
        with self.store._write() as db:
            alert_inbox.add(db, task, kind, title, detail, stamp(self.now - timedelta(hours=hours_ago)), source, now=self.now)
        return task

    def flush(self):
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()

    def rows(self):
        self.flush()
        panel = self.overlay._inbox_panel
        return {row.property("taskId"): row for row in panel.findChildren(QFrame, "inboxRow")}

    def test_badge_counts_new_lines_on_the_bell_the_panel_chip_and_the_tray(self):
        self.assertEqual(self.window.inbox_button.text(), "알림")
        self.assertEqual(self.overlay._inbox_button.text(), "알림")
        self.alert("보고서")
        self.alert("공문", source="missed", hours_ago=30)
        self.overlay.refresh_inbox()
        self.assertEqual(self.window.inbox_button.text(), "알림 2")
        self.assertEqual(self.overlay._inbox_button.text(), "알림 2")
        self.assertIn("2건", self.window.inbox_button.accessibleName())
        self.assertTrue(self.window.inbox_button.property("unread"))
        self.assertIn("알림 2", self.window.tray_tooltip())
        self.overlay.inbox_changed.emit(0, False)
        self.assertEqual(self.window.inbox_button.text(), "알림")
        self.assertFalse(self.window.inbox_button.property("unread"))

    def test_the_old_recovery_buttons_are_gone(self):
        self.assertFalse(hasattr(self.window, "recovery_button"))
        self.assertFalse(hasattr(self.overlay, "_recovery_button"))
        texts = [button.text() for button in self.window.findChildren(QPushButton)]
        texts += [button.text() for button in self.overlay.body.findChildren(QPushButton)]
        self.assertFalse([text for text in texts if "복구 요약" in text])

    def test_the_panel_chip_opens_the_same_list_in_edit_mode(self):
        task = self.alert("보고서")
        self.overlay.refresh_inbox()
        self.overlay._toggle_edit()
        self.assertTrue(self.overlay._inbox_button.isEnabled())
        self.overlay._inbox_button.click()
        self.assertIn(task, self.rows())
        self.overlay._leave_edit(False)
        self.overlay._inbox_panel.hide()

    def test_the_list_has_sections_states_and_a_folded_count(self):
        now = self.alert("보고서")
        self.alert("공문", source="missed", hours_ago=30, detail="앱이 꺼져 있는 동안 놓침")
        repeated = self.alert("회신", kind="마감 3시간 전", hours_ago=3)
        with self.store._write() as db:
            alert_inbox.add(db, repeated, "마감 1시간 전", "회신", "", stamp(self.now - timedelta(hours=1)), "delivered", now=self.now)
        self.overlay.refresh_inbox()
        self.window.inbox_button.click()
        panel = self.overlay._inbox_panel
        headings = [label.text() for label in (self.flush(), panel.findChildren(QLabel, "inboxSection"))[1]]
        self.assertEqual(headings, ["지금 알림 2", "놓친 알림 1"])
        folded = " ".join(label.text() for label in self.rows()[repeated].findChildren(QLabel))
        self.assertIn("2회", folded)
        self.assertIn("12/6 04:00", " ".join(label.text() for label in panel.findChildren(QLabel, "inboxMeta")))
        self.assertEqual(self.rows()[now].property("state"), "new")
        self.assertEqual(self.overlay.inbox_unread, 3)
        panel.hide()  # closing the list is "seen it"
        self.assertEqual(self.overlay.inbox_unread, 0)
        self.assertEqual(self.window.inbox_button.text(), "알림")
        self.window.inbox_button.click()
        self.assertEqual(self.rows()[now].property("state"), "seen")
        self.overlay._inbox_panel.hide()

    def test_an_empty_list_says_so(self):
        self.window.inbox_button.click()
        texts = [label.text() for label in (self.flush(), self.overlay._inbox_panel.findChildren(QLabel, "inboxEmpty"))[1]]
        self.assertEqual(len(texts), 1)
        self.assertFalse(self.overlay._inbox_panel.acknowledge_button.isEnabled())
        self.overlay._inbox_panel.hide()

    def test_complete_moves_the_line_to_history_and_undo_restores_it(self):
        task = self.alert("보고서")
        self.window.inbox_button.click()
        panel = self.overlay._inbox_panel
        self.rows()[task].findChild(QPushButton, "inbox.complete").click()
        self.assertEqual(self.completed, [task])
        self.assertNotIn(task, self.rows())
        self.assertEqual((self.flush(), panel.findChild(QPushButton, "inbox.history"))[1].text(), "이전 기록 1건 보기")
        self.assertFalse(panel.notice.isHidden())
        self.assertIn("완료했습니다", panel.notice_text.text())
        self.store._connection.execute("UPDATE tasks SET completed_at=NULL WHERE id=?", (task,))
        panel.undo_button.click()
        self.assertEqual(self.completed[-1], ("undo", 77))
        self.assertEqual(self.rows()[task].property("state"), "new")
        panel.hide()

    def test_a_cancelled_completion_changes_nothing(self):
        task = self.alert("보고서")
        self.overlay.inbox_complete = lambda ident: None
        self.window.inbox_button.click()
        self.rows()[task].findChild(QPushButton, "inbox.complete").click()
        self.assertEqual(self.rows()[task].property("state"), "new")
        self.overlay._inbox_panel.hide()

    def test_snooze_menu_offers_three_choices_and_uses_the_engine_snooze(self):
        task = self.alert("보고서")
        self.window.inbox_button.click()
        more = self.rows()[task].findChild(QToolButton, "inbox.snooze")
        self.assertEqual([action.text() for action in more.menu().actions()], ["10분 뒤", "1시간 뒤", "내일 아침"])
        more.menu().actions()[2].trigger()
        self.assertEqual(self.snoozed, [(task, "morning")])
        self.overlay._inbox_panel.hide()

    def test_snooze_without_the_engine_hook_still_postpones_the_row(self):
        task = self.alert("보고서")
        self.overlay._snooze_task = None
        self.window.inbox_button.click()
        self.rows()[task].findChild(QToolButton, "inbox.snooze").menu().actions()[0].trigger()
        row = self.rows()[task]
        self.assertEqual(row.property("state"), "snoozed")
        self.assertIn("미룸", " ".join(label.text() for label in row.findChildren(QLabel, "inboxMeta")))
        self.assertEqual(self.overlay.inbox_unread, 0)
        self.overlay._inbox_panel.hide()

    def test_mute_marks_done_and_undo_restores_the_setting_and_the_row(self):
        task = self.alert("보고서")
        self.window.inbox_button.click()
        self.rows()[task].findChild(QPushButton, "inbox.mute").click()
        self.assertEqual(self.store.get_setting(f"notification_task:{task}"), "0")
        self.assertNotIn(task, self.rows())
        panel = self.overlay._inbox_panel
        self.assertIn("껐습니다", panel.notice_text.text())
        panel.undo_button.click()
        self.assertNotEqual(self.store.get_setting(f"notification_task:{task}"), "0")
        self.assertEqual(self.rows()[task].property("state"), "new")
        panel.hide()

    def test_open_goes_to_the_task_and_closes_the_list(self):
        task = self.alert("보고서")
        self.window.inbox_button.click()
        self.rows()[task].findChild(QPushButton, "inbox.open").click()
        self.assertEqual(self.opened, [task])
        self.assertFalse(self.overlay._inbox_panel.isVisible())

    def test_acknowledge_all_clears_the_summary_and_the_new_marks(self):
        self.alert("보고서")
        acknowledged = []
        self.overlay.show_recovery(1, 0, 2, 3, acknowledge=lambda: acknowledged.append(1),
                                   inactive_interval=(self.now - timedelta(hours=26), self.now), newly_overdue=4)
        self.assertTrue(self.window.inbox_button.property("pending"))
        self.window.inbox_button.click()
        panel = self.overlay._inbox_panel
        text = panel.summary.text()
        for expected in ("앱이 1일 2시간", "새로 마감 초과 4건", "대기 재확인 2건", "새 반복 회차 3건"):
            self.assertIn(expected, text)
        panel.acknowledge_button.click()
        self.assertEqual(acknowledged, [1])
        self.assertEqual(self.overlay.inbox_unread, 0)
        panel.hide()

    def test_closing_the_reminder_card_keeps_the_alert_as_seen(self):
        task = self.alert("보고서")
        self.overlay.refresh_inbox()
        self.overlay.show_reminder("보고서", "마감 시각 도달", mode="persistent", task_id=task, snooze=lambda: None)
        self.assertEqual(self.overlay.inbox_unread, 1)
        close = next(b for b in self.overlay._alert.findChildren(QPushButton) if b.text() == "알림 닫기")
        self.assertIn("알림함", close.toolTip())
        close.click()
        self.assertEqual(self.overlay.inbox_unread, 0)
        self.window.inbox_button.click()
        self.assertEqual(self.rows()[task].property("state"), "seen")
        self.overlay._inbox_panel.hide()

    def test_the_tray_has_the_inbox_item_with_the_count(self):
        from schedule_helper.desktop import install_tray

        with mock.patch("schedule_helper.desktop.QSystemTrayIcon") as tray_class:
            tray_class.return_value = mock.MagicMock()
            self.alert("보고서")
            self.overlay.refresh_inbox()
            install_tray(self.window, self.app)
        action = self.window.tray_inbox_view_action
        self.assertEqual(action.text(), "알림함 (1)")
        self.overlay.inbox_changed.emit(0, False)
        self.assertEqual(action.text(), "알림함")

    def test_the_engine_feeds_the_badge_after_a_refresh(self):
        task = self.store.add_manual("회신")
        self.store._connection.execute("UPDATE tasks SET reminder_at=?,created_at=? WHERE id=?",
                                       (stamp(self.now + timedelta(minutes=3)), stamp(self.now - timedelta(days=2)), task))
        runtime = self.window.runtime = ReminderRuntime(self.store, self.overlay, clock=lambda: self.now)
        for _ in range(6):
            self.now += timedelta(minutes=1)
            runtime.refresh(self.store.tasks())
        self.assertGreaterEqual(self.overlay.inbox_unread, 1)
        self.assertTrue(self.window.inbox_button.text().startswith("알림 "))


if __name__ == "__main__":
    unittest.main()
