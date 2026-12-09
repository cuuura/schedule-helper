"""CH-01/CH-02: a timer or pipe refresh must never rebuild widgets underneath a menu, dialog or drag (docs/qa/CRASH-HUNT-2026-12-10.md)."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shiboken6
from PySide6.QtCore import QEvent, QPoint, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from schedule_helper.desktop import Workspace, apply_theme
from schedule_helper.desktop_store import DesktopStore


class RefreshUnderModalTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["crash-hunt", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "ch.sqlite3")
        self.addCleanup(self.store.close)
        for index in range(4):
            self.store.add_manual(f"업무 {index}", f"2026-12-{20 + index}")
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.addCleanup(self.window.close)
        self.window.show()
        self.window.navigate("업무 진행판")
        self.flush()

    def flush(self):
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()

    def rows(self):
        return next(rows for rows in self.window._dashboard_board_rows.values() if rows.count())

    def test_ch01_click_opens_detail_and_a_timer_refresh_does_not_delete_the_clicked_list(self):
        rows = self.rows()
        seen = {}

        def refresh_and_close():
            self.window.refresh()  # what the 30 s clock / the MCP refresh ping does
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            seen["valid_during"] = shiboken6.isValid(rows)
            seen["modal"] = QApplication.activeModalWidget()
            seen["modal"].reject()

        QTimer.singleShot(200, refresh_and_close)
        QTest.mouseClick(rows.viewport(), Qt.LeftButton, Qt.NoModifier, rows.visualItemRect(rows.item(0)).center())
        self.assertIsNotNone(seen.get("modal"))
        self.assertTrue(seen["valid_during"])
        self.assertTrue(shiboken6.isValid(rows))
        QTest.qWait(600)  # the deferred redraw runs once the dialog has ended
        self.flush()
        self.assertFalse(shiboken6.isValid(rows))
        self.assertTrue(any(shiboken6.isValid(r) and r.count() for r in self.window._dashboard_board_rows.values()))

    def test_ch01_context_menu_survives_a_refresh_while_it_is_open(self):
        rows = self.rows()
        seen = {}

        def refresh_and_close():
            self.window.refresh()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            seen["valid"] = shiboken6.isValid(rows)
            popup = QApplication.activePopupWidget()
            seen["popup"] = popup is not None
            if popup is not None:
                popup.close()

        QTimer.singleShot(200, refresh_and_close)
        rows.customContextMenuRequested.emit(rows.visualItemRect(rows.item(0)).center())
        self.assertTrue(seen.get("popup"))
        self.assertTrue(seen["valid"])

    def test_ch01_a_card_drag_blocks_the_redraw(self):
        from schedule_helper import qt_board

        rows = self.rows()
        qt_board._DRAGS_RUNNING[0] += 1
        try:
            self.window.refresh()
            self.flush()
            self.assertTrue(shiboken6.isValid(rows))
            self.assertTrue(self.window._refresh_retry.isActive())
        finally:
            qt_board._DRAGS_RUNNING[0] -= 1
        QTest.qWait(450)
        self.flush()
        self.assertFalse(shiboken6.isValid(rows))

    def test_ch01_refresh_called_from_inside_a_refresh_is_run_afterwards_not_nested(self):
        depth = []
        original = self.window._refresh_now

        def counting():
            depth.append(1)
            self.assertEqual(len(depth), 1)
            self.window.refresh()
            depth.pop()
            original()

        self.window._refresh_now = counting
        self.window.refresh()
        self.window._refresh_now = original
        QTest.qWait(50)

    def test_ch01_lane_drop_after_the_lane_was_deleted_is_ignored(self):
        from schedule_helper.qt_board import BoardLane

        moved = []
        lane = BoardLane("할 일")
        lane.moved = lambda *args: moved.append(args)
        QTimer.singleShot(0, lane, lambda: moved.append("x"))
        lane.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()
        self.assertEqual(moved, [])
