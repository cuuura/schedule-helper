import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication
    from schedule_helper.desktop import STYLE, Workspace
except ImportError:
    QApplication = None

from schedule_helper.desktop_store import DesktopStore

CTRL, ALT = frozenset({"Ctrl"}), frozenset({"Alt"})


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class KeyHintTests(TestCase):
    """Hold Ctrl / Alt / Ctrl+Alt: the controls on screen that such a key runs carry the key as a corner label."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.app.setStyleSheet(STYLE)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DesktopStore(Path(temp.name) / "work.sqlite3")
        self.addCleanup(self.store.close)
        patch = mock.patch("schedule_helper.desktop.today", return_value=date(2026, 12, 16))
        patch.start()
        self.addCleanup(patch.stop)
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.addCleanup(self.window.close)
        self.window.resize(1240, 800)
        self.window.show()
        self.app.processEvents()

    def labels(self, chord):
        return sorted(text for _, text in self.window.key_hints.layer.visible_hints(chord))

    def test_ctrl_labels_the_tabs_and_settings_but_not_quick_input(self):
        labels = self.labels(CTRL)
        self.assertEqual(labels, sorted([f"Ctrl+{n}" for n in range(1, 9)] + ["Ctrl+,"]))
        self.assertNotIn("Ctrl+Space", labels)

    def test_alt_labels_the_day_steps_only_on_the_day_list(self):
        self.window.navigate("통합 현황")
        self.assertEqual(self.labels(ALT), [])
        self.window.navigate("일자별 업무")
        self.app.processEvents()
        self.assertEqual(self.labels(ALT), ["Alt+←", "Alt+→"])
        self.assertEqual(self.labels(CTRL | ALT), [])

    def test_a_changed_key_moves_its_label_to_the_new_chord(self):
        self.store.set_setting("shortcut:tab.dashboard", "Alt+1")
        self.assertIn("Alt+1", self.labels(ALT))
        self.assertNotIn("Ctrl+1", self.labels(CTRL))

    def test_a_hidden_tab_gets_no_label(self):
        self.window.navigate("달력")
        self.window.navbar.set_hidden("학사 일정", True)
        self.app.processEvents()
        self.assertNotIn("Ctrl+8", self.labels(CTRL))

    def test_undo_button_is_labelled_while_offered(self):
        self.assertNotIn("Ctrl+Z", self.labels(CTRL))
        from PySide6.QtWidgets import QPushButton
        undo = QPushButton("변경 취소")
        self.window.statusBar().addPermanentWidget(undo)
        self.window.statusBar().show()
        self.window.task_undo_button = undo
        self.app.processEvents()
        self.assertIn("Ctrl+Z", self.labels(CTRL))

    def test_holding_shows_after_the_pause_and_release_or_another_key_hides(self):
        hints = self.window.key_hints
        held = {"value": Qt.KeyboardModifier.ControlModifier}
        hints.modifiers = lambda: held["value"]
        hints.watch(True)  # what activating the window does
        with mock.patch.object(type(hints), "_ours", return_value=True):
            self.app.sendEvent(self.window, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Control, Qt.KeyboardModifier.ControlModifier))
            self.assertFalse(hints.layer.isVisible())  # not yet: a quick Ctrl+C must not flash the labels
            hints._timer.timeout.emit()
            self.assertTrue(hints.layer.isVisible())
            self.assertEqual(hints.layer.chord, CTRL)
            held["value"] = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
            self.app.sendEvent(self.window, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Alt, held["value"]))
            self.assertFalse(hints.layer.isVisible())  # Ctrl+Alt: nothing on the window runs on it
            held["value"] = Qt.KeyboardModifier.ControlModifier
            self.app.sendEvent(self.window, QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Alt, held["value"]))
            hints._timer.timeout.emit()
            self.assertTrue(hints.layer.isVisible())
            self.app.sendEvent(self.window, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_2, held["value"]))
            self.assertFalse(hints.layer.isVisible())  # the chord became a shortcut: labels get out of the way
            held["value"] = Qt.KeyboardModifier.NoModifier
            self.app.sendEvent(self.window, QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Control, held["value"]))
            self.assertFalse(hints.layer.isVisible())

    def test_the_app_wide_key_watch_runs_only_while_the_window_is_active(self):
        hints = self.window.key_hints
        hints.watch(True)
        self.app.sendEvent(self.window, QEvent(QEvent.Type.WindowDeactivate))
        self.assertFalse(hints._watching)
        self.app.sendEvent(self.window, QEvent(QEvent.Type.WindowActivate))
        self.assertTrue(hints._watching)
        self.window.hide()
        self.assertFalse(hints._watching)

    def test_shift_in_the_chord_shows_nothing(self):
        from schedule_helper.qt_key_hints import held
        self.assertEqual(held(Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier), frozenset())
        self.assertEqual(held(Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier), CTRL | ALT)
