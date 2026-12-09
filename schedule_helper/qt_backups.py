"""Run snapshot I/O on an independent connection outside the GUI thread."""

from sqlite3 import DatabaseError
from threading import Thread, current_thread

from PySide6.QtCore import QObject, Signal

from .desktop_store import DesktopStore
from .display_text import korean_error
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
                value, error = None, korean_error(failure)
            except Exception:  # always report exactly once so the shared backup guard is released
                value, error = None, "백업 또는 복원을 마치지 못했습니다. 다시 시도하세요."
            try:
                self.completed.emit(value, error)
            except RuntimeError:
                pass

        self._thread = Thread(target=work, name="ScheduleHelper backup", daemon=True)
        self._thread.start()

    def wait(self, timeout=None):
        """Block until the worker thread has closed its connection (it then reports through ``completed``)."""
        thread = getattr(self, "_thread", None)
        if thread is not None and thread is not current_thread():
            thread.join(timeout)
