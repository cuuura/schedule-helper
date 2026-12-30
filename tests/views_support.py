"""Shared harness for tests/test_views_fixes.py, test_views_calendar.py and test_views_boards.py (VW-01..VW-17).

Written before the fixes. The clock is injected (`desktop.today`, `desktop.datetime`,
`display_text._override`), so nothing depends on the real date.
"""
import os
import re
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QFont, QFontMetrics, QTextLayout
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel
    from schedule_helper import desktop, display_text
    from schedule_helper.desktop import STYLE, Workspace
    from schedule_helper.qt_board import CalendarDay
except ImportError:
    QApplication = None

from schedule_helper import operations
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import decorate_tasks, read_workday_calendar
from schedule_helper.planning import PlanningStore

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 7, 10, 0, tzinfo=KST)


def _lab(colour):
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    x = (0.4124 * linear[0] + 0.3576 * linear[1] + 0.1805 * linear[2]) / 0.95047
    y = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    z = (0.0193 * linear[0] + 0.1192 * linear[1] + 0.9505 * linear[2]) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def delta_e(first, second):
    return sum((a - b) ** 2 for a, b in zip(_lab(first), _lab(second))) ** 0.5


def plain(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text)).strip()


class Base(TestCase):
    moment = NOW

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DesktopStore(Path(temp.name) / "work.sqlite3")
        self.addCleanup(self.store.close)
        self.plan = PlanningStore(self.store)
        self.clock = self.moment
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch("schedule_helper.desktop.today", lambda: self.clock.astimezone(KST).date()))
        # 반복 업무는 planning.today() 기준으로 미리 만들어지므로 그 시계도 고정한다(실제 날짜가 지나면 시험이 깨졌다).
        stack.enter_context(mock.patch("schedule_helper.planning.today", lambda: self.clock.astimezone(KST).date()))
        outer = self

        class FakeDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return outer.clock.astimezone(tz) if tz else outer.clock.replace(tzinfo=None)
        stack.enter_context(mock.patch("schedule_helper.desktop.datetime", FakeDateTime))
        stack.enter_context(mock.patch.object(display_text, "_override", lambda: outer.clock.astimezone(KST).date()))

    def add(self, title, due, time=None):
        ident = self.store.add_manual(title, due)
        if time:
            with self.store._write() as db:
                db.execute("UPDATE task_plan SET due_time=? WHERE task_id=?", (time, ident))
        return ident

    def decorated(self):
        return {t["id"]: t for t in decorate_tasks(self.store.tasks(), read_workday_calendar(self.store), self.clock)}


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class QtBase(Base):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        from schedule_helper.qt_gc import install
        install(self.app)  # CH-03: no automatic collection inside Qt; collect between tests
        self.addCleanup(install(self.app).collect)
        self.app.setStyleSheet(STYLE)

    def workspace(self, width=1280, height=860):
        window = Workspace(self.store)
        window.setObjectName("viewsFixesWindow")
        window.clock.stop()
        self.addCleanup(window.close)
        window.resize(width, height)
        window.show()
        window.activateWindow()
        self.app.processEvents()
        return window

    @staticmethod
    def cells(window):
        found = {}
        for position in range(window.grid.count()):
            cell = window.grid.itemAt(position).widget()
            if isinstance(cell, CalendarDay):
                found[cell.day] = cell
        return found

    @staticmethod
    def lane(window, state):
        rows = window._dashboard_board_rows[state]
        return [(rows.item(i).data(Qt.ItemDataRole.UserRole), rows.item(i).text().replace("\n", " || ")) for i in range(rows.count())]

    @staticmethod
    def rows(window):
        return [window.entries.item(i) for i in range(window.entries.count())]

    @staticmethod
    def row_text(item):
        return item.text().replace("\n", " || ")
