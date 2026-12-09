import os
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from schedule_helper.desktop import STYLE, Workspace
    from schedule_helper.qt_board import CalendarDay
except ImportError:
    QApplication = None

from schedule_helper.desktop_store import DesktopStore


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class DashboardCalendarBoardTests(TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.app.setStyleSheet(STYLE)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DesktopStore(Path(temp.name) / "work.sqlite3")
        self.addCleanup(self.store.close)
        self.current = date(2026, 8, 6)  # A six-week calendar with days on both edges.
        today = mock.patch("schedule_helper.desktop.today", return_value=self.current)
        today.start()
        self.addCleanup(today.stop)

    def workspace(self):
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        window.resize(1024, 768)
        window.show()
        self.app.processEvents()
        return window

    @staticmethod
    def day_cell(window, day):
        for position in range(window.grid.count()):
            cell = window.grid.itemAt(position).widget()
            if isinstance(cell, CalendarDay) and cell.day == day:
                return cell
        raise AssertionError(f"No calendar cell for {day}")

    def test_week_navigation_shows_monday_to_sunday_then_advances_seven_days(self):
        window = self.workspace()
        window.navigate("달력")
        window.calendar_period.setCurrentIndex(1)
        self.assertEqual(window.grid.count(), 14)
        self.day_cell(window, date(2026, 8, 3))
        self.day_cell(window, date(2026, 8, 9))
        window.nxt.click()
        self.day_cell(window, date(2026, 8, 10))
        self.day_cell(window, date(2026, 8, 16))
        window.go_today()
        self.day_cell(window, self.current)

    def test_compact_calendar_keeps_all_events_and_opens_focused_day(self):
        for title in ("보고서 1차 제출", "보고서 2차 제출", "수강 내용 <온라인> 확인", "참여자 명단 제출"):
            self.store.add_manual(title, self.current.isoformat())
        window = self.workspace()
        self.assertEqual((window.width(), window.height()), (1024, 768))
        self.assertEqual(window.grid.count(), 49)
        cell = self.day_cell(window, self.current)
        self.assertTrue(cell.current)
        self.assertGreaterEqual(cell.height(), 43)
        self.assertIn("참여자 명단 제출", cell.accessibleDescription())
        self.assertIn("&lt;온라인&gt;", cell.toolTip())
        self.assertEqual(len(cell.events), 4)
        self.assertTrue(self.day_cell(window, date(2026, 7, 31)).outside)
        cell.setFocus()
        self.app.processEvents()
        window.refresh()
        self.app.processEvents()
        cell = self.day_cell(window, self.current)
        if window.isActiveWindow():
            self.assertTrue(cell.hasFocus())
        QTest.keyClick(cell, Qt.Key.Key_Right)
        next_day = self.current + timedelta(days=1)
        next_cell = self.day_cell(window, next_day)
        if window.isActiveWindow():
            self.assertTrue(next_cell.hasFocus())
        QTest.keyClick(next_cell, Qt.Key.Key_Return)
        self.assertEqual(window.section, "통합 현황")  # Enter on a day opens the day popup (DASHBOARD-INTERACTIONS DI-01)
        self.assertTrue(window.day_popup.isVisible())
        self.assertEqual((window.day_popup.day, window.selected_day), (next_day, next_day))
        window.navigate("달력")
        self.assertFalse(window.day_popup.isVisible())
        self.assertTrue(self.day_cell(window, next_day).selected)

    def test_board_keeps_four_lanes_and_opens_same_task_with_mouse_and_keyboard(self):
        ident = self.store.add_manual("강의실 변경 결재 확인", self.current.isoformat())
        waiting = self.store.add_manual("물품 납품 요청")
        self.store.set_status(waiting, "기다리는 중")
        completed = self.store.add_manual("지난달에 완료한 업무")
        self.store._connection.execute("UPDATE tasks SET completed_at=? WHERE id=?", ("2026-07-01T12:00:00+00:00", completed))
        window = self.workspace()
        self.assertEqual(tuple(window._dashboard_board_rows), ("할 일", "하는 중", "기다리는 중", "끝남"))
        rows = window._dashboard_board_rows["할 일"]
        self.assertEqual(rows.item(0).data(Qt.ItemDataRole.UserRole), ident)
        self.assertEqual(rows.item(0).data(Qt.ItemDataRole.AccessibleTextRole), "강의실 변경 결재 확인")
        self.assertIn("8/6(목) · 오늘", rows.item(0).data(Qt.ItemDataRole.AccessibleDescriptionRole))
        self.assertEqual(window._dashboard_board_rows["끝남"].count(), 0)
        self.assertEqual(window._dashboard_board_rows["기다리는 중"].count(), 1)
        coords = rows.visualItemRect(rows.item(0)).center()
        with mock.patch("schedule_helper.qt_details.show_task", return_value=False) as opened:
            QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=coords)  # one click opens the detail
            self.assertEqual(window.task_selection, ident)
            self.assertEqual([call.args[2]["id"] for call in opened.call_args_list], [ident])
            QTest.keyClick(rows, Qt.Key.Key_Return)
            self.assertEqual([call.args[2]["id"] for call in opened.call_args_list], [ident, ident])

    def test_compact_header_wraps_larger_type_and_long_status(self):
        self.app.setStyleSheet(STYLE.replace("font-size:10pt", "font-size:14pt")
                              .replace("font-size:9pt", "font-size:14pt"))
        self.addCleanup(self.app.setStyleSheet, STYLE)
        window = self.workspace()
        window.backup_failure = "자동 백업을 완료하지 못했습니다. 설정에서 저장 위치를 확인하세요."
        window.refresh()
        self.app.processEvents()
        self.assertEqual((window.width(), window.height()), (1024, 768))
        self.assertIn(window.backup_failure, window.summary.text())
        self.assertGreaterEqual(window.summary.height(), window.summary.heightForWidth(window.summary.width()))
        self.assertEqual(sum(rows.isVisible() for rows in window._dashboard_board_rows.values()), 4)
