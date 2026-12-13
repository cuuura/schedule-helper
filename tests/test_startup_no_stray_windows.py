"""Starting the app shows no stray windows: building the main window must not flash widgets as their own windows.

A child widget that calls ``setVisible(True)`` before it has a parent becomes a top-level window for a moment. On
Windows that is a blank frame blinking behind the loading window (reported on RC78: "번쩍번쩍하고 뒤에 실행되는 창들").
"""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.qt_common import set_shown


class _ShownWindows(QObject):
    def __init__(self):
        super().__init__()
        self.shown = []

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            self.shown.append(f"{type(watched).__name__}#{watched.objectName()}")
        return False


class StartupStrayWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_building_the_workspace_shows_no_window(self):
        # the "Windows 로그인 시 실행" hint shows only when it is not allowed; the AI page's portable note only in a
        # portable (or relocated) frozen build, which a source run never is (found on tpl-win11 with a local build)
        for startup_allowed, portable in ((True, False), (False, False), (True, True)):
            with self.subTest(startup_allowed=startup_allowed, portable=portable), TemporaryDirectory() as directory, \
                    patch("schedule_helper.agent_registration.is_portable_build", lambda *a, **k: portable):
                store = DesktopStore(Path(directory) / "stray.db")
                watcher = _ShownWindows()
                self.app.installEventFilter(watcher)
                try:
                    with patch("sys.platform", "win32" if startup_allowed else "linux"):
                        window = Workspace(store)
                    window.clock.stop()
                finally:
                    self.app.removeEventFilter(watcher)
                self.assertEqual(watcher.shown, [], "widgets flashed as their own windows while the app started")
                window.close()
                window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                store.close()

    def test_set_shown_waits_for_the_parent(self):
        label = QLabel("hint")
        set_shown(label, True)
        self.assertFalse(label.isVisible(), "no parent yet: must not open as a window")
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        label.setParent(parent)
        parent.show()
        self.assertTrue(label.isVisible(), "appears with its parent")
        set_shown(label, False)
        self.assertFalse(label.isVisible())
        hidden = QLabel("hidden")
        set_shown(hidden, False)
        set_shown(hidden, True)  # an earlier explicit hide is undone before the parent exists
        self.assertFalse(hidden.isVisible())
        later = QWidget()
        self.addCleanup(later.deleteLater)
        hidden.setParent(later)
        later.show()
        self.assertTrue(hidden.isVisible())

if __name__ == "__main__":
    unittest.main()
