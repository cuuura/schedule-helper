"""QI-01..QI-11 (docs/qa/QUICK-INPUT-OPEN.md): opening Quick Input, its changeable global key and its first look."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QKeySequence
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QKeySequenceEdit, QPushButton, QSystemTrayIcon
except ModuleNotFoundError:
    QApplication = None

from schedule_helper.overlay_placement import OverlaySettings, ScreenInfo

S1 = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0, True)
CTRL_SPACE = (0x4002, 0x20)  # MOD_NOREPEAT | MOD_CONTROL, VK_SPACE
CTRL_ALT_SPACE = (0x4003, 0x20)
MULTILINE = "행정안전부 공문\n시행일 2026-12-20\n제출 기한 2026-12-31"


class FakeWin:
    """Stands in for user32 hot-key registration; every other call goes to the real library."""

    def __init__(self, real, busy=()):
        self.real, self.busy, self.registered, self.calls = real, set(busy), {}, []

    def RegisterHotKey(self, hwnd, ident, modifiers, key):
        self.calls.append(("register", ident, modifiers, key))
        if (modifiers, key) in self.busy or ident in self.registered:
            return 0
        self.registered[ident] = (modifiers, key)
        return 1

    def UnregisterHotKey(self, hwnd, ident):
        self.calls.append(("unregister", ident))
        return 1 if self.registered.pop(ident, None) else 0

    def __getattr__(self, name):
        return getattr(self.real, name)


class FakeScreen:
    def __init__(self, width, height):
        self.area = QRect(0, 0, width, height)

    def availableGeometry(self):
        return self.area


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class QuickInputOpenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["quick-input-open", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        from schedule_helper.desktop_store import DesktopStore
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "open.sqlite3")
        self.addCleanup(self.store.close)
        self.clipboard = self.app.clipboard()
        self.addCleanup(self.clipboard.clear)

    def start(self, busy=(), store=None):
        """A workspace with its panel; hot-key registration goes to a fake Win32 layer that refuses ``busy`` keys."""
        from schedule_helper.desktop import Workspace
        from schedule_helper.qt_overlay import OverlayController
        store = store or self.store
        window = Workspace(store)
        self.addCleanup(window.close)
        window.clock.stop()
        overlay = OverlayController(window.open_dashboard, window.open_input, window.complete, settings=store,
                                    screens=lambda: [S1])
        if overlay._windows is None:
            self.skipTest("global hot keys need Windows")
        self.addCleanup(overlay.close)
        fake = FakeWin(overlay._windows.win, busy)
        overlay._windows.win = fake
        window.attach_overlay(overlay)
        overlay.show()
        self.app.processEvents()
        return window, overlay, fake

    def park(self, window, text=MULTILINE):
        """Quick Input with a pasted source, left through "AI 연결 설정 열기"; returns the source id."""
        window.open_input()
        dialog = window.dialog
        self.assertTrue(dialog.add(text=text))
        source = dialog.source_id
        dialog.connection_requested.emit()
        self.assertFalse(dialog.isVisible())
        self.assertFalse(window.input_return.isHidden())
        return source

    def sources(self):
        return [record["id"] for record in self.store.sources(include_dismissed=True)]

    # QI-01 ----------------------------------------------------------------------------------------------------
    def test_qi01_every_path_reopens_the_parked_source_and_clears_the_banner(self):
        from schedule_helper.desktop import install_tray
        window, overlay, fake = self.start()
        tray = install_tray(window, self.app)
        self.addCleanup(tray.hide)
        quick_item = window.tray_quick_action
        paths = (("global key", lambda: overlay._hotkeys[0x245]()), ("masthead button", window.quick_button.click),
                 ("panel button", overlay._visit_quick), ("tray menu", quick_item.trigger))
        for name, open_quick in paths:
            source = self.park(window)
            open_quick()
            self.app.processEvents()
            dialog = window.dialog
            self.assertTrue(dialog.isVisible(), name)
            self.assertEqual(dialog.source_id, source, name)
            self.assertTrue(window.input_return.isHidden(), name)
            self.assertEqual(self.sources().count(source), 1, name)
            dialog.reject()
        self.assertEqual(len(self.sources()), len(paths))  # no blank source was ever created

    # QI-02 ----------------------------------------------------------------------------------------------------
    def test_qi02_an_empty_open_window_is_replaced_by_the_parked_source(self):
        from schedule_helper.qt_input import QuickInput
        window, _, _ = self.start()
        source = self.park(window)
        blank = window.dialog = QuickInput(self.store, window)
        blank.show()
        self.assertFalse(blank.has_work())
        window.input_return.click()
        self.app.processEvents()
        self.assertIsNot(window.dialog, blank)
        self.assertFalse(blank.isVisible())
        self.assertTrue(window.dialog.isVisible())
        self.assertEqual(window.dialog.source_id, source)
        self.assertTrue(window.input_return.isHidden())
        window.dialog.reject()

    # QI-03 ----------------------------------------------------------------------------------------------------
    def test_qi03_a_window_with_work_is_kept_and_the_banner_stays(self):
        from schedule_helper.qt_input import QuickInput
        window, _, _ = self.start()
        source = self.park(window)

        def kept(name, prepare, undo=lambda dialog: None):
            dialog = window.dialog = QuickInput(self.store, window)
            dialog.show()
            prepare(dialog)
            window.input_return.click()
            self.app.processEvents()
            self.assertIs(window.dialog, dialog, name)
            self.assertTrue(dialog.isVisible(), name)
            self.assertFalse(window.input_return.isHidden(), name)
            self.assertNotEqual(dialog.source_id, source, name)
            self.assertEqual(self.store.source(source)["state"], "pending", name)
            undo(dialog)
            dialog.reject()

        kept("typed text", lambda dialog: dialog.typed.setText("내일 회의"))
        kept("memo", lambda dialog: dialog.memo.setText("메모"))
        kept("another source", lambda dialog: dialog.add(text="다른 공문"))

        def analyzing(dialog):
            dialog.attempt = SimpleNamespace(source_id=None)

        kept("analysis in progress", analyzing, lambda dialog: setattr(dialog, "attempt", None))
        self.assertIn(source, self.sources())
        window.dialog = None
        window.input_return.click()  # nothing open now: the parked source comes back
        self.assertEqual(window.dialog.source_id, source)
        window.dialog.reject()

    # QI-04 ----------------------------------------------------------------------------------------------------
    def commit_quick(self, window, sequence):
        editor = window.preferences_panel._quick_shortcut
        editor.setKeySequence(QKeySequence(sequence))
        editor.editingFinished.emit()
        return editor

    def test_qi04_a_changed_key_is_registered_live_shown_and_undoable(self):
        from schedule_helper.desktop import install_tray
        window, overlay, fake = self.start()
        tray = install_tray(window, self.app)
        self.addCleanup(tray.hide)
        self.assertEqual(fake.registered[0x245], CTRL_SPACE)
        self.assertEqual(window.quick_hint.text(), "Ctrl+Space")
        self.assertIn("Ctrl+Space", window.quick_button.toolTip())
        self.assertIn("Ctrl+Space", window.tray_quick_action.text())
        fake.calls.clear()
        self.commit_quick(window, "Ctrl+Alt+Space")
        self.assertEqual(self.store.get_setting("overlay_quick_hotkey"), str(0x60020))
        self.assertEqual(fake.registered[0x245], CTRL_ALT_SPACE)
        quick_calls = [call for call in fake.calls if call[1] == 0x245]
        self.assertEqual(quick_calls[0], ("unregister", 0x245))  # the old key is released first
        self.assertEqual(quick_calls[1][0], "register")
        self.assertEqual(window.quick_hint.text(), "Ctrl+Alt+Space")
        self.assertIn("Ctrl+Alt+Space", window.quick_button.toolTip())
        self.assertEqual(window.tray_quick_action.text(), "빠른 입력\tCtrl+Alt+Space")
        self.assertEqual(window.settings_log.latest("general").label, "빠른 입력 단축키")
        self.assertTrue(window.settings_log.undo("general").ok)
        self.assertEqual(fake.registered[0x245], CTRL_SPACE)
        self.assertEqual(window.quick_hint.text(), "Ctrl+Space")
        self.assertEqual(window.tray_quick_action.text(), "빠른 입력\tCtrl+Space")
        self.assertEqual(OverlaySettings.read(self.store).quick_hotkey, 0x20020)

    def test_qi04_the_choice_survives_a_restart(self):
        window, overlay, fake = self.start()
        self.commit_quick(window, "Ctrl+Alt+Space")
        overlay.close()
        window.close()
        second, _, again = self.start()
        self.assertEqual(again.registered[0x245], CTRL_ALT_SPACE)
        self.assertEqual(second.quick_hint.text(), "Ctrl+Alt+Space")

    # QI-05 ----------------------------------------------------------------------------------------------------
    def test_qi05_bad_and_clashing_keys_are_refused_with_a_reason(self):
        window, overlay, fake = self.start()
        panel = window.preferences_panel
        error = lambda key: panel._errors[key][0]
        fake.calls.clear()
        for sequence in ("A", "Ctrl+"):
            self.commit_quick(window, sequence)
            self.assertFalse(error("quickHotkey").isHidden(), sequence)
            self.assertIn("Ctrl, Alt, Shift", error("quickHotkey").text(), sequence)
        self.commit_quick(window, "Ctrl+Alt+H")  # the panel hide key
        self.assertIn("패널 숨김 단축키", error("quickHotkey").text())
        panel._shortcut.setKeySequence(QKeySequence("Ctrl+Space"))  # and the other way round
        panel._shortcut.editingFinished.emit()
        self.assertFalse(error("hotkey").isHidden())
        self.assertIn("빠른 입력 단축키", error("hotkey").text())
        self.assertIsNone(self.store.get_setting("overlay_quick_hotkey"))
        self.assertIsNone(self.store.get_setting("overlay_hotkey"))
        self.assertEqual(fake.calls, [])
        self.assertEqual(fake.registered[0x245], CTRL_SPACE)
        self.assertEqual(window.settings_log.entries, ())

    def test_qi05_stored_values_are_checked_when_read(self):
        class Store(dict):
            def get_setting(self, key, default=None):
                return self.get(key, default)

        self.assertEqual(OverlaySettings.read(Store()).quick_hotkey, 0x20020)
        self.assertEqual(OverlaySettings.read(Store(overlay_quick_hotkey=str(0x60020))).quick_hotkey, 0x60020)
        for junk in ("x", "65", str(0x7FFFFF), "0"):
            self.assertEqual(OverlaySettings.read(Store(overlay_quick_hotkey=junk)).quick_hotkey, 0x20020, junk)
        same = OverlaySettings.read(Store(overlay_hotkey=str(0x60050), overlay_quick_hotkey=str(0x60050)))
        self.assertNotEqual(same.hotkey, same.quick_hotkey)

    # QI-06 ----------------------------------------------------------------------------------------------------
    def test_qi06_a_refused_key_still_works_in_the_app_and_is_flagged_until_a_free_key_is_chosen(self):
        window, overlay, fake = self.start(busy=[CTRL_SPACE])
        panel = window.preferences_panel
        self.assertNotIn(0x245, fake.registered)
        self.assertIsNotNone(overlay._quick_fallback)
        self.assertEqual(overlay._quick_fallback.key().toString(), "Ctrl+Space")
        self.assertTrue(window.quick_hint.property("failed"))
        self.assertEqual(window.quick_hint.text(), "Ctrl+Space")
        for tip in (window.quick_button.toolTip(), window.quick_hint.toolTip()):
            self.assertIn("다른 프로그램이 사용 중이라 업무 비서 창 안에서만 동작", tip)
        self.assertFalse(panel._quick_warning.isHidden())
        self.assertIn("다른 프로그램이 사용 중", panel._quick_warning.text())
        fake.busy.add(CTRL_ALT_SPACE)  # a key someone else owns is refused and nothing changes
        self.commit_quick(window, "Ctrl+Alt+Space")
        self.assertIn("사용 중", panel._errors["quickHotkey"][0].text())
        self.assertIsNone(self.store.get_setting("overlay_quick_hotkey"))
        self.assertTrue(window.quick_hint.property("failed"))
        fake.busy.discard(CTRL_ALT_SPACE)
        self.commit_quick(window, "Ctrl+Alt+Space")
        self.assertEqual(fake.registered[0x245], CTRL_ALT_SPACE)
        self.assertFalse(window.quick_hint.property("failed"))
        self.assertNotIn("업무 비서 창 안에서만", window.quick_button.toolTip())
        self.assertTrue(panel._quick_warning.isHidden())
        self.assertIsNone(overlay._quick_fallback)

    # QI-07 ----------------------------------------------------------------------------------------------------
    def test_qi07_first_focus_is_the_entry_and_multiline_text_becomes_the_source(self):
        from schedule_helper.qt_input import QuickInput
        dialog = QuickInput(self.store)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        self.assertIs(dialog.focusWidget(), dialog.typed)
        QTest.keyClicks(dialog.focusWidget(), "meeting")
        self.assertEqual(dialog.typed.text(), "meeting")
        dialog.typed.clear()
        self.clipboard.setText("한 줄 일정")
        QTest.keyClick(dialog.typed, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(dialog.typed.text(), "한 줄 일정")
        self.assertIsNone(dialog.source_id)
        dialog.typed.clear()
        self.clipboard.setText(MULTILINE)
        QTest.keyClick(dialog.typed, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(dialog.typed.text(), "")
        self.assertIsNotNone(dialog.source_id)
        self.assertEqual(self.store.source(dialog.source_id)["input"], MULTILINE)
        dialog.reject()

    # QI-08 ----------------------------------------------------------------------------------------------------
    def opened_in(self, width, height):
        from schedule_helper.qt_input import QuickInput
        patcher = patch.object(QuickInput, "screen", new=lambda self: FakeScreen(width, height), create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        dialog = QuickInput(self.store)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        self.app.processEvents()
        return dialog

    def test_qi08_the_empty_window_has_no_vertical_scrollbar_and_stays_inside_the_work_area(self):
        for width, height in ((1366, 728), (1920, 1040)):
            dialog = self.opened_in(width, height)
            self.assertEqual(dialog.scroll.verticalScrollBar().maximum(), 0, (width, height))
            frame = dialog.frameGeometry()
            self.assertTrue(frame.width() <= width and frame.height() <= height, (width, height, frame))
            dialog.close()

    def test_qi08_larger_text_still_opens_without_a_scrollbar_when_the_screen_allows(self):
        font = self.app.font()
        self.addCleanup(self.app.setFont, font)
        bigger = self.app.font()
        bigger.setPointSizeF(font.pointSizeF() * 1.35)
        self.app.setFont(bigger)
        dialog = self.opened_in(1920, 1040)
        self.assertEqual(dialog.scroll.verticalScrollBar().maximum(), 0)
        self.assertLessEqual(dialog.frameGeometry().height(), 1040)

    def test_qi08_a_small_work_area_shrinks_the_window_and_scrolls(self):
        dialog = self.opened_in(1024, 480)
        frame = dialog.frameGeometry()
        self.assertTrue(frame.width() <= 1024 and frame.height() <= 480, frame)
        self.assertGreater(dialog.scroll.verticalScrollBar().maximum(), 0)

    # QI-09 ----------------------------------------------------------------------------------------------------
    def test_qi09_the_chat_button_is_called_ai_chat_and_the_chat_panel_names_are_unchanged(self):
        from schedule_helper.qt_input import QuickInput
        dialog = QuickInput(self.store, open_chat=lambda: None)
        self.addCleanup(dialog.close)
        chat = dialog.findChild(QPushButton, "quick.chat")
        self.assertEqual(chat.text(), "AI 대화")
        self.assertEqual([b for b in dialog.findChildren(QPushButton) if "업무 대화" in b.text()], [])
        chat_source = (Path(__file__).resolve().parents[1] / "schedule_helper" / "qt_chat.py").read_text(encoding="utf-8")
        for name in ("업무 대화 입력", "공유 업무 대화 기록"):
            self.assertIn(name, chat_source)  # packaged_ui_smoke.ps1 finds the chat panel by these

    # QI-10 ----------------------------------------------------------------------------------------------------
    def test_qi10_the_tray_shows_the_key_and_a_single_click_opens_the_dashboard_once(self):
        from schedule_helper.desktop import install_tray
        window, _, _ = self.start()
        tray = install_tray(window, self.app)
        self.addCleanup(tray.hide)
        self.assertEqual(window.tray_quick_action.text(), "빠른 입력\tCtrl+Space")
        opened = []
        window.open_dashboard = lambda: (opened.append(1), window.showNormal())
        window.hide()
        tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
        self.assertEqual(len(opened), 1)
        self.assertTrue(window.isVisible())
        tray.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick)  # the second half of the same double click
        self.assertEqual(len(opened), 1)
        window.hide()
        tray.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick)  # a double click that was not preceded by a click
        self.assertEqual(len(opened), 2)
        tray.activated.emit(QSystemTrayIcon.ActivationReason.Context)
        self.assertEqual(len(opened), 2)

    # QI-11 ----------------------------------------------------------------------------------------------------
    def test_qi11_pressing_the_key_again_brings_the_window_forward_without_closing_it(self):
        window, overlay, _ = self.start()
        overlay._hotkeys[0x245]()
        dialog = window.dialog
        self.assertTrue(dialog.isVisible())
        window.lower()
        for _ in range(2):
            overlay._hotkeys[0x245]()
            self.assertIs(window.dialog, dialog)
            self.assertTrue(dialog.isVisible())
        dialog.reject()


if __name__ == "__main__":
    unittest.main()
