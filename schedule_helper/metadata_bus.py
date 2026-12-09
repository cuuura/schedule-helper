"""A process-wide signal for "the user's 업무 구분 or 습관 list changed" (settings page, AI app, restore).

Forms that stay open while the settings change (the 빠른 입력 popup) listen to it so their 업무 구분 choices and habit-filled
fields follow the new rules instead of registering with stale ones (ES-08, ES-09).  Qt-only, no database access."""
import sqlite3

from PySide6.QtCore import QObject, Signal, Slot


class _Bus(QObject):
    changed = Signal()


bus = _Bus()


def notify() -> None:
    bus.changed.emit()


class _Follower(QObject):
    def __init__(self, owner: QObject, callback):
        super().__init__(owner)  # destroyed with the form, which also disconnects it from the bus
        self._callback = callback
        bus.changed.connect(self._run)

    @Slot()
    def _run(self) -> None:
        try:
            self._callback()
        except (sqlite3.Error, RuntimeError):  # a form that outlived its closed database / deleted widgets: nothing to follow
            pass


def follow(owner: QObject, callback) -> QObject:
    """Call ``callback()`` whenever the 업무 구분 or 습관 list changes, for as long as ``owner`` lives."""
    return _Follower(owner, callback)
