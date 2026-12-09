"""Python's cyclic garbage collector must never run in the middle of a Qt operation (CH-03).

Closed dialogs, helper QObjects and test fixtures sit in reference cycles (closures, signal lambdas, ``self`` kept by a
child). Their wrappers - and, for a widget Python owns, the C++ widget tree behind them - are freed only when the
collector gets to them. The collector starts whenever Python allocates, and an application-wide event filter, a
signal lambda or a style sheet repolish allocates in the middle of Qt loops that walk a snapshot of widgets
(``setStyleSheet``, ``setStyle``, a construction event). Deleting a widget there leaves the loop with a dangling
pointer: heap corruption (0xc0000374) or an access violation that shows up later, somewhere unrelated - the
application "suddenly closes".

So the automatic collector is switched off and a timer collects instead. A timer callback runs at the top of the
event loop, where no Qt loop is above it and a deleted widget is as harmless as after ``deleteLater``."""

from __future__ import annotations

import gc

from PySide6.QtCore import QObject, QTimer

COLLECT_INTERVAL_MS = 1500


class SafeCollector(QObject):
    def __init__(self, app) -> None:
        super().__init__(app)
        self._timer = QTimer(self)
        self._timer.setInterval(COLLECT_INTERVAL_MS)
        self._timer.timeout.connect(self.collect)
        self._timer.start()

    def collect(self) -> int:
        """One full collection, from the event loop (or from test code between operations), never from inside Qt.

        A modal dialog, a menu or a drag runs a nested event loop on top of the widget that started it; the timer still
        fires there, so the collection waits until that loop has ended (the next tick after it)."""
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication

        if QThread.currentThread().loopLevel() > 1 or QApplication.activeModalWidget() is not None                 or QApplication.activePopupWidget() is not None:
            return 0
        return gc.collect()


def install(app=None) -> SafeCollector | None:
    """Idempotent: turns the automatic collector off for this process and starts the event-loop collector."""
    from PySide6.QtWidgets import QApplication

    app = app or QApplication.instance()
    if app is None:
        return None
    collector = getattr(app, "_safe_collector", None)
    if collector is None:
        gc.disable()
        collector = SafeCollector(app)
        app._safe_collector = collector
    elif gc.isenabled():
        gc.disable()  # something switched it back on
    return collector
