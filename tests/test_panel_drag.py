"""PP-07 / PP-08 (docs/qa/PANEL-PLACEMENT.md): dragging the always-on panel by its header, with injected monitors.

Coordinates, snapping, commit and cancel are checked here. Foreground window and IME composition are native checks
(windows_python/placement_smoke.py, phase "drag", and the device checklist).
"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
except ModuleNotFoundError:
    QApplication = None

import test_panel_placement as base
from schedule_helper.overlay_placement import MonitorRef, ScreenInfo

S1, S2 = base.S1, base.S2


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class PanelDragTests(unittest.TestCase):
    # The helpers of the placement tests, without inheriting (and re-running) its test cases.
    setUpClass = base.PanelPlacementQtTests.setUpClass
    make = base.PanelPlacementQtTests.make
    rect = staticmethod(base.PanelPlacementQtTests.rect)
    assert_inside = base.PanelPlacementQtTests.assert_inside
    action = base.PanelPlacementQtTests.action

    def setUp(self):
        base.PanelPlacementQtTests.setUp(self)
        self.overlay = self.make()
        self.overlay.show()
        self.start = self.overlay._heading.mapToGlobal(self.overlay._heading.rect().center())

    def send(self, kind, delta, widget=None):
        widget = widget or self.overlay._heading
        point = self.start + QPoint(*delta)
        buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
        QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(widget.mapFromGlobal(point)), QPointF(point),
                                                   Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))

    def drag(self, delta, *, release=True, via=None):
        self.send(QEvent.Type.MouseButtonPress, (0, 0), via)
        for step in range(1, 5):
            self.send(QEvent.Type.MouseMove, (delta[0] * step // 4, delta[1] * step // 4), via)
        if release:
            self.send(QEvent.Type.MouseButtonRelease, delta, via)

    def origin(self):
        return self.rect(self.overlay)[:2]

    def with_log(self):
        from schedule_helper.qt_preferences import PreferencesPanel
        from schedule_helper.settings_changes import SettingsChangeLog
        log = SettingsChangeLog()
        panel = PreferencesPanel(self.store, lambda: None, overlay=lambda: self.overlay, ordinary_workspace=True, log=log)
        self.addCleanup(panel.close)
        self.overlay.set_placement_committer(panel.commit_placement)
        return log

    # PP-07 -----------------------------------------------------------------------------------------------
    def test_pp07_five_pixels_is_still_a_click_that_toggles_the_operation_mode(self):
        self.drag((-5, 0))
        self.assertTrue(self.overlay._editing)
        self.assertIsNone(self.overlay._drag)
        self.assertEqual(self.origin(), (1552, 16))
        self.assertIsNone(self.store.get_setting("overlay_offset"))
        self.overlay._leave_edit(False)

    def test_pp07_six_pixels_is_a_drag_not_a_click(self):
        self.drag((-6, 0), release=False)
        self.assertIsNotNone(self.overlay._drag)
        self.send(QEvent.Type.MouseButtonRelease, (-6, 0))
        self.assertFalse(self.overlay._editing)
        self.assertEqual(self.origin(), (1546, 16))
        self.assertEqual(self.store.get_setting("overlay_offset"), "22,16")

    def test_pp07_the_bare_header_toggles_on_a_click_and_moves_when_dragged(self):
        header = self.overlay.header
        self.send(QEvent.Type.MouseButtonPress, (0, 0), header)
        self.send(QEvent.Type.MouseButtonRelease, (0, 0), header)
        self.assertTrue(self.overlay._editing)
        self.overlay._leave_edit(False)
        self.drag((-100, 40), via=header)
        self.assertEqual(self.origin(), (1452, 56))
        self.assertFalse(self.overlay._editing)

    def test_pp07_nothing_is_saved_until_the_button_is_released(self):
        self.drag((-600, 300), release=False)
        self.assertNotEqual(self.origin(), (1552, 16))
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertIsNone(self.store.get_setting("overlay_offset"))
        self.send(QEvent.Type.MouseButtonRelease, (-600, 300))
        self.assertEqual(self.store.get_setting("overlay_anchor"), "bottom-right")

    def test_pp07_header_and_body_stay_glued_at_every_step(self):
        self.send(QEvent.Type.MouseButtonPress, (0, 0))
        for step in range(1, 9):
            self.send(QEvent.Type.MouseMove, (-37 * step, 21 * step))
            header, body = self.overlay.header.geometry(), self.overlay.body.geometry()
            self.assertEqual((header.x(), header.bottom() + 1, header.width()), (body.x(), body.y(), body.width()), step)
            self.assertEqual((header.x(), header.y()), (1552 - 37 * step, 16 + 21 * step))
        self.send(QEvent.Type.MouseButtonRelease, (-37 * 8, 21 * 8))

    def test_pp07_dropping_near_the_bottom_left_stores_that_corner_and_the_gaps(self):
        self.drag((-1512, 484))  # panel to (40, 500); the work area ends at 1040, so 72 px remain below
        self.assertEqual(self.origin(), (40, 500))
        self.assertEqual(self.store.get_setting("overlay_anchor"), "bottom-left")
        self.assertEqual(self.store.get_setting("overlay_side"), "left")
        self.assertEqual(self.store.get_setting("overlay_offset"), "40,72")
        self.assertEqual(self.store.get_setting("overlay_monitor"), MonitorRef.of(S1).encode())
        self.assertTrue(self.action(self.overlay, "overlay.menu.corner.bottom-left").isChecked())
        again = self.make()  # a restart gives the same spot
        again.show()
        self.assertEqual(self.rect(again)[:2], (40, 500))

    def test_pp07_escape_and_capture_loss_restore_the_original_without_saving(self):
        for signal in ("esc", "capture"):
            self.drag((-600, 300), release=False)
            self.assertNotEqual(self.origin(), (1552, 16))
            self.overlay.drag_signal = lambda value=signal: value
            self.overlay._poll_drag()
            self.assertIsNone(self.overlay._drag, signal)
            self.assertEqual(self.origin(), (1552, 16), signal)
            self.assertEqual(self.overlay._heading.text(), "업무 비서")
            self.send(QEvent.Type.MouseButtonRelease, (-600, 300))  # a late release neither commits nor toggles
            self.assertEqual(self.origin(), (1552, 16))
            self.assertFalse(self.overlay._editing)
            self.assertIsNone(self.store.get_setting("overlay_anchor"))
            self.overlay.drag_signal = lambda: None

    def test_pp07_a_second_mouse_button_cancels_the_drag(self):
        self.drag((-600, 300), release=False)
        buttons = Qt.MouseButton.LeftButton | Qt.MouseButton.RightButton
        QApplication.sendEvent(self.overlay.header, QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(5, 5), QPointF(self.start), Qt.MouseButton.RightButton, buttons,
            Qt.KeyboardModifier.NoModifier))
        self.assertIsNone(self.overlay._drag)
        self.assertEqual(self.origin(), (1552, 16))
        self.assertIsNone(self.store.get_setting("overlay_offset"))

    def test_pp07_a_drag_is_one_undoable_settings_entry(self):
        log = self.with_log()
        self.drag((-1512, 484))
        self.assertEqual(log.latest("general").label, "패널 위치")
        self.assertEqual(self.origin(), (40, 500))
        self.assertTrue(log.undo("general").ok)
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertIsNone(self.store.get_setting("overlay_offset"))
        self.assertEqual(self.origin(), (1552, 16))
        self.assertIsNone(log.latest("general"))  # there was exactly one entry

    def test_pp07_a_failing_live_configure_puts_the_panel_back(self):
        log = self.with_log()
        real = self.overlay.configure

        def refuse(requested):
            if requested.anchor == "bottom-left":
                raise ValueError("Windows 작업 영역을 확보하지 못했습니다.")
            real(requested)

        with patch.object(self.overlay, "configure", refuse):
            self.drag((-1512, 484))
        self.assertEqual(self.origin(), (1552, 16))
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertIsNone(log.latest("general"))

    def test_pp07_edge_fold_mode_keeps_the_click_only_header_until_m4(self):
        self.overlay.hide()
        overlay = self.make({"overlay_placement": "1"})
        overlay.show()
        start = overlay._heading.mapToGlobal(overlay._heading.rect().center())
        for kind, delta in ((QEvent.Type.MouseButtonPress, 0), (QEvent.Type.MouseMove, -50)):
            point = start + QPoint(delta, 0)
            QApplication.sendEvent(overlay._heading, QMouseEvent(
                kind, QPointF(overlay._heading.mapFromGlobal(point)), QPointF(point), Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.assertIsNone(overlay._drag)

    def test_pp07_the_header_describes_that_it_can_be_dragged_and_names_the_menu_alternative(self):
        fresh = self.make()  # shown overlays replace the button's text with status messages (e.g. hotkey failure)
        for widget in (self.overlay.header, fresh._heading):
            text = widget.accessibleDescription()
            self.assertIn("끌어", text)
            self.assertIn("≡", text)
            self.assertIn("패널 위치", text)
        self.assertTrue(self.overlay._count.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))

    # PP-08 -----------------------------------------------------------------------------------------------
    def test_pp08_the_drop_target_is_written_in_the_header_while_dragging(self):
        self.drag((-1500, 480), release=False)
        self.assertEqual(self.overlay._heading.text(), "화면 1 · 왼쪽 아래")
        self.send(QEvent.Type.MouseMove, (-2000, 0))
        self.assertEqual(self.overlay._heading.text(), "화면 2 · 오른쪽 위")
        self.send(QEvent.Type.MouseButtonRelease, (-2000, 0))
        self.assertEqual(self.overlay._heading.text(), "업무 비서")

    def test_pp08_an_edge_within_12px_takes_the_16px_margin_and_beyond_12px_stays_free(self):
        self.drag((-20, -3))  # y 16 -> 13: 13 px from the top edge is free
        self.assertEqual(self.origin(), (1532, 13))
        self.drag((-20, -1))  # y 13 -> 12: exactly 12 px from the edge, so it takes the 16 px margin
        self.assertEqual(self.origin(), (1512, 16))
        self.drag((46, 0))  # x 1558: 10 px from the right edge (1568) -> margin 16
        self.assertEqual(self.origin(), (1552, 16))
        self.drag((-45, 0))
        self.drag((48, 0))  # x 1555: 13 px from the right edge stays where it is
        self.assertEqual(self.origin(), (1555, 16))

    def test_pp08_free_drops_away_from_the_edges_keep_their_exact_gaps(self):
        self.drag((-700, 100))
        self.assertEqual(self.origin(), (852, 116))
        self.assertEqual(self.store.get_setting("overlay_offset"), "716,116")

    def test_pp08_a_dragged_corner_equals_the_menu_corner(self):
        self.drag((10, 560))  # past the bottom-right corner: clamped, then stuck to the margin
        dragged = self.origin()
        self.assertEqual(dragged, (1552, 556))
        self.assertEqual(self.store.get_setting("overlay_anchor"), "bottom-right")
        self.assertIsNone(self.store.get_setting("overlay_offset"))  # 16,16 is the default gap, as for the menu
        self.action(self.overlay, "overlay.menu.corner.top-left").trigger()
        self.action(self.overlay, "overlay.menu.corner.bottom-right").trigger()
        self.assertEqual(self.origin(), dragged)
        self.assertIsNone(self.store.get_setting("overlay_offset"))
        self.drag((-1600, -560))
        self.assertEqual((self.origin(), self.store.get_setting("overlay_anchor")), ((16, 16), "top-left"))
        self.assertIsNone(self.store.get_setting("overlay_offset"))

    def test_pp08_dropping_on_the_other_screen_stores_that_monitor_and_stays_inside_its_work_area(self):
        self.drag((-2000, 0))
        self.assertEqual(self.store.get_setting("overlay_monitor"), MonitorRef.of(S2).encode())
        self.assertEqual(self.store.get_setting("overlay_anchor"), "top-right")
        self.assertEqual(self.origin(), (-448, 16))
        self.assert_inside(self.overlay, S2.available)
        self.drag((-5000, 3000))  # far outside every screen: the nearest one, clamped into its work area
        self.assert_inside(self.overlay, S2.available)
        self.assertEqual(self.origin(), (-1904, 596))  # clamped, then the 16 px margin of the bottom-left corner
        self.assertEqual(self.store.get_setting("overlay_anchor"), "bottom-left")
        self.assertIsNone(self.store.get_setting("overlay_offset"))

    def test_pp08_the_size_is_recomputed_for_the_screen_the_panel_lands_on(self):
        small = ScreenInfo("\\\\.\\DISPLAY2", (-300, 0, 300, 300), (-300, 0, 300, 300), 1.5, False)
        self.screens = [S1, small]
        self.overlay.refresh_screens()
        self.send(QEvent.Type.MouseButtonPress, (0, 0))
        self.send(QEvent.Type.MouseMove, (-1900, 0))
        self.assertEqual((self.overlay.header.width(), self.overlay.body.width()), (300, 300))
        self.assertLessEqual(self.rect(self.overlay)[3], 300)
        self.assert_inside(self.overlay, small.available)
        self.send(QEvent.Type.MouseMove, (0, 0))
        self.assertEqual((self.overlay.header.width(), self.overlay.body.width()), (352, 352))
        self.send(QEvent.Type.MouseButtonRelease, (0, 0))


class NoGlobalHookGuard(unittest.TestCase):
    """Institution PCs (Q52): a global keyboard or mouse hook looks like a keylogger. Esc during a drag is polled."""

    def test_no_windows_hook_is_installed_anywhere_in_the_product_code(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / "schedule_helper"
        forbidden = ("SetWindowsHookEx", "WH_KEYBOARD_LL", "WH_MOUSE_LL", "WH_KEYBOARD", "WH_MOUSE", "UnhookWindowsHookEx")
        for path in root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for word in forbidden:
                self.assertNotIn(word, text, f"{path.name} uses {word}")


if __name__ == "__main__":
    unittest.main()
