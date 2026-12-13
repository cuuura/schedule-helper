"""TCM: one right-click menu for every task list (docs/qa/TASK-CONTEXT-MENU.md)."""
import os
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtGui import QAction, QContextMenuEvent, QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from schedule_helper import desktop, qt_task_menu
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore

from ui_ids import nav_action


class TaskContextMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "menu.db")
        self.addCleanup(self.store.close)
        day = desktop.today().isoformat()
        self.todo = self.store.add_manual("할 일 업무", day)
        self.doing = self.store.add_manual("하는 중 업무", day)
        self.waiting = self.store.add_manual("대기 업무", day)
        self.done = self.store.add_manual("끝난 업무", day)
        self.store.set_status(self.doing, "하는 중")
        self.assertTrue(PlanningStore(self.store).set_waiting(
            self.waiting, desktop.today() + timedelta(days=2), recheck_time="09:00"))
        self.store.set_status(self.done, "끝남")
        self.store.save_category("행정")
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.window.resize(1240, 820)
        self.window.show()
        self.addCleanup(self.delete, self.window)
        self.menus = []
        patcher = patch.object(qt_task_menu, "_run", lambda menu, point: self.menus.append(menu))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app.processEvents()

    def delete(self, widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def set_completion_question(self, task, question):
        with self.store._write() as db:
            db.execute("UPDATE task_plan SET completion_check=? WHERE task_id=?", (question, task))

    def show(self, key):
        nav_action(self.window, key).trigger()
        self.app.processEvents()

    def row_of(self, view, ident):
        for row in range(view.count()):
            if view.item(row).data(Qt.ItemDataRole.UserRole) == ident:
                return row
        self.fail(f"task {ident} is not in the list")

    def right_click(self, view, ident):
        row = self.row_of(view, ident)
        view.scrollToItem(view.item(row))
        point = view.visualItemRect(view.item(row)).center()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, view.viewport().mapToGlobal(point))
        self.menus.clear()
        QApplication.sendEvent(view.viewport(), event)
        self.assertEqual(len(self.menus), 1, "right click must open exactly one menu")
        self.assertEqual(view.currentRow(), row, "right click selects the row first")
        return self.menus[0]

    @staticmethod
    def texts(menu):
        return [action.text() for action in menu.actions() if not action.isSeparator()]

    @staticmethod
    def action(menu, name):
        found = menu.findChild(QAction, name)
        assert found is not None, name
        return found

    # -- every list shows the same menu -------------------------------------------------------------------

    def test_daily_list_right_click_opens_the_task_menu(self):
        self.show("daily")
        menu = self.right_click(self.window.entries, self.todo)
        self.assertEqual(menu.objectName(), "task.contextMenu")
        self.assertIn("할 일 업무", menu.accessibleName())
        self.assertEqual(self.texts(menu), ["상세 열기", "완료", "대기로 전환…", "하는 중으로", "상세에서 마감 변경…", "구분 변경", "중요도", "알림 미루기",
            "보관… (취소는 상세에서)"])
        self.assertTrue(menu.defaultAction().text() == "상세 열기")

    def test_briefing_list_has_the_menu(self):
        self.show("briefing")
        menu = self.right_click(self.window.entries, self.todo)
        self.assertEqual(menu.objectName(), "task.contextMenu")

    def test_board_cards_use_the_shared_menu_instead_of_the_single_item_menu(self):
        self.show("board")
        rows = self.window._dashboard_board_rows["할 일"]
        menu = self.right_click(rows, self.todo)
        self.assertEqual(menu.objectName(), "task.contextMenu")
        self.assertIn("대기로 전환…", self.texts(menu))
        self.assertEqual(self.window.task_selection, self.todo)

    def test_dashboard_board_has_the_menu_in_every_lane(self):
        self.show("dashboard")
        for state, ident in (("하는 중", self.doing), ("기다리는 중", self.waiting), ("끝남", self.done)):
            menu = self.right_click(self.window._dashboard_board_rows[state], ident)
            self.assertEqual(menu.objectName(), "task.contextMenu", state)

    def test_search_results_have_the_menu_for_task_rows_only(self):
        self.show("records")
        panel = self.window.plan_panel
        panel.record_kind.setCurrentText("업무 기록")
        self.app.processEvents()
        table = panel.records
        self.assertGreater(table.rowCount(), 0)
        point = table.visualItemRect(table.item(0, 1)).center()
        self.menus.clear()
        QApplication.sendEvent(table.viewport(), QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, point, table.viewport().mapToGlobal(point)))
        self.assertEqual(len(self.menus), 1)
        self.assertEqual(self.menus[0].objectName(), "task.contextMenu")
        self.assertEqual(table.currentRow(), 0)
        panel.record_kind.setCurrentText("변경 이력")  # change rows are not tasks
        self.app.processEvents()
        if table.rowCount():
            point = table.visualItemRect(table.item(0, 1)).center()
            self.menus.clear()
            QApplication.sendEvent(table.viewport(), QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse, point, table.viewport().mapToGlobal(point)))
            self.assertEqual(self.menus, [])

    def test_headings_and_empty_space_open_no_menu(self):
        self.show("briefing")
        view = self.window.entries
        heading = next(row for row in range(view.count()) if view.item(row).data(Qt.ItemDataRole.UserRole) is None)
        point = view.visualItemRect(view.item(heading)).center()
        self.menus.clear()
        QApplication.sendEvent(view.viewport(), QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, point, view.viewport().mapToGlobal(point)))
        self.assertEqual(self.menus, [])

    # -- item set per state -----------------------------------------------------------------------------

    def test_item_set_per_state(self):
        self.show("daily")
        view = self.window.entries
        doing = self.right_click(view, self.doing)
        self.assertEqual(self.texts(doing), ["상세 열기", "완료", "대기로 전환…", "할 일로", "상세에서 마감 변경…", "구분 변경", "중요도", "알림 미루기",
            "보관… (취소는 상세에서)"])
        self.assertIsNone(doing.findChild(QMenu, "task.menu.status"))  # one entry: a direct item, no submenu
        waiting = self.right_click(view, self.waiting)
        self.assertIn("대기 재확인 다시 설정…", self.texts(waiting))
        self.assertNotIn("대기로 전환…", self.texts(waiting))
        self.assertEqual([a.text() for a in waiting.findChild(QMenu, "task.menu.status").actions()], ["할 일", "하는 중"])
        done = self.right_click(view, self.done)
        self.assertEqual(self.texts(done), ["상세 열기", "완료 취소", "구분 변경", "중요도", "보관… (취소는 상세에서)"])

    def test_category_submenu_lists_categories_and_marks_the_current_one(self):
        self.show("daily")
        menu = self.right_click(self.window.entries, self.todo)
        sub = menu.findChild(QMenu, "task.menu.category")
        names = [a.text() for a in sub.actions()]
        self.assertEqual(names, ["미분류"] + [row["name"] for row in self.store.categories()])
        self.assertIn("행정", names)
        self.assertEqual([a.isChecked() for a in sub.actions()], [True] + [False] * (len(names) - 1))

    # -- each item calls the existing action ------------------------------------------------------------

    def test_open_complete_wait_call_the_workspace_actions(self):
        self.show("daily")
        view = self.window.entries
        with patch.object(self.window, "detail") as detail:
            self.action(self.right_click(view, self.todo), "task.menu.open").trigger()
            detail.assert_called_once_with(self.todo)
        with patch.object(self.window, "complete") as complete:
            self.action(self.right_click(view, self.todo), "task.menu.complete").trigger()
            complete.assert_called_once_with(self.todo)
        with patch.object(self.window, "wait_task") as wait:
            self.action(self.right_click(view, self.todo), "task.menu.wait").trigger()
            wait.assert_called_once_with(self.todo)
            self.action(self.right_click(view, self.waiting), "task.menu.wait").trigger()
            wait.assert_called_with(self.waiting)

    def test_deadline_opens_the_detail_dialog_on_the_deadline_field(self):
        self.show("daily")
        with patch("schedule_helper.qt_details.show_task", return_value=0) as show:
            self.action(self.right_click(self.window.entries, self.todo), "task.menu.due").trigger()
        self.assertEqual(show.call_args.kwargs, {"focus": "due"})
        self.assertEqual(show.call_args.args[2]["id"], self.todo)

    def test_importance_submenu_changes_the_importance_like_the_detail_dialog(self):
        self.show("daily")
        menu = self.right_click(self.window.entries, self.todo)
        sub = menu.findChild(QMenu, "task.menu.importance")
        self.assertEqual([a.text() for a in sub.actions()], ["일반", "중요", "매우 중요", "낮음"])
        self.assertTrue(self.action(menu, "task.menu.importance.0").isChecked())
        for level in (2, 3, 1, 0):
            self.action(self.right_click(self.window.entries, self.todo), "task.menu.importance.%d" % level).trigger()
            self.assertEqual(next(t for t in self.store.tasks() if t["id"] == self.todo)["importance"], level)

    def test_snooze_submenu_uses_the_reminder_engines_snooze(self):
        self.show("daily")
        with patch.object(self.window, "snooze_panel_task") as snooze:
            menu = self.right_click(self.window.entries, self.todo)
            self.action(menu, "panel.menu.snooze.hour").trigger()
            self.action(menu, "panel.menu.snooze.morning").trigger()
        self.assertEqual([c.args for c in snooze.call_args_list], [(self.todo, "hour"), (self.todo, "morning")])
        done = self.right_click(self.window.entries, self.done)
        self.assertIsNone(done.findChild(QMenu, "panel.menu.snooze"))

    def test_the_menu_has_no_title_copy(self):
        self.show("daily")
        self.assertIsNone(self.right_click(self.window.entries, self.todo).findChild(QAction, "task.menu.copy"))

    def test_complete_goes_through_workspace_complete_and_undo_is_recorded(self):
        self.show("daily")
        with patch("schedule_helper.qt_details.confirm_completion", return_value=True) as ask:
            self.action(self.right_click(self.window.entries, self.todo), "task.menu.complete").trigger()
        ask.assert_not_called()  # the stock question is not asked (same rule as the panel checkbox)
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == self.todo)["status"], "끝남")
        undo = self.window.task_undo_button
        undo.click()
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == self.todo)["status"], "할 일")

    def test_complete_keeps_the_completion_check_question(self):
        from schedule_helper.operations import task_plan
        self.show("daily")
        self.set_completion_question(self.todo, "회신 공문을 보냈나요?")
        self.assertEqual(task_plan(self.store, self.todo)["completion_check"], "회신 공문을 보냈나요?")
        with patch("schedule_helper.qt_details.confirm_completion", return_value=False) as ask:
            self.action(self.right_click(self.window.entries, self.todo), "task.menu.complete").trigger()
        ask.assert_called_once()
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == self.todo)["status"], "할 일")

    def test_reopen_a_finished_task_and_undo(self):
        self.show("daily")
        self.action(self.right_click(self.window.entries, self.done), "task.menu.reopen").trigger()
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == self.done)["status"], "할 일")
        self.window.task_undo_button.click()
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == self.done)["status"], "끝남")

    def test_status_change_and_undo(self):
        self.show("board")
        rows = self.window._dashboard_board_rows["할 일"]
        self.action(self.right_click(rows, self.todo), "task.menu.status.하는 중").trigger()
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == self.todo)["status"], "하는 중")
        self.window.task_undo_button.click()
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == self.todo)["status"], "할 일")

    def test_status_change_out_of_waiting(self):
        self.show("daily")
        self.action(self.right_click(self.window.entries, self.waiting), "task.menu.status.하는 중").trigger()
        task = next(t for t in self.store.tasks() if t["id"] == self.waiting)
        self.assertEqual((task["status"], task["recheck_date"]), ("하는 중", None))

    def test_category_change_saves_through_details_and_undo_is_recorded(self):
        self.show("daily")
        self.action(self.right_click(self.window.entries, self.todo), "task.menu.category.행정").trigger()
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == self.todo)["category"], "행정")
        self.window.task_undo_button.click()
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == self.todo)["category"], "")

    def test_category_change_keeps_a_waiting_task_waiting(self):
        self.show("daily")
        before = next(t for t in self.store.tasks() if t["id"] == self.waiting)
        self.action(self.right_click(self.window.entries, self.waiting), "task.menu.category.행정").trigger()
        after = next(t for t in self.store.tasks() if t["id"] == self.waiting)
        self.assertEqual((after["status"], after["recheck_date"], after["category"]),
                         ("기다리는 중", before["recheck_date"], "행정"))

    def test_archive_asks_first_then_archives_and_offers_undo(self):
        self.show("daily")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            self.action(self.right_click(self.window.entries, self.todo), "task.menu.archive").trigger()
        ask.assert_called_once()
        self.assertIn(self.todo, [t["id"] for t in self.store.tasks()])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.action(self.right_click(self.window.entries, self.todo), "task.menu.archive").trigger()
        self.assertNotIn(self.todo, [t["id"] for t in self.store.tasks()])
        self.window.task_undo_button.click()
        self.assertIn(self.todo, [t["id"] for t in self.store.tasks()])

    def test_archive_calls_the_planning_archive(self):
        self.show("daily")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                patch.object(PlanningStore, "archive_task", return_value=False) as archive:
            self.action(self.right_click(self.window.entries, self.todo), "task.menu.archive").trigger()
        archive.assert_called_once_with(self.todo)

    # -- keyboard ---------------------------------------------------------------------------------------

    def test_menu_key_and_shift_f10_open_the_menu_on_the_current_row(self):
        self.show("daily")
        view = self.window.entries
        view.setFocus()
        view.setCurrentRow(self.row_of(view, self.doing))
        for key, modifier in ((Qt.Key.Key_Menu, Qt.KeyboardModifier.NoModifier),
                              (Qt.Key.Key_F10, Qt.KeyboardModifier.ShiftModifier)):
            self.menus.clear()
            QTest.keyClick(view, key, modifier)
            QTest.qWait(320)
            self.assertEqual(len(self.menus), 1, key)
            self.assertEqual(self.menus[0].objectName(), "task.contextMenu")
            self.assertIn("하는 중 업무", self.menus[0].accessibleName())

    def test_keyboard_context_menu_event_opens_one_menu(self):
        self.show("board")
        rows = self.window._dashboard_board_rows["할 일"]
        rows.setFocus()
        rows.setCurrentRow(self.row_of(rows, self.todo))
        self.menus.clear()
        QApplication.sendEvent(rows, QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(5, 5), rows.mapToGlobal(QPoint(5, 5))))
        QApplication.sendEvent(rows, QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(5, 5), rows.mapToGlobal(QPoint(5, 5))))
        self.assertEqual(len(self.menus), 1)

    def test_keyboard_with_no_current_row_opens_nothing(self):
        self.show("daily")
        view = self.window.entries
        view.setCurrentRow(-1)
        QTest.keyClick(view, Qt.Key.Key_Menu)
        self.assertEqual(self.menus, [])


if __name__ == "__main__":
    unittest.main()
