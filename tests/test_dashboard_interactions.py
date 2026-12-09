"""DI: 통합 현황 / 달력 / 업무 진행판 interactions (docs/qa/DASHBOARD-INTERACTIONS.md).

Day click -> the day popup, event/card click -> the task detail, card drag between lanes -> the status change.
The clock is injected (desktop.today); QDrag.exec is replaced by a fake that records the drag and, when asked, delivers
the drop to the target lane, so the whole press -> drag -> drop path runs without a real drag loop.
"""
import os
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from schedule_helper import desktop, qt_board, qt_task_menu
from schedule_helper.desktop import STYLE, Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore
from schedule_helper.qt_board import TASK_MIME, BoardLane, CalendarDay

from ui_ids import nav_action

CURRENT = date(2026, 8, 6)


def mime_for(ident, state):
    import json

    mime = QMimeData()
    mime.setData(TASK_MIME, json.dumps({"id": ident, "state": state}).encode("utf-8"))
    return mime


class FakeDrag:
    """Replaces QDrag: remembers what was dragged; ``deliver`` is set by a test to drop it somewhere."""
    instances = []
    deliver = None

    def __init__(self, source):
        self.source, self.mime, self.pixmap, self.hot = source, None, None, None
        FakeDrag.instances.append(self)

    def setMimeData(self, mime):
        self.mime = mime

    def setPixmap(self, pixmap):
        self.pixmap = pixmap

    def setHotSpot(self, point):
        self.hot = point

    def exec(self, _action):
        if FakeDrag.deliver is not None:
            FakeDrag.deliver(self)
        return Qt.DropAction.IgnoreAction


class DashboardInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "di.db")
        self.addCleanup(self.store.close)
        patcher = patch("schedule_helper.desktop.today", return_value=CURRENT)
        patcher.start()
        self.addCleanup(patcher.stop)
        day = CURRENT.isoformat()
        self.store.save_category("행정")
        self.todo = self.store.add_manual("할 일 업무", day, category="행정")
        self.doing = self.store.add_manual("하는 중 업무", day)
        self.waiting = self.store.add_manual("대기 업무", day)
        self.done = self.store.add_manual("끝난 업무", day)
        self.other = self.store.add_manual("다른 날 업무", (CURRENT + timedelta(days=3)).isoformat())
        self.store.set_status(self.doing, "하는 중")
        self.assertTrue(PlanningStore(self.store).set_waiting(
            self.waiting, CURRENT + timedelta(days=2), recheck_time="09:00"))
        self.store.set_status(self.done, "끝남")
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.window.resize(1240, 820)
        self.window.show()
        self.addCleanup(self.delete, self.window)
        FakeDrag.instances, FakeDrag.deliver = [], None
        patcher = patch.object(qt_board, "QDrag", FakeDrag)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.menus = []
        patcher = patch.object(qt_task_menu, "_run", lambda menu, point: self.menus.append(menu))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app.processEvents()

    def delete(self, widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    # -- helpers ------------------------------------------------------------------------------------------

    def show(self, key):
        nav_action(self.window, key).trigger()
        self.app.processEvents()

    def cell(self, day):
        for position in range(self.window.grid.count()):
            cell = self.window.grid.itemAt(position).widget()
            if isinstance(cell, CalendarDay) and cell.day == day:
                return cell
        raise AssertionError(day)

    def task(self, ident):
        return next(t for t in self.store.tasks() if t["id"] == ident)

    def state(self, ident):
        task = self.task(ident)
        return "끝남" if task["completed_utc"] else task["status"]

    def rows(self, lane):
        return self.window._dashboard_board_rows[lane]

    def card_center(self, lane, ident):
        rows = self.rows(lane)
        for index in range(rows.count()):
            if rows.item(index).data(Qt.ItemDataRole.UserRole) == ident:
                return rows.visualItemRect(rows.item(index)).center()
        raise AssertionError((lane, ident))

    def lane(self, state):
        widget = self.rows(state).parentWidget()
        self.assertIsInstance(widget, BoardLane)
        return widget

    def drop(self, ident, source, target):
        """Deliver a drop of the card to the lane like Qt does (enter, move, drop); returns whether the lane accepted."""
        lane = self.lane(target)
        mime = mime_for(ident, source)
        point = QPointF(20, 60)
        enter = QDragEnterEvent(point.toPoint(), Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(lane, enter)
        move = QDragMoveEvent(point.toPoint(), Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(lane, move)
        accepted = move.isAccepted()
        self.assertEqual(lane.drop_target, accepted)
        drop = QDropEvent(point, Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(lane, drop)
        self.assertFalse(lane.drop_target)
        self.assertEqual(drop.isAccepted(), accepted)
        self.app.processEvents()
        return accepted

    def drag_card(self, lane, ident, target):
        """Press on the card, move past the drag distance, and let the fake drag drop on ``target``."""
        rows = self.rows(lane)
        start = self.card_center(lane, ident)
        FakeDrag.deliver = lambda drag: self.deliver(drag, target)
        QTest.mousePress(rows.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(rows.viewport(), start + QPoint(0, 30))
        QTest.mouseMove(rows.viewport(), start + QPoint(0, 60))
        QTest.mouseRelease(rows.viewport(), Qt.MouseButton.LeftButton, pos=start + QPoint(0, 60))
        self.app.processEvents()

    def deliver(self, drag, target):
        lane = self.lane(target)
        point = QPointF(20, 60)
        for kind in (QDragEnterEvent, QDragMoveEvent):
            event = kind(point.toPoint(), Qt.DropAction.MoveAction, drag.mime, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(lane, event)
        QApplication.sendEvent(lane, QDropEvent(point, Qt.DropAction.MoveAction, drag.mime, Qt.MouseButton.LeftButton,
                                                Qt.KeyboardModifier.NoModifier))

    @staticmethod
    def double_click(widget, point):
        """QTest does not reach a second top-level window (the popup) in the offscreen platform: send the events."""
        from PySide6.QtGui import QMouseEvent

        left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        for kind, buttons in ((QEvent.Type.MouseButtonPress, left), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
                              (QEvent.Type.MouseButtonDblClick, left), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
            QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(point), QPointF(widget.mapToGlobal(point)), left, buttons, none))

    def undo(self):
        button = self.window.task_undo_button
        self.assertIsNotNone(button)
        button.click()
        self.app.processEvents()

    # -- DI-01..03: day click -> the day popup ------------------------------------------------------------

    def click_empty(self, cell):
        QTest.mouseClick(cell, Qt.MouseButton.LeftButton, pos=QPoint(8, 8))
        self.app.processEvents()

    def test_empty_part_of_a_day_opens_the_day_popup_with_its_tasks(self):
        self.click_empty(self.cell(CURRENT))
        popup = self.window.day_popup
        self.assertTrue(popup.isVisible())
        self.assertEqual(self.window.section, "통합 현황")
        self.assertEqual(popup.heading.text(), "8/6(목) 업무")
        shown = {popup.rows.item(i).data(Qt.ItemDataRole.UserRole): popup.rows.item(i).text() for i in range(popup.rows.count())}
        self.assertEqual(set(shown), {self.todo, self.doing, self.waiting, self.done})
        self.assertIn("할 일 업무", shown[self.todo])
        self.assertIn("할 일", shown[self.todo].splitlines()[1])  # status
        self.assertIn("끝남", shown[self.done])
        category = next(popup.rows.item(i).data(qt_board._CARD_DATA_ROLE) for i in range(popup.rows.count())
                        if popup.rows.item(i).data(Qt.ItemDataRole.UserRole) == self.todo)
        self.assertEqual(category[5], "행정")  # the chip the card delegate paints
        self.assertEqual((popup.register.text(), popup.daily.text()), ("이 날짜로 등록…", "일자별 업무에서 보기"))
        self.assertFalse(popup.empty.isVisible())
        self.assertEqual(self.window.selected_day, CURRENT)

    def test_day_without_tasks_shows_the_empty_text_and_the_register_button(self):
        quiet = CURRENT + timedelta(days=10)
        self.click_empty(self.cell(quiet))
        popup = self.window.day_popup
        self.assertEqual((popup.heading.text(), popup.rows.count()), ("8/16(일) 업무", 0))
        self.assertTrue(popup.empty.isVisible())
        self.assertEqual(popup.empty.text(), "이 날 등록된 업무가 없습니다")
        self.assertTrue(popup.register.isEnabled())

    def test_register_button_opens_the_quick_entry_for_the_day_and_the_new_task_shows(self):
        from PySide6.QtWidgets import QLineEdit, QMessageBox, QPushButton
        day = CURRENT + timedelta(days=10)
        self.click_empty(self.cell(day))
        self.window.day_popup.register.click()
        entry = self.window.entry
        self.assertTrue(entry.isVisible())
        self.assertEqual(entry.findChild(QLineEdit, "manual.due").text(), day.isoformat())
        entry.findChild(QLineEdit, "manual.name").setText("새 업무")
        # The form judges past dates against the real today while this test's calendar is fixed in 2026-08: say yes.
        with patch("schedule_helper.qt_common.QMessageBox.question", return_value=QMessageBox.Yes):
            next(b for b in entry.findChildren(QPushButton) if b.text() == "등록").click()
        self.app.processEvents()
        self.assertTrue(any(t["title"] == "새 업무" and t["due"] == day.isoformat() for t in self.store.tasks()))
        popup = self.window.day_popup
        self.assertEqual(popup.rows.count(), 1)  # refilled by the refresh
        self.assertFalse(popup.empty.isVisible())

    def test_cancelling_the_quick_entry_adds_nothing(self):
        before = len(self.store.tasks())
        self.click_empty(self.cell(CURRENT + timedelta(days=10)))
        self.window.day_popup.register.click()
        self.window.entry.reject()
        self.assertEqual(len(self.store.tasks()), before)

    def test_daily_button_opens_the_day_list_and_closes_the_popup(self):
        self.click_empty(self.cell(CURRENT))
        self.window.day_popup.daily.click()
        self.assertEqual((self.window.section, self.window.selected_day), ("일자별 업무", CURRENT))
        self.assertFalse(self.window.day_popup.isVisible())

    def test_popup_row_double_click_and_enter_open_the_detail(self):
        self.click_empty(self.cell(CURRENT))
        rows = self.window.day_popup.rows
        index = next(i for i in range(rows.count()) if rows.item(i).data(Qt.ItemDataRole.UserRole) == self.doing)
        point = rows.visualItemRect(rows.item(index)).center()
        with patch("schedule_helper.qt_details.show_task", return_value=False) as opened:
            self.double_click(rows.viewport(), point)
            self.assertEqual([c.args[2]["id"] for c in opened.call_args_list], [self.doing])
            rows.setCurrentRow(index)
            QTest.keyClick(rows, Qt.Key.Key_Return)
            self.assertEqual([c.args[2]["id"] for c in opened.call_args_list], [self.doing, self.doing])

    def test_popup_row_uses_the_shared_task_menu_and_refills_after_a_change(self):
        self.click_empty(self.cell(CURRENT))
        popup = self.window.day_popup
        rows = popup.rows
        index = next(i for i in range(rows.count()) if rows.item(i).data(Qt.ItemDataRole.UserRole) == self.todo)
        point = rows.visualItemRect(rows.item(index)).center()
        QApplication.sendEvent(rows.viewport(), QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, point, rows.viewport().mapToGlobal(point)))
        self.assertEqual([m.objectName() for m in self.menus], [qt_task_menu.MENU_NAME])
        self.menus[0].findChild(type(self.menus[0].actions()[0]), "task.menu.status.하는 중").trigger()
        self.assertEqual(self.state(self.todo), "하는 중")
        text = {rows.item(i).data(Qt.ItemDataRole.UserRole): rows.item(i).text() for i in range(rows.count())}
        self.assertIn("하는 중", text[self.todo].splitlines()[1])  # the open popup shows the new status

    def test_calendar_page_behaves_the_same(self):
        self.show("calendar")
        self.click_empty(self.cell(CURRENT))
        self.assertEqual((self.window.section, self.window.day_popup.isVisible()), ("달력", True))
        self.window.day_popup.close()
        cell = self.cell(CURRENT)
        with patch("schedule_helper.qt_details.show_task", return_value=False) as opened:
            QTest.mouseClick(cell, Qt.MouseButton.LeftButton, pos=cell.chip_rect(0).center())
        self.assertEqual(len(opened.call_args_list), 1)
        self.assertFalse(self.window.day_popup.isVisible())

    def test_week_view_of_the_calendar_page_behaves_the_same(self):
        self.show("calendar")
        self.window.calendar_period.setCurrentIndex(1)
        self.app.processEvents()
        self.click_empty(self.cell(CURRENT))
        self.assertTrue(self.window.day_popup.isVisible())

    # -- DI-04..05: event and card click -> the task detail -----------------------------------------------

    def test_click_on_an_event_chip_opens_the_detail_not_the_popup(self):
        cell = self.cell(CURRENT)
        shown = cell._layout()[2]
        self.assertGreaterEqual(shown, 1)
        for index in range(shown):  # every visible chip opens its own task
            with patch("schedule_helper.qt_details.show_task", return_value=False) as opened:
                QTest.mouseClick(cell, Qt.MouseButton.LeftButton, pos=cell.chip_rect(index).center())
            self.assertEqual([c.args[2]["id"] for c in opened.call_args_list], [cell.events[index][2]])
        self.assertFalse(self.window.day_popup is not None and self.window.day_popup.isVisible())

    def test_chip_hit_test_leaves_the_date_line_and_the_gap_to_the_day_click(self):
        cell = self.cell(CURRENT)
        self.assertIsNone(cell.event_at(QPoint(8, 8)))
        self.assertIsNone(cell.event_at(QPoint(8, cell.height() - 2)))
        self.assertEqual(cell.event_at(cell.chip_rect(0).center()), cell.events[0])

    def test_click_on_a_card_opens_the_detail_and_enter_does_too(self):
        for key in ("dashboard", "board"):
            with self.subTest(page=key):
                self.show(key)
                rows = self.rows("하는 중")
                with patch("schedule_helper.qt_details.show_task", return_value=False) as opened:
                    QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=self.card_center("하는 중", self.doing))
                    self.assertEqual([c.args[2]["id"] for c in opened.call_args_list], [self.doing])
                    self.assertEqual(self.window.task_selection, self.doing)
                    rows.setCurrentRow(0)
                    QTest.keyClick(rows, Qt.Key.Key_Return)
                    self.assertEqual(len(opened.call_args_list), 2)

    def test_a_click_that_becomes_a_drag_does_not_open_the_detail(self):
        rows = self.rows("할 일")
        start = self.card_center("할 일", self.todo)
        with patch("schedule_helper.qt_details.show_task", return_value=False) as opened:
            FakeDrag.deliver = None  # the drag is started and nothing is dropped
            QTest.mousePress(rows.viewport(), Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(rows.viewport(), start + QPoint(0, 40))
            QTest.mouseRelease(rows.viewport(), Qt.MouseButton.LeftButton, pos=start + QPoint(0, 40))
            self.app.processEvents()
        self.assertEqual(len(FakeDrag.instances), 1)
        self.assertFalse(opened.called)
        self.assertEqual(self.state(self.todo), "할 일")

    def test_a_small_movement_stays_a_click(self):
        rows = self.rows("할 일")
        start = self.card_center("할 일", self.todo)
        with patch("schedule_helper.qt_details.show_task", return_value=False) as opened:
            QTest.mousePress(rows.viewport(), Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(rows.viewport(), start + QPoint(1, 1))
            QTest.mouseRelease(rows.viewport(), Qt.MouseButton.LeftButton, pos=start + QPoint(1, 1))
        self.assertEqual(len(opened.call_args_list), 1)
        self.assertEqual(FakeDrag.instances, [])

    def test_the_drag_carries_the_card_picture_and_the_task(self):
        self.drag_card("할 일", self.todo, "할 일")  # dropped on its own lane: nothing happens
        drag = FakeDrag.instances[0]
        self.assertFalse(drag.pixmap.isNull())
        self.assertGreater(drag.pixmap.width(), 100)
        import json
        self.assertEqual(json.loads(bytes(drag.mime.data(TASK_MIME)).decode()), {"id": self.todo, "state": "할 일"})
        self.assertEqual(self.state(self.todo), "할 일")

    # -- DI-06..: drag and drop between lanes ---------------------------------------------------------------

    def test_drag_to_the_next_lane_changes_the_status_and_one_undo_restores_it(self):
        self.drag_card("할 일", self.todo, "하는 중")
        self.assertEqual(self.state(self.todo), "하는 중")
        self.assertEqual(self.window.task_selection, self.todo)
        self.assertEqual(self.rows("하는 중").currentItem().data(Qt.ItemDataRole.UserRole), self.todo)
        self.undo()
        self.assertEqual(self.state(self.todo), "할 일")

    def test_every_transition_between_the_open_lanes(self):
        cases = [(self.doing, "하는 중", "할 일"), (self.todo, "할 일", "하는 중"),
                 (self.waiting, "기다리는 중", "하는 중"), (self.doing, "하는 중", "할 일")]
        for ident, source, target in cases:
            with self.subTest(task=ident, move=f"{source}->{target}"):
                self.assertTrue(self.drop(ident, source, target))
                self.assertEqual(self.state(ident), target)
        self.assertIsNone(self.task(self.waiting)["recheck_date"])

    def test_drop_on_waiting_asks_for_the_recheck_date_and_offers_one_undo(self):
        with patch("schedule_helper.planning_ui.ask_wait_settings", return_value=("2026-08-08 09:00", False)) as ask:
            self.assertTrue(self.drop(self.todo, "할 일", "기다리는 중"))
        ask.assert_called_once()
        task = self.task(self.todo)
        self.assertEqual((task["status"], task["recheck_date"]), ("기다리는 중", "2026-08-08"))
        self.undo()
        self.assertEqual((self.task(self.todo)["status"], self.task(self.todo)["recheck_date"]), ("할 일", None))

    def test_dismissing_the_wait_dialog_cancels_the_move(self):
        with patch("schedule_helper.planning_ui.ask_wait_settings", return_value=None):
            self.drop(self.doing, "하는 중", "기다리는 중")
        self.assertEqual(self.state(self.doing), "하는 중")
        self.assertIsNone(getattr(self.window, "task_undo_button", None))
        self.assertIn(self.doing, [self.rows("하는 중").item(i).data(Qt.ItemDataRole.UserRole)
                                   for i in range(self.rows("하는 중").count())])

    def test_drop_on_the_finished_lane_completes_and_offers_undo(self):
        with patch("schedule_helper.qt_details.confirm_completion") as ask:
            self.assertTrue(self.drop(self.todo, "할 일", "끝남"))
        ask.assert_not_called()  # the stock question is not asked
        self.assertEqual(self.state(self.todo), "끝남")
        self.assertEqual(self.window.task_selection, self.todo)
        self.undo()
        self.assertEqual(self.state(self.todo), "할 일")

    def test_a_deliberate_completion_question_is_asked_and_no_keeps_the_task(self):
        with self.store._write() as db:
            db.execute("UPDATE task_plan SET completion_check=? WHERE task_id=?", ("회신 공문을 보냈나요?", self.todo))
        with patch("schedule_helper.qt_details.confirm_completion", return_value=False) as ask:
            self.drop(self.todo, "할 일", "끝남")
        ask.assert_called_once()
        self.assertEqual(self.state(self.todo), "할 일")
        self.assertIsNone(getattr(self.window, "task_undo_button", None))
        with patch("schedule_helper.qt_details.confirm_completion", return_value=True):
            self.drop(self.todo, "할 일", "끝남")
        self.assertEqual(self.state(self.todo), "끝남")

    def test_a_waiting_task_can_be_finished_by_drag(self):
        self.drop(self.waiting, "기다리는 중", "끝남")
        self.assertEqual(self.state(self.waiting), "끝남")

    def test_a_finished_task_reopens_into_todo_or_doing_and_undo_finishes_it_again(self):
        self.assertTrue(self.drop(self.done, "끝남", "할 일"))
        self.assertEqual(self.state(self.done), "할 일")
        self.undo()
        self.assertEqual(self.state(self.done), "끝남")
        self.assertTrue(self.drop(self.done, "끝남", "하는 중"))
        self.assertEqual(self.state(self.done), "하는 중")
        self.assertIsNone(self.task(self.done)["completed_utc"])

    def test_forbidden_drops_show_no_target_and_change_nothing(self):
        self.assertFalse(self.drop(self.done, "끝남", "기다리는 중"))  # a finished task cannot wait
        self.assertFalse(self.drop(self.todo, "할 일", "할 일"))  # same lane
        self.assertFalse(self.drop(self.waiting, "기다리는 중", "기다리는 중"))
        self.assertEqual([self.state(i) for i in (self.done, self.todo, self.waiting)], ["끝남", "할 일", "기다리는 중"])
        self.assertIsNone(getattr(self.window, "task_undo_button", None))

    def test_foreign_drops_are_refused(self):
        lane = self.lane("하는 중")
        mime = QMimeData()
        mime.setText("무관한 글")
        event = QDragMoveEvent(QPoint(5, 5), Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton,
                               Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(lane, event)
        self.assertFalse(event.isAccepted())

    def test_drag_leave_clears_the_highlight(self):
        lane = self.lane("하는 중")
        mime = mime_for(self.todo, "할 일")
        QApplication.sendEvent(lane, QDragEnterEvent(QPoint(5, 5), Qt.DropAction.MoveAction, mime,
                                                     Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.assertTrue(lane.drop_target)
        self.assertEqual(lane.property("dropTarget"), True)
        from PySide6.QtGui import QDragLeaveEvent
        QApplication.sendEvent(lane, QDragLeaveEvent())
        self.assertFalse(lane.drop_target)

    def test_full_drag_from_the_board_page_with_category_filter_and_search(self):
        self.show("board")
        index = self.window.category.findData("행정")
        self.window.category.setCurrentIndex(index)
        self.window.search.setText("할 일")
        self.app.processEvents()
        self.assertEqual([self.rows(s).count() for s in ("할 일", "하는 중", "기다리는 중", "끝남")], [1, 0, 0, 0])
        self.drag_card("할 일", self.todo, "하는 중")
        self.assertEqual(self.state(self.todo), "하는 중")
        self.assertEqual(self.window.category.currentData(), "행정")
        self.assertEqual(self.window.search.text(), "할 일")
        self.assertEqual([self.rows(s).count() for s in ("할 일", "하는 중")], [0, 1])
        self.assertEqual(self.rows("하는 중").currentItem().data(Qt.ItemDataRole.UserRole), self.todo)
        self.undo()
        self.assertEqual(self.state(self.todo), "할 일")

    def test_a_task_that_vanished_before_the_drop_just_refreshes(self):
        lane = self.lane("하는 중")
        lane.moved(999999, "하는 중")  # not in the store
        self.assertEqual(self.state(self.doing), "하는 중")

    def test_menu_and_drag_end_in_the_same_state(self):
        menu_task = self.todo
        qt_task_menu.save_changes(self.window, menu_task, status="하는 중")
        via_menu = {k: self.task(menu_task)[k] for k in ("status", "completed_utc", "recheck_date")}
        qt_task_menu.save_changes(self.window, menu_task, status="할 일")
        self.drop(menu_task, "할 일", "하는 중")
        via_drag = {k: self.task(menu_task)[k] for k in ("status", "completed_utc", "recheck_date")}
        self.assertEqual(via_menu, via_drag)


class RulesTests(unittest.TestCase):
    def test_can_move(self):
        states = ("할 일", "하는 중", "기다리는 중", "끝남")
        allowed = {(a, b) for a in states for b in states if qt_task_menu.can_move(a, b)}
        self.assertEqual(allowed, {
            ("할 일", "하는 중"), ("할 일", "기다리는 중"), ("할 일", "끝남"),
            ("하는 중", "할 일"), ("하는 중", "기다리는 중"), ("하는 중", "끝남"),
            ("기다리는 중", "할 일"), ("기다리는 중", "하는 중"), ("기다리는 중", "끝남"),
            ("끝남", "할 일"), ("끝남", "하는 중")})
        self.assertFalse(qt_task_menu.can_move("할 일", "없는 열"))


if __name__ == "__main__":
    unittest.main()
