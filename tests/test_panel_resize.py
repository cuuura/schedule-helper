"""RS-01..RS-07 (docs/qa/PANEL-RESIZE.md): the always-on panel is resized by dragging its edges in 조작 모드.

Monitors are injected. Pointer presses go to the handle widgets as mouse events (the real pointer is checked by
windows_python/placement_smoke.py --edge-drag / resize phases).
"""
import json
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QApplication, QComboBox
except ModuleNotFoundError:
    QApplication = None

import test_panel_placement as base
import test_panel_settings_ui as ui
from test_panel_drag_modes import FakeAppBar
from schedule_helper.overlay_placement import (
    MAX_PANEL_WIDTH, MIN_BODY_HEIGHT, MIN_PANEL_WIDTH, OverlaySettings, clamp_size, decode_custom_sizes,
    encode_custom_sizes, panel_size,
)

S1, S2 = base.S1, base.S2
FAR = QPoint(5000, 5000)
DEFAULT_RECT = {  # x, y, width, height of the default 352 x (48 + 420) panel 16 px from each corner of S1
    "top-right": (1552, 16), "top-left": (16, 16), "bottom-right": (1552, 556), "bottom-left": (16, 556),
}


class SizeMathTests(unittest.TestCase):
    def test_custom_size_replaces_the_steps_on_that_monitor_and_is_clamped(self):
        settings = OverlaySettings(height_step="large", width_step="wide", custom_sizes=((S1.name, 400, 300),))
        area = (0, 0, 1920, 1040)
        self.assertEqual(panel_size(area, settings, S1.name), (400, 48, 300))
        self.assertEqual(panel_size(area, settings, S2.name), (480, 48, 700))  # another monitor keeps the steps
        self.assertEqual(panel_size(area, settings), (480, 48, 700))
        self.assertEqual(clamp_size(area, 5000, 5000), (MAX_PANEL_WIDTH, 1040 - 48 - 24))
        self.assertEqual(clamp_size(area, 1, 1), (MIN_PANEL_WIDTH, MIN_BODY_HEIGHT))
        self.assertEqual(clamp_size((0, 0, 420, 360), 640, 700), (420, 288))  # a small work area wins

    def test_storage_round_trip_and_garbage(self):
        sizes = ((S1.name, 400, 300), (S2.name, 300, 250))
        self.assertEqual(decode_custom_sizes(encode_custom_sizes(sizes)), tuple(sorted(sizes)))
        self.assertIsNone(encode_custom_sizes(()))
        for junk in (None, "", "x", "[]", '{"a": 1}', '{"a": [1]}', '{"a": [1, true]}', '{"a": [0, 5]}', '{"a": ["1", 2]}'):
            self.assertEqual(decode_custom_sizes(junk), (), junk)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class PanelResizeTests(unittest.TestCase):
    setUpClass = base.PanelPlacementQtTests.setUpClass
    make = base.PanelPlacementQtTests.make
    rect = staticmethod(base.PanelPlacementQtTests.rect)
    assert_inside = base.PanelPlacementQtTests.assert_inside
    build = ui.PanelSettingsUiTests.build
    field = staticmethod(ui.PanelSettingsUiTests.field)

    def setUp(self):
        ui.PanelSettingsUiTests.setUp(self)
        self.screens = [S1, S2]
        self.pointer = FAR
        patcher = patch("schedule_helper.qt_overlay.QCursor.pos", lambda: self.pointer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def edit(self, settings=None, mode=0):
        overlay = self.make({"overlay_placement": str(mode), **(settings or {})})
        if mode == 2:
            overlay._appbar = FakeAppBar(overlay)
        overlay.show()
        overlay._toggle_edit()
        return overlay

    @staticmethod
    def send(handle, kind, point, buttons=Qt.MouseButton.LeftButton):
        QApplication.sendEvent(handle, QMouseEvent(kind, QPointF(handle.mapFromGlobal(point)), QPointF(point),
                                                   Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))

    def drag(self, handle, dx, dy, *, release=True):
        start = handle.mapToGlobal(handle.rect().center())
        self.send(handle, QEvent.Type.MouseButtonPress, start)
        for step in (1, 2, 3):
            self.send(handle, QEvent.Type.MouseMove, start + QPoint(dx * step // 3, dy * step // 3))
        if release:
            self.let_go(handle, start + QPoint(dx, dy))
        return start + QPoint(dx, dy)

    def let_go(self, handle, point):
        self.send(handle, QEvent.Type.MouseButtonRelease, point, Qt.MouseButton.NoButton)

    def stored(self):
        return decode_custom_sizes(self.store.get_setting("overlay_custom_size"))

    # RS-01 ------------------------------------------------------------------------------------------------
    def test_rs01_handles_and_size_cursors_exist_only_in_the_operation_mode(self):
        overlay = self.make()
        overlay.show()
        self.assertFalse(any(handle.isVisible() for handle in overlay._handles.values()))
        overlay._toggle_edit()
        handles = overlay._handles  # a top-right panel: left edge, bottom edge, bottom-left corner
        self.assertTrue(handles["hw"].isVisible() and handles["bw"].isVisible())
        self.assertTrue(handles["bh"].isVisible() and handles["bc"].isVisible())
        self.assertFalse(handles["hh"].isVisible() or handles["hc"].isVisible())
        self.assertEqual(handles["bw"].cursor().shape(), Qt.CursorShape.SizeHorCursor)
        self.assertEqual(handles["bh"].cursor().shape(), Qt.CursorShape.SizeVerCursor)
        self.assertEqual(handles["bc"].cursor().shape(), Qt.CursorShape.SizeBDiagCursor)
        self.assertEqual(handles["bw"].accessibleName(), "패널 너비 크기 조절")
        overlay._toggle_edit()
        self.assertFalse(any(handle.isVisible() for handle in overlay._handles.values()))

    def test_rs01_a_press_outside_the_operation_mode_does_nothing(self):
        overlay = self.make()
        overlay.show()
        self.assertFalse(overlay._resize_begin(-1, 1))

    # RS-02 ------------------------------------------------------------------------------------------------
    def test_rs02_every_corner_resizes_by_its_inner_and_outer_edges_and_keeps_its_anchor_point(self):
        for anchor, (x, y) in DEFAULT_RECT.items():
            right, top = anchor.endswith("right"), anchor.startswith("top")
            self.store.set_setting("overlay_custom_size", None)
            overlay = self.edit({"overlay_anchor": anchor})
            self.assertEqual(self.rect(overlay), (x, y, 352, 468), anchor)
            outer = overlay._handles["bh" if top else "hh"]
            corner = overlay._handles["bc" if top else "hc"]
            width_handle = overlay._handles["bw"]
            # width: the pointer moves toward the screen's inside by 100 px
            self.drag(width_handle, -100 if right else 100, 0)
            left, ytop, width, height = self.rect(overlay)
            self.assertEqual((width, height), (452, 468), anchor)
            self.assertEqual(left + width if right else left, 1904 if right else 16, anchor)  # the anchor edge stays
            self.assertEqual(ytop, y, anchor)
            # height: the outer horizontal edge moves away from the anchor by 80 px
            outer = overlay._handles["bh" if top else "hh"]
            self.drag(outer, 0, 80 if top else -80)
            left, ytop, width, height = self.rect(overlay)
            self.assertEqual((width, height), (452, 548), anchor)
            self.assertEqual(ytop if top else ytop + height, 16 if top else 1024, anchor)
            # corner: both at once
            corner = overlay._handles["bc" if top else "hc"]
            self.drag(corner, (-20 if right else 20), (30 if top else -30))
            left, ytop, width, height = self.rect(overlay)
            self.assertEqual((width, height), (472, 578), anchor)
            self.assertEqual(left + width if right else left, 1904 if right else 16, anchor)
            self.assertEqual(ytop if top else ytop + height, 16 if top else 1024, anchor)
            self.assertEqual(self.store.get_setting("overlay_anchor") or "top-right", anchor)
            self.assertEqual(self.stored(), ((S1.name, 472, 530),), anchor)
            self.assert_inside(overlay, S1.available)
            overlay.close()

    def test_rs02_dragging_stops_at_the_limits_and_the_work_area(self):
        overlay = self.edit()
        handle = overlay._handles["bw"]
        self.drag(handle, -3000, 0)
        self.assertEqual(self.rect(overlay)[2], MAX_PANEL_WIDTH)
        self.drag(overlay._handles["bw"], 3000, 0)
        self.assertEqual(self.rect(overlay)[2], MIN_PANEL_WIDTH)
        self.drag(overlay._handles["bh"], 0, 5000)
        self.assertEqual(self.rect(overlay)[3], 1040 - 24)  # header + the work area less the 24 px reserve
        self.assert_inside(overlay, S1.available)
        self.drag(overlay._handles["bh"], 0, -5000)
        self.assertEqual(self.rect(overlay)[3], 48 + MIN_BODY_HEIGHT)

    def test_rs02_the_panel_follows_the_pointer_while_the_button_is_down_and_nothing_is_stored_until_release(self):
        overlay = self.edit()
        handle = overlay._handles["bw"]
        end = self.drag(handle, -100, 0, release=False)
        self.assertEqual(self.rect(overlay)[2], 452)
        self.assertEqual(overlay.header.width(), overlay.body.width())
        self.assertEqual(self.stored(), ())
        self.let_go(handle, end)
        self.assertEqual(self.stored(), ((S1.name, 452, 420),))

    def test_rs02_leaving_the_mode_in_the_middle_puts_the_stored_size_back(self):
        overlay = self.edit()
        self.drag(overlay._handles["bw"], -100, 0, release=False)
        overlay._toggle_edit()
        self.assertEqual(self.rect(overlay)[2:], (352, 468))
        self.assertEqual(self.stored(), ())

    # RS-03 ------------------------------------------------------------------------------------------------
    def test_rs03_the_size_survives_a_restart_and_belongs_to_its_monitor(self):
        first = self.edit()
        self.drag(first._handles["bw"], -100, 0)
        self.drag(first._handles["bh"], 0, 60)
        self.assertEqual(self.rect(first)[2:], (452, 528))
        first.close()
        again = self.make()
        again.show()
        self.assertEqual(self.rect(again)[2:], (452, 528))
        self.assertTrue(again.choose_screen(S2))  # another monitor: its own (step) size
        self.assertEqual(self.rect(again)[2:], (352, 468))
        again._toggle_edit()
        self.drag(again._handles["bw"], -50, 0)
        self.assertEqual(self.stored(), tuple(sorted(((S1.name, 452, 480), (S2.name, 402, 420)))))
        again._toggle_edit()
        self.assertTrue(again.choose_screen(S1))
        self.assertEqual(self.rect(again)[2:], (452, 528))

    def test_rs03_a_small_work_area_shrinks_a_remembered_size(self):
        self.screens = [ui.SMALL]
        overlay = self.make({"overlay_custom_size": json.dumps({ui.SMALL.name: [640, 700]})})
        overlay.show()
        self.assertEqual(self.rect(overlay)[2:], (420, 48 + 288))
        self.assert_inside(overlay, ui.SMALL.available)
        self.assertEqual(self.store.get_setting("overlay_custom_size"), json.dumps({ui.SMALL.name: [640, 700]}))

    # RS-04 ------------------------------------------------------------------------------------------------
    def test_rs04_settings_show_a_custom_size_a_step_takes_it_back_and_undo_restores_it(self):
        panel, overlay = self.build()
        overlay._toggle_edit()
        self.drag(overlay._handles["bw"], -100, 0)
        self.assertEqual(self.log.latest("general").label, "패널 크기")
        height, width = self.field(panel, "prefs.heightStep", QComboBox), self.field(panel, "prefs.widthStep", QComboBox)
        for combo in (height, width):
            self.assertEqual(combo.currentText(), "직접 지정")
            self.assertEqual(combo.currentData(), "custom")
        self.assertIn("직접 지정", panel.section_summary("panel"))
        height.setCurrentIndex(height.findData("normal"))
        self.assertEqual(overlay.body.height(), 520)
        self.assertEqual(self.rect(overlay)[2], 352)  # the width step, not the dragged width
        self.assertIsNone(self.store.get_setting("overlay_custom_size"))
        self.assertEqual(width.findData("custom"), -1)
        self.assertEqual(width.currentData(), "default")
        self.assertTrue(self.log.undo("general").ok)  # one undo brings the dragged size back
        self.assertEqual(self.rect(overlay)[2], 452)
        self.assertEqual(height.currentData(), "custom")
        self.assertTrue(self.log.undo("general").ok)  # and the next one removes it again
        self.assertIsNone(self.store.get_setting("overlay_custom_size"))
        self.assertEqual(self.rect(overlay)[2:], (352, 468))
        self.assertEqual(height.currentData(), "auto")

    def test_rs04_picking_the_step_that_is_already_stored_still_replaces_the_custom_size(self):
        panel, overlay = self.build()
        overlay._toggle_edit()
        self.drag(overlay._handles["bh"], 0, 80)
        height = self.field(panel, "prefs.heightStep", QComboBox)
        height.setCurrentIndex(height.findData("auto"))
        self.assertEqual(overlay.body.height(), 420)
        self.assertIsNone(self.store.get_setting("overlay_custom_size"))

    # RS-05 ------------------------------------------------------------------------------------------------
    def start_adjust(self, settings=None):
        return ui.PanelSettingsUiTests.start_adjust(self, settings)

    press = ui.PanelSettingsUiTests.press

    def test_rs05_shift_alt_arrows_resize_enter_confirms_and_esc_restores(self):
        panel, overlay = self.start_adjust()
        alt_shift = Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.AltModifier
        self.assertTrue(self.press(overlay, Qt.Key.Key_Right, alt_shift))
        self.assertTrue(self.press(overlay, Qt.Key.Key_Down, alt_shift))
        self.assertTrue(self.press(overlay, Qt.Key.Key_Down, alt_shift))
        self.assertEqual(self.rect(overlay)[2:], (362, 488))
        self.assert_inside(overlay, S1.available)
        self.assertTrue(self.press(overlay, Qt.Key.Key_Left, alt_shift))
        self.assertTrue(self.press(overlay, Qt.Key.Key_Up, alt_shift))
        self.assertEqual(self.rect(overlay)[2:], (352, 478))
        self.assertEqual(self.stored(), ())  # nothing is stored before Enter
        overlay._leave_edit(True)  # Esc
        self.assertEqual(self.rect(overlay)[2:], (352, 468))
        self.assertEqual(self.stored(), ())

    def test_rs05_enter_stores_the_size_with_the_position(self):
        panel, overlay = self.start_adjust()
        alt_shift = Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.AltModifier
        self.press(overlay, Qt.Key.Key_Left, alt_shift)
        self.press(overlay, Qt.Key.Key_Left, alt_shift)
        self.press(overlay, Qt.Key.Key_Return)
        self.assertEqual(self.stored(), ((S1.name, 332, 420),))
        self.assertEqual(self.rect(overlay)[2:], (332, 468))
        self.assertIsNone(overlay._adjust)

    def test_rs05_plain_and_shift_arrows_still_only_move(self):
        panel, overlay = self.start_adjust()
        before = self.rect(overlay)
        self.press(overlay, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        after = self.rect(overlay)
        self.assertEqual((after[0], after[2:]), (before[0] - 1, before[2:]))
        overlay._leave_edit(True)

    # RS-06 ------------------------------------------------------------------------------------------------
    def test_rs06_appbar_mode_resizes_the_width_only_and_the_reservation_follows(self):
        overlay = self.edit(mode=2)
        handles = overlay._handles
        self.assertTrue(handles["bw"].isVisible() and handles["hw"].isVisible())
        self.assertFalse(handles["bh"].isVisible() or handles["bc"].isVisible() or handles["hh"].isVisible())
        self.assertEqual(overlay._strip_width(S1), 352)
        end = self.drag(handles["bw"], -100, 0, release=False)
        self.assertTrue(overlay._ghost.isVisible())
        self.assertEqual(overlay._ghost.width(), 452)  # the strip a release would reserve
        with patch.object(overlay._appbar, "reserve", wraps=overlay._appbar.reserve) as reserve:
            self.let_go(handles["bw"], end)
        self.assertFalse(overlay._ghost.isVisible())
        self.assertEqual(self.stored(), ((S1.name, 452, 420),))
        self.assertEqual(overlay._strip_width(S1), 452)
        self.assertEqual(reserve.call_args.args[2], 452)  # what the native AppBar was asked to reserve
        self.assertEqual(overlay._appbar.strip, (S1.name, "right"))
        overlay.close()
        self.assertFalse(overlay._appbar.registered)  # leaving gives the work area back

    # RS-07 ------------------------------------------------------------------------------------------------
    def test_rs07_edge_mode_never_hides_while_resizing_and_hides_again_afterwards(self):
        now = [100.0]
        overlay = self.make({"overlay_placement": "1"})
        overlay.clock = lambda: now[0]
        overlay.show()
        overlay._toggle_edit()
        handle = overlay._handles["bw"]
        self.pointer = handle.mapToGlobal(handle.rect().center())
        overlay._poll_pointer()
        self.assertTrue(overlay.body.isVisible())
        end = self.drag(handle, -100, 0, release=False)
        self.pointer = overlay.body.frameGeometry().center()
        overlay._poll_pointer()
        self.assertTrue(overlay.body.isVisible())
        self.let_go(handle, end)
        self.assertEqual(self.rect(overlay)[2], 452)
        self.assertEqual(self.rect(overlay)[0], 1920 - 452)  # flush with the edge
        overlay._toggle_edit()
        self.assertTrue(overlay._edge_pinned)  # the pointer has not left the panel meanwhile: it stays open
        self.pointer = overlay.body.frameGeometry().center()
        overlay._poll_pointer()
        self.assertTrue(overlay.body.isVisible())
        self.pointer = FAR  # leaves for good: the pin goes, the next visit hides both windows (EH-01 again)
        overlay._poll_pointer()
        self.assertFalse(overlay._edge_pinned)
        self.pointer = overlay.body.frameGeometry().center()
        overlay._poll_pointer()
        self.assertEqual((overlay.header.isVisible(), overlay.body.isVisible()), (False, False))
        self.assertTrue(overlay._edge_handle.isVisible())

    def test_rs07_a_bottom_anchored_edge_panel_keeps_its_bottom_gap_after_a_resize(self):
        overlay = self.edit({"overlay_placement": "1", "overlay_anchor": "bottom-right", "overlay_offset": "0,16"})
        self.drag(overlay._handles["hh"], 0, -60)
        self.assertEqual(self.rect(overlay)[3], 528)
        self.assertEqual(self.rect(overlay)[1] + self.rect(overlay)[3], 1040 - 16)


if __name__ == "__main__":
    unittest.main()
