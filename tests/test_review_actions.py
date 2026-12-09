"""SN-22/SN-23/SN-24: waiting rechecks and preparation-reminder proposals are handled in the 확인함 list itself."""
import os
import unittest
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QDateEdit, QLabel, QLineEdit, QMessageBox, QPushButton, QWidget
from PySide6.QtCore import QDate
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import KST, PlanningStore, today

from ui_ids import PLAN_TABS, button, nav_action, plan_tab

STALE = "이미 처리되었거나 바뀐 항목입니다."


def asked(answer):
    return mock.patch.object(QMessageBox, "question", return_value=answer)


class ReviewActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "review.db"
        self.store = DesktopStore(self.path)
        self.planner = PlanningStore(self.store)
        self.store.set_setting("completion_learning", "1")  # PL-10: the suggestion switch is off by default
        self.window = None

    def tearDown(self):
        if self.window is not None:
            self.window.close()
        self.store.close()

    def open_window(self):
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.window.resize(1400, 820)
        self.window.show()
        nav_action(self.window, "review").trigger()
        self.app.processEvents()
        return self.window

    def waiting_task(self, title="결재 대기", clock="09:00"):
        task = self.store.add_manual(title)
        self.store.set_status(task, "하는 중")
        self.assertTrue(self.planner.set_waiting(task, today() - timedelta(days=1), recheck_time=clock))
        return task

    def habit(self):
        for offset in (3, 10, 17):
            task = self.store.add_manual("주간 점검")
            completed = datetime.combine(today() - timedelta(days=offset), time(12), KST).astimezone(timezone.utc)
            with self.store._write() as db:
                db.execute("UPDATE tasks SET completed_at=? WHERE id=?", (completed.isoformat(), task))
        self.assertEqual(self.planner.refresh_habits(), 1)
        return self.planner.list_habits()[0]

    def select(self, kind, index=0):
        window = self.window
        rows = [i for i, item in enumerate(window.review_items) if item["kind"] == kind]
        window.entries.setCurrentRow(rows[index])
        self.app.processEvents()
        return window.findChild(QWidget, "review.actions")

    def task(self, ident):
        return next(task for task in self.store.tasks() if task["id"] == ident)

    def status_text(self):
        return self.window.findChild(QLabel, "review.actions.status").text()

    # SN-22 -------------------------------------------------------------------------------------------------------
    def test_selecting_a_waiting_row_opens_the_actions_below_the_list_without_leaving_the_page(self):
        self.waiting_task()
        window = self.open_window()
        panel = window.findChild(QWidget, "review.actions")
        self.assertFalse(panel.isVisible())
        panel = self.select("waiting")
        self.assertTrue(panel.isVisible())
        self.assertEqual(window.section, "확인함")
        self.assertGreaterEqual(panel.mapTo(window, panel.rect().topLeft()).y(),
                                window.entries.mapTo(window, window.entries.rect().bottomLeft()).y() - 2)
        text = " ".join(label.text() for label in panel.findChildren(QLabel))
        for expected in ("결재 대기", "하는 중", "09:00"):
            self.assertIn(expected, text)
        for name in ("keep", "restore", "complete"):
            self.assertTrue(button(panel, f"review.waiting.{name}").isVisible(), name)
        self.assertEqual(window.findChildren(QWidget, "review.habit.confirm")[0].isVisible(), False)

    def test_keep_waiting_moves_the_recheck_and_selects_nothing_when_the_list_empties(self):
        task = self.waiting_task()
        window = self.open_window()
        panel = self.select("waiting")
        target = today() + timedelta(days=3)
        panel.findChild(QDateEdit, "review.waiting.nextDate").setDate(QDate(target.year, target.month, target.day))
        panel.findChild(QLineEdit, "review.waiting.nextTime").setText("10:30")
        button(panel, "review.waiting.keep").click()
        self.app.processEvents()
        row = self.task(task)
        self.assertEqual((row["status"], row["recheck_date"], row["recheck_time"]), ("기다리는 중", target.isoformat(), "10:30"))
        self.assertEqual(window.review_items, [])
        self.assertEqual(window.entries.count(), 0)
        self.assertFalse(window.findChild(QWidget, "review.actions.body").isVisible())

    def test_keep_waiting_rejects_a_past_date_and_a_malformed_time_without_changes(self):
        task = self.waiting_task()
        window = self.open_window()
        panel = self.select("waiting")
        before = self.task(task)
        past = today() - timedelta(days=1)
        panel.findChild(QDateEdit, "review.waiting.nextDate").setDate(QDate(past.year, past.month, past.day))
        button(panel, "review.waiting.keep").click()
        self.assertIn("현재보다", self.status_text())
        future = today() + timedelta(days=2)
        panel.findChild(QDateEdit, "review.waiting.nextDate").setDate(QDate(future.year, future.month, future.day))
        panel.findChild(QLineEdit, "review.waiting.nextTime").setText("25:99")
        button(panel, "review.waiting.keep").click()
        self.assertNotEqual(self.status_text(), "")
        self.assertEqual(self.task(task), before)
        self.assertEqual(len(window.review_items), 1)

    def test_restore_returns_to_the_prior_state_and_survives_a_restart(self):
        task = self.waiting_task()
        window = self.open_window()
        panel = self.select("waiting")
        button(panel, "review.waiting.restore").click()
        self.app.processEvents()
        self.assertEqual(self.task(task)["status"], "하는 중")
        self.assertEqual(window.review_items, [])
        self.assertEqual(window.navbar.counts.get("확인함", 0), 0)
        window.close()
        self.store.close()
        self.store = DesktopStore(self.path)
        self.assertEqual(self.task(task)["status"], "하는 중")
        self.assertEqual(PlanningStore(self.store).waiting_reviews(), [])

    def test_complete_needs_an_explicit_yes_and_cancel_changes_nothing(self):
        task = self.waiting_task()
        window = self.open_window()
        panel = self.select("waiting")
        with asked(QMessageBox.StandardButton.No):
            button(panel, "review.waiting.complete").click()
        self.assertEqual(self.task(task)["status"], "기다리는 중")
        self.assertEqual(len(window.review_items), 1)
        with asked(QMessageBox.StandardButton.Yes):
            button(panel, "review.waiting.complete").click()
        self.app.processEvents()
        self.assertIn(self.task(task)["status"], ("완료", "끝남"))
        self.assertIsNotNone(self.task(task)["completed_utc"])
        self.assertEqual(window.review_items, [])

    def test_item_resolved_elsewhere_after_selection_shows_the_stale_message_and_does_nothing(self):
        task = self.waiting_task()
        window = self.open_window()
        panel = self.select("waiting")
        self.assertTrue(self.planner.resolve_waiting(self.planner.waiting_reviews()[0], "이전 상태 복귀"))
        with asked(QMessageBox.StandardButton.Yes):
            button(panel, "review.waiting.complete").click()
        self.app.processEvents()
        self.assertEqual(self.status_text(), STALE)
        self.assertEqual(self.task(task)["status"], "하는 중")
        self.assertIsNone(self.task(task)["completed_utc"])
        self.assertEqual(window.review_items, [])

    def test_item_changed_elsewhere_after_selection_is_rejected_by_expected_comparison(self):
        task = self.waiting_task()
        window = self.open_window()
        panel = self.select("waiting")
        later = today() + timedelta(days=5)
        self.assertTrue(self.planner.resolve_waiting(self.planner.waiting_reviews()[0], "계속 대기", later))
        button(panel, "review.waiting.restore").click()
        self.assertEqual(self.status_text(), STALE)
        self.assertEqual(self.task(task)["status"], "기다리는 중")

    def test_after_handling_the_next_row_is_selected_and_counts_drop(self):
        first = self.waiting_task("가 업무")
        self.waiting_task("나 업무")
        window = self.open_window()
        self.assertEqual(len(window.review_items), 2)
        panel = self.select("waiting", 0)
        button(panel, "review.waiting.restore").click()
        self.app.processEvents()
        self.assertEqual(self.task(first)["status"], "하는 중")
        self.assertEqual(len(window.review_items), 1)
        self.assertEqual(window.entries.currentRow(), 0)
        self.assertTrue(window.findChild(QWidget, "review.actions").isVisible())
        self.assertIn("나 업무", " ".join(label.text() for label in window.findChild(QWidget, "review.actions").findChildren(QLabel)))

    # SN-23 -------------------------------------------------------------------------------------------------------
    def test_habit_row_shows_evidence_and_confirm_runs_the_shared_dialog_then_resolves(self):
        habit = self.habit()
        window = self.open_window()
        panel = self.select("habit")
        text = " ".join(label.text() for label in panel.findChildren(QLabel))
        self.assertIn("주간 점검", text)
        self.assertIn(habit["evidence"][0], text)
        first = datetime.combine(today() + timedelta(days=1), time(9))
        with mock.patch("schedule_helper.planning_ui.ask_first_reminder", return_value=first) as dialog:
            button(panel, "review.habit.confirm").click()
        self.app.processEvents()
        self.assertEqual(dialog.call_args.args[1:], ("주간 점검", habit["evidence"]))
        stored = next(item for item in self.planner.list_habits() if item["id"] == habit["id"])
        self.assertEqual((stored["state"], stored["first_local"]), ("active", first.isoformat(timespec="minutes")))
        self.assertEqual([r for r in window.review_items if r["kind"] == "habit"], [])

    def test_cancelling_the_reminder_dialog_leaves_the_proposal_pending(self):
        habit = self.habit()
        window = self.open_window()
        panel = self.select("habit")
        with mock.patch("schedule_helper.planning_ui.ask_first_reminder", return_value=None):
            button(panel, "review.habit.confirm").click()
        self.assertEqual(self.planner.list_habits()[0]["state"], "pending")
        self.assertEqual(len([r for r in window.review_items if r["kind"] == "habit"]), 1)

    def test_dismiss_removes_the_proposal_and_it_does_not_come_back(self):
        habit = self.habit()
        window = self.open_window()
        panel = self.select("habit")
        button(panel, "review.habit.dismiss").click()
        self.app.processEvents()
        self.assertEqual(self.planner.list_habits()[0]["state"], "dismissed")
        self.assertEqual(self.planner.refresh_habits(), 0)
        self.assertEqual([r for r in window.review_items if r["kind"] == "habit"], [])

    def test_habit_resolved_elsewhere_after_selection_shows_the_stale_message(self):
        habit = self.habit()
        window = self.open_window()
        panel = self.select("habit")
        self.assertTrue(self.planner.resolve_habit(habit["id"], None))
        first = datetime.combine(today() + timedelta(days=1), time(9))
        with mock.patch("schedule_helper.planning_ui.ask_first_reminder", return_value=first):
            button(panel, "review.habit.confirm").click()
        self.assertEqual(self.status_text(), STALE)
        self.assertEqual(self.planner.list_habits()[0]["state"], "dismissed")

    def test_a_past_first_reminder_is_reported_and_keeps_the_proposal(self):
        self.habit()
        window = self.open_window()
        panel = self.select("habit")
        past = datetime.combine(today() - timedelta(days=1), time(9))
        with mock.patch("schedule_helper.planning_ui.ask_first_reminder", return_value=past):
            button(panel, "review.habit.confirm").click()
        self.assertIn("앞으로", self.status_text())
        self.assertEqual(self.planner.list_habits()[0]["state"], "pending")

    def test_other_row_kinds_do_not_open_the_action_area(self):
        task = self.store.add_manual("연간 취소")
        window = self.open_window()
        window.review_items.append(dict(kind="annual_cancel", target=task, title="x", caption="y", category=None))
        window.entries.addItem("x")
        window.entries.setCurrentRow(window.entries.count() - 1)
        self.app.processEvents()
        self.assertFalse(window.findChild(QWidget, "review.actions.body").isVisible())

    # SN-24 -------------------------------------------------------------------------------------------------------
    def test_planning_tabs_drop_waiting_and_rename_repeat(self):
        self.assertNotIn("waiting", PLAN_TABS)
        window = self.open_window()
        panel = window.plan_panel
        self.assertNotIn("waiting", panel._pages)
        panel.show_tab("repeat")
        self.assertEqual(panel.tabs.tabText(panel.tabs.indexOf(panel.tab_page("repeat"))), "반복 업무")
        for gone in ("_set_waiting", "_resolve_waiting", "_approve_habit", "_dismiss_habit"):
            self.assertFalse(hasattr(panel, gone), gone)
        self.assertEqual(panel.findChildren(QPushButton, "records.waitTask"), [])
        titles = {b.text() for b in panel.findChildren(QPushButton)}
        for kept in ("완료 기록 다시 확인", "알림 중단"):
            self.assertIn(kept, titles)
        self.assertNotIn("업무를 대기로 전환…", titles)
        self.assertNotIn("선택 제안 확인…", titles)
        self.assertNotIn("제안 제외", titles)

    def test_repeat_tab_links_new_proposals_to_the_review_list(self):
        self.habit()
        window = self.open_window()
        nav_action(window, "annual").trigger()
        window.plan_panel.show_tab("repeat")
        link = button(window.plan_panel, "plan.repeat.reviewLink")
        self.assertIn("새 제안은 확인함에서 확인합니다", link.text())
        link.click()
        self.assertEqual(window.section, "확인함")

    def test_active_reminders_can_still_be_stopped_from_the_repeat_tab(self):
        habit = self.habit()
        self.assertTrue(self.planner.resolve_habit(habit["id"], datetime.combine(today() + timedelta(days=1), time(9))))
        window = self.open_window()
        nav_action(window, "annual").trigger()
        panel = window.plan_panel
        panel.show_tab("repeat")
        self.assertEqual(panel.habits.rowCount(), 1)
        panel.habits.selectRow(0)
        with asked(QMessageBox.StandardButton.Yes):
            button(panel, "plan.repeat.stopHabit").click()
        self.assertEqual(self.planner.list_habits()[0]["state"], "stopped")

    def test_opening_a_waiting_row_with_enter_stays_on_the_review_page(self):
        self.waiting_task()
        window = self.open_window()
        self.select("waiting")
        window.open_row(window.entries.item(0))
        self.assertEqual(window.section, "확인함")

    def test_calendar_routes_still_reach_the_repeat_and_annual_tabs(self):
        window = self.open_window()
        window.open_row(self.route_item("tab/repeat"))
        self.assertEqual((window.section, plan_tab(window)), ("연간 업무", "repeat"))
        window.open_row(self.route_item("tab/annual"))
        self.assertEqual(plan_tab(window), "annual")

    def route_item(self, ident):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidgetItem
        item = QListWidgetItem("x")
        item.setData(Qt.ItemDataRole.UserRole, ident)
        return item

    def test_board_cards_offer_the_task_menu_and_only_unfinished_ones_the_wait_item(self):
        from PySide6.QtCore import Qt
        self.store.add_manual("메뉴 시험")
        window = self.open_window()
        nav_action(window, "board").trigger()
        self.app.processEvents()
        lanes = window._dashboard_board_rows
        for state in ("할 일", "하는 중", "기다리는 중", "끝남"):  # the shared task menu (tests/test_task_context_menu.py)
            self.assertEqual(lanes[state].contextMenuPolicy(), Qt.ContextMenuPolicy.CustomContextMenu, state)
        from schedule_helper.qt_task_menu import build_menu

        open_id = lanes["할 일"].item(0).data(Qt.ItemDataRole.UserRole)
        self.assertIn("task.menu.wait", [a.objectName() for a in build_menu(window, open_id).actions()])
    # wait_task keeps what 업무를 대기로 전환… offered ------------------------------------------------------------
    def test_wait_task_offers_auto_return_and_records_prior_state(self):
        task = self.store.add_manual("자료 도착 대기")
        self.store.set_status(task, "하는 중")
        window = self.open_window()
        when = today() + timedelta(days=2)
        with mock.patch("schedule_helper.planning_ui.ask_wait_settings", return_value=(f"{when.isoformat()} 08:30", True)):
            window.wait_task(task)
        row = self.task(task)
        self.assertEqual((row["status"], row["recheck_date"], row["recheck_time"]), ("기다리는 중", when.isoformat(), "08:30"))
        self.assertEqual(self.planner.rows("SELECT task_id FROM waiting_auto_returns"), [{"task_id": task}])
        self.assertEqual(self.planner.rows("SELECT waiting_prior_state FROM task_board WHERE task_id=?", (task,))[0]
                         ["waiting_prior_state"], "하는 중")


if __name__ == "__main__":
    unittest.main()
