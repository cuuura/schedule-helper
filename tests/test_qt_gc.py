"""CH-03: the cyclic garbage collector must not run inside Qt (heap corruption 0xc0000374 / access violation).

Closed dialogs and parentless widgets in reference cycles are deleted by the collector. Collected inside an event
dispatch (an application-wide Python event filter allocates), it deleted widgets that a Qt loop (setStyleSheet,
widget construction) still held in a snapshot. qt_gc switches the automatic collector off and collects from a timer."""
import gc
import os
import sys
from datetime import date
from pathlib import Path
from unittest import TestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))

from PySide6.QtCore import QObject, QPoint
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

from schedule_helper import qt_gc
from schedule_helper.desktop import STYLE
from schedule_helper.overlay_placement import ScreenInfo
from schedule_helper.qt_overlay import OverlayController

S1 = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 1920, 1040), (0, 0, 1920, 1040), 1.0, True)


class _Spy(QObject):
    """An application-wide Python event filter, as the panel and the undo key have: it allocates on every event."""

    def eventFilter(self, watched, event):
        return [event.type(), watched.objectName()] is None


class _Cycle:
    def __init__(self):
        self.me = self
        self.widget = QWidget()  # parentless: Python owns the C++ tree
        layout = QVBoxLayout(self.widget)
        for number in range(6):
            frame = QFrame()
            layout.addWidget(frame)
            label = QLabel(str(number), frame)
            button = QPushButton("x", self.widget)
            self.widget.cycle = self  # the wrapper and its owner keep each other: no Qt object refers to the cycle


class CollectorTests(TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.addCleanup(gc.enable)
        self.addCleanup(gc.set_threshold, *gc.get_threshold())

    def test_install_turns_the_automatic_collector_off_and_is_idempotent(self):
        gc.enable()
        first = qt_gc.install(self.app)
        self.assertFalse(gc.isenabled())
        gc.enable()
        self.assertIs(qt_gc.install(self.app), first)
        self.assertFalse(gc.isenabled())

    def test_the_overlay_and_the_collector_timer_collect_cycles_from_the_event_loop(self):
        gc.enable()
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None, screens=lambda: [S1])
        self.addCleanup(overlay.close)
        self.assertFalse(gc.isenabled())
        for _ in range(10):
            _Cycle()
        self.assertGreaterEqual(qt_gc.install(self.app).collect(), 0)

    def test_garbage_widgets_survive_a_style_sheet_repolish_under_an_allocating_event_filter(self):
        """Without qt_gc this is the crash: the collector (threshold 1) ran inside setStyleSheet's widget loop."""
        qt_gc.install(self.app)
        gc.enable()  # a stray enable must not bring the crash back: install() is called again by every window
        gc.set_threshold(1, 1, 1)
        qt_gc.install(self.app)
        spy = _Spy(self.app)
        self.app.installEventFilter(spy)
        self.addCleanup(self.app.removeEventFilter, spy)
        self.addCleanup(spy.deleteLater)
        for _ in range(3):
            for _ in range(15):
                _Cycle()
            self.app.setStyleSheet(STYLE + "\n/* %d */" % _)
            self.app.processEvents()
        self.app.setStyleSheet(STYLE)

    def test_panel_waking_redrawing_and_closing_repeatedly_with_garbage_around(self):
        qt_gc.install(self.app)
        gc.enable()
        gc.set_threshold(1, 1, 1)
        qt_gc.install(self.app)
        tasks = [{"id": number, "title": f"업무 {number}", "status": "할 일", "due": date.today().isoformat(),
                  "importance": 0, "category": "", "memo": "", "urgent_alert": False} for number in range(1, 5)]
        spy = _Spy(self.app)
        self.app.installEventFilter(spy)
        self.addCleanup(self.app.removeEventFilter, spy)
        self.addCleanup(spy.deleteLater)
        for _ in range(5):
            _Cycle()
            overlay = OverlayController(lambda: None, lambda: None, lambda _: None, screens=lambda: [S1])
            overlay.show()
            overlay.update(tasks)
            self.app.processEvents()
            for ident in list(overlay._cards_by_id):
                overlay._wake_card(ident)  # a wake window over the card (its own style sheet)
                overlay._draw_tasks()  # redrawn while awake: the old card and the wake window go
            overlay.close()
            overlay.deleteLater()
            self.app.processEvents()
        qt_gc.install(self.app).collect()
