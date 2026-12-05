"""Run snapshot I/O on an independent connection outside the GUI thread."""

from sqlite3 import DatabaseError
from threading import Thread

from PySide6.QtCore import QObject, Signal

from .desktop_store import DesktopStore
from .planning import PlanningStore


class BackupJob(QObject):
    completed = Signal(object, str)

    def start(self, source, action):
        def work():
            try:
                with DesktopStore(source, read_only=True) as store:
                    value = action(PlanningStore(store))
                error = ""
            except (ValueError, OSError, RuntimeError, DatabaseError) as failure:
                value, error = None, str(failure)
            try:
                self.completed.emit(value, error)
            except RuntimeError:
                pass

        Thread(target=work, name="ScheduleHelper backup", daemon=True).start()
