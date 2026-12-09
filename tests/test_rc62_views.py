"""RC62: defects found by exploratory testing of the viewing screens (docs/qa/EXPLORE-VIEWS-2026-12-09.md, EV-01..EV-11)."""
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QMessageBox, QPushButton

from schedule_helper import planning_ui, qt_details
from schedule_helper.command_store import CommandService
from schedule_helper.desktop import Workspace, apply_theme
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import ReminderRuntime, _stamp
from schedule_helper.overlay_placement import ScreenInfo
from schedule_helper.planning import PlanningStore
from schedule_helper.qt_overlay import OverlayController

S1 = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 1920, 1040), (0, 0, 1920, 1040), 1.0, True)
TODAY = date.today()


class ViewsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["rc62", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "views.sqlite3")
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.addCleanup(self.window.close)
        self.overlay = OverlayController(self.window.open_dashboard, self.window.open_input, self.window.complete,
                                         settings=self.store, screens=lambda: [S1], open_task=self.window.detail,
                                         wait_task=self.window.wait_task, undo_task=self.window.undo_task_change)
        self.addCleanup(self.overlay.close)
        self.window.attach_overlay(self.overlay)
        self.overlay.show()
        self.window.show()
        self.flush()

    def flush(self):
        for _ in range(3):
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            self.app.processEvents()

    def add(self, title, days=5, **kw):
        return self.store.add_manual(title, (TODAY + timedelta(days=days)).isoformat(), **kw)

    def state(self, ident):
        task = next((t for t in self.store.tasks() if t["id"] == ident), None)
        return None if task is None else "끝남" if task["completed_utc"] else task["status"]

    @staticmethod
    def buttons(widget, text=None, role=None):
        return [b for b in widget.findChildren(QPushButton)
                if (text is None or b.text() == text) and (role is None or b.property("role") == role)]

    # EV-01 / EV-03 ---------------------------------------------------------------------------------------------
    def test_reminder_card_keeps_its_undo_through_the_refresh_with_the_runtime(self):
        now = [datetime.now(timezone.utc).replace(microsecond=0)]
        runtime = ReminderRuntime(self.store, self.overlay, clock=lambda: now[0])
        self.window.runtime = runtime
        self.store.set_setting("notification_mode", "3")  # persistent: the card channel
        task = self.add("회신 확인")
        self.store._connection.execute("UPDATE tasks SET reminder_at=? WHERE id=?", (_stamp(now[0] + timedelta(minutes=1)), task))
        self.store._connection.commit()
        self.window.refresh()
        now[0] += timedelta(minutes=2)
        self.window.refresh()
        self.flush()
        card = self.overlay._alert
        self.assertIsNotNone(card)
        self.assertTrue(card.isVisible())
        self.buttons(card, "완료")[0].click()
        self.flush()
        self.assertEqual(self.state(task), "끝남")
        self.window.refresh()  # the next tick must not close the done/undo card
        self.flush()
        self.assertTrue(card.isVisible())
        undo = self.buttons(card, role="undo")
        self.assertEqual(len(undo), 1)
        self.assertIsNotNone(self.window.task_undo_button)  # the main window offers 변경 취소 as well
        undo[0].click()
        self.flush()
        self.assertNotEqual(self.state(task), "끝남")

    def test_main_window_undo_after_a_panel_completion_and_after_leaving_the_operating_mode(self):
        task = self.add("보고서 제출")
        self.window.refresh()
        self.overlay._toggle_edit()
        self.flush()
        box = next(b for b in self.overlay.body.findChildren(QCheckBox) if b.accessibleName() == "보고서 제출 완료")
        box.click()
        self.flush()
        self.assertEqual(self.state(task), "끝남")
        self.assertIsNotNone(self.window.task_undo_button)
        self.overlay._toggle_edit()  # Esc / panel hide
        self.flush()
        self.assertEqual(len(self.overlay._done_rows), 1)  # the row stays for its full time
        QTest.keyClick(self.window, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)  # Ctrl+Z
        self.flush()
        self.assertNotEqual(self.state(task), "끝남")

    # EV-02 -----------------------------------------------------------------------------------------------------
    def _detail(self, ident):
        task = next(t for t in self.store.tasks() if t["id"] == ident)
        dialog = qt_details.build_task_dialog(self.window, self.store, task)
        self.addCleanup(dialog.close)
        dialog.show()
        return dialog

    def test_cancel_from_the_detail_offers_undo(self):
        task = self.add("취소할 업무")
        dialog = self._detail(task)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            dialog.findChild(QPushButton, "task.detail.cancelTask").click()
        self.assertIsNone(self.state(task))
        self.assertIsNotNone(self.window.task_undo_button)
        self.window.task_undo_button.click()
        self.assertEqual(self.state(task), "할 일")

    def test_cancel_of_an_already_archived_task_says_so_and_closes(self):
        task = self.add("이미 보관")
        dialog = self._detail(task)
        PlanningStore(self.store).archive_task(task)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                mock.patch.object(QMessageBox, "information") as info:
            dialog.findChild(QPushButton, "task.detail.cancelTask").click()
        info.assert_called_once()
        self.assertFalse(dialog.isVisible())

    # EV-09 -----------------------------------------------------------------------------------------------------
    def test_stale_detail_save_says_changed_elsewhere_and_offers_reload(self):
        task = self.add("두 창 업무")
        dialog = self._detail(task)
        self.store.set_status(task, "하는 중")  # another window / screen changed it
        shown = []

        def fake_exec(box):
            shown.append((box.windowTitle(), box.text()))
            return 0

        with mock.patch.object(QMessageBox, "exec", fake_exec):
            dialog.findChild(QPushButton, "task.detail.save").click()
            dialog.findChild(QPushButton, "task.detail.save")  # still open: nothing was lost silently
        # nothing changes unless the title field differs: edit the title so that a save is attempted
        dialog2 = self._detail(task)
        self.store.set_status(task, "할 일")
        title = next(e for e in dialog2.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLineEdit"]).QLineEdit)
                     if e.text() == "두 창 업무")
        title.setText("바뀐 제목")
        with mock.patch.object(QMessageBox, "exec", fake_exec):
            dialog2.findChild(QPushButton, "task.detail.save").click()
        self.assertTrue(any(t == "다른 곳에서 바뀌었습니다" for t, _ in shown), shown)
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == task)["title"], "두 창 업무")

    # EV-04 -----------------------------------------------------------------------------------------------------
    def test_closing_the_main_window_takes_the_day_popup_with_it(self):
        self.add("날짜 업무", 3)
        self.window.refresh()
        day = TODAY + timedelta(days=3)
        self.window.show_day_tasks(day)
        self.flush()
        self.assertTrue(self.window.day_popup.isVisible())
        self.window.close()
        self.flush()
        self.assertFalse(self.window.isVisible())
        self.assertFalse(self.window.day_popup.isVisible())
        self.window.show()
        self.flush()
        self.assertTrue(self.window.day_popup.isVisible())

    # EV-05 -----------------------------------------------------------------------------------------------------
    def test_board_lanes_keep_a_readable_width_in_a_narrow_window(self):
        from schedule_helper.qt_board import LANE_MIN_WIDTH
        self.add("카드")
        self.window.navigate("업무 진행판")
        self.window.resize(520, 360)
        self.flush()
        for rows in self.window._dashboard_board_rows.values():
            self.assertGreaterEqual(rows.parentWidget().minimumWidth(), LANE_MIN_WIDTH)
        self.assertGreaterEqual(self.window.width(), self.window.MINIMUM_WIDTH)  # RC63 (SW-10): no narrower than this
        self.window.resize(1240, 820)
        self.flush()
        self.assertTrue(self.window.stamp.isVisibleTo(self.window))

    # EV-06 -----------------------------------------------------------------------------------------------------
    def test_calendar_navigation_stops_at_the_last_year(self):
        self.window.navigate("달력")
        self.window.view_month = date(9999, 11, 1)
        self.window.navigate_period(1)  # must not raise
        self.assertEqual(self.window.view_month, date(9999, 11, 1))
        self.window.view_month = date(1, 2, 1)
        self.window.navigate_period(-1)
        self.assertEqual(self.window.view_month, date(1, 2, 1))
        self.window.calendar_request("month", date(9999, 11, 15), 1)
        self.assertEqual(self.window.view_month, date(1, 2, 1))
        self.window.view_month = date(2026, 12, 1)
        self.window.refresh()
        self.window.navigate_period(1)
        self.assertEqual(self.window.view_month, date(2027, 1, 1))

    # EV-07 -----------------------------------------------------------------------------------------------------
    def test_history_skips_unchanged_category(self):
        task = self.add("이력 업무")
        commands = CommandService(self.store)
        before = commands.recent_task_change(task)
        self.store.set_status(task, "하는 중")
        change = commands.recent_task_change(task)
        self.assertNotEqual(change["transaction"], before["transaction"] if before else None)
        from schedule_helper.command_store import _describe_task_change
        snap = {"state": {"task_board": {"category": None}, "tasks": {"reminder_at": None}}}
        other = {"state": {"task_board": {"category": ""}, "tasks": {"reminder_at": ""}}}
        with mock.patch("schedule_helper.command_store._status", return_value="할 일"), \
                mock.patch("schedule_helper.command_store._deadline", return_value=(None, None)), \
                mock.patch("schedule_helper.command_store._title", return_value="t"), \
                mock.patch("schedule_helper.command_store._plan_changes", return_value=[]):
            text = _describe_task_change(snap, other)
        self.assertNotIn("없음 → 없음", text)

    # EV-08 -----------------------------------------------------------------------------------------------------
    def test_stale_menu_actions_on_a_finished_or_archived_task_do_not_open_dialogs(self):
        done = self.add("끝난 업무")
        self.store.set_status(done, "끝남")
        archived = self.add("보관 업무")
        PlanningStore(self.store).archive_task(archived)
        with mock.patch.object(QMessageBox, "information") as info, \
                mock.patch.object(QMessageBox, "question", side_effect=AssertionError("no question")), \
                mock.patch("schedule_helper.qt_details.confirm_completion", side_effect=AssertionError("no question")), \
                mock.patch.object(planning_ui, "ask_wait_settings", side_effect=AssertionError("no dialog")):
            self.assertIsNone(self.window.complete(archived))
            self.assertIsNone(self.window.complete(done))
            self.window.wait_task(done)
            self.window.wait_task(archived)
        self.assertEqual(info.call_count, 4)

    # EV-10 -----------------------------------------------------------------------------------------------------
    def test_day_popup_says_when_the_filter_hides_entries_and_shows_all_on_request(self):
        for number in range(3):
            self.add(f"업무 {number:02d}", 4)
        day = TODAY + timedelta(days=4)
        self.window.refresh()
        self.window.show_day_tasks(day)
        popup = self.window.day_popup
        self.assertEqual(popup.rows.count(), 3)
        self.assertFalse(popup.filter_row.isVisibleTo(popup))
        self.window.search.setText("업무 01")
        self.flush()
        self.assertEqual(popup.rows.count(), 1)
        self.assertTrue(popup.filter_row.isVisibleTo(popup))
        self.assertIn("2건 숨김", popup.filter_note.text())
        popup.filter_toggle.click()
        self.assertEqual(popup.rows.count(), 3)
        popup.filter_toggle.click()
        self.assertEqual(popup.rows.count(), 1)

    # EV-11 -----------------------------------------------------------------------------------------------------
    def test_category_box_is_shown_and_applied_on_the_briefing(self):
        self.store.save_category("연구")
        self.add("연구 업무", 0, category="연구")
        self.add("그냥 업무", 0)
        self.window.navigate("브리핑")
        self.flush()
        self.assertTrue(self.window.category.isVisibleTo(self.window))
        before = self.window.entries.count()
        self.window.category.setCurrentIndex(self.window.category.findData("연구"))
        self.flush()
        self.assertLess(self.window.entries.count(), before)
