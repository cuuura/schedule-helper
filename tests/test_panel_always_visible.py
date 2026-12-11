"""PV-01..PV-08 and EH-01..EH-12 (docs/qa/PANEL-ALWAYS-VISIBLE.md, docs/qa/PANEL-EDGE-HIDE.md): the panel body is shown by
default; 가장자리로 비키기 hides header and body under the pointer and leaves an arrow handle at the edge."""
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication, QWidget
except ModuleNotFoundError:
    QApplication = None

import test_panel_placement as base
from test_panel_drag_modes import FakeAppBar
from test_panel_settings_ui import FakeWindows
from schedule_helper.overlay_placement import PLACEMENTS, PLACEMENT_EFFECTS, OverlaySettings

S1, S2 = base.S1, base.S2
FAR = QPoint(5000, 5000)
EXPANDED = (True, True, False)  # header, body, arrow handle
HIDDEN = (False, False, True)


class RecordingWindows(FakeWindows):
    def __init__(self, foreground=4242):
        super().__init__(foreground)
        self.styled = []

    def style(self, hwnd, **kwargs):
        self.styled.append((hwnd, kwargs))


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class AlwaysVisiblePanelTests(unittest.TestCase):
    setUpClass = base.PanelPlacementQtTests.setUpClass
    make = base.PanelPlacementQtTests.make

    def setUp(self):
        base.PanelPlacementQtTests.setUp(self)
        self.now = 100.0
        self.pointer = FAR
        patcher = patch("schedule_helper.qt_overlay.QCursor.pos", lambda: self.pointer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open(self, mode, settings=None):
        overlay = self.make({"overlay_placement": str(mode), **(settings or {})})
        overlay.clock = lambda: self.now
        if mode == 2:
            overlay._appbar = FakeAppBar(overlay)
        overlay.show()
        return overlay

    def poll(self, overlay, pointer=None, seconds=0.0):
        self.now += seconds
        if pointer is not None:
            self.pointer = pointer
        overlay._poll_pointer()

    def shown(self, overlay):
        return overlay.header.isVisible(), overlay.body.isVisible()

    def state(self, overlay):
        handle = overlay._edge_handle
        return (*self.shown(overlay), handle is not None and handle.isVisible())

    @staticmethod
    def whole(overlay):
        return overlay.header.geometry().united(overlay.body.geometry())

    @staticmethod
    def on_handle(overlay):
        return overlay._edge_handle.geometry().center()

    def hide_under_pointer(self, overlay):
        self.poll(overlay, self.whole(overlay).center())
        self.assertEqual(self.state(overlay), HIDDEN)

    def click(self, widget):
        point = widget.rect().center()
        for kind, buttons in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                              (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
            QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(point), QPointF(widget.mapToGlobal(point)),
                                                       Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))

    def test_pv01_every_mode_starts_expanded_with_the_pointer_outside(self):
        for mode in (0, 1, 2):
            overlay = self.open(mode)
            self.poll(overlay, seconds=3)
            self.assertEqual(self.shown(overlay), (True, True), mode)
            overlay.close()

    # EH-01 / EH-02: hide under the pointer, the handle -----------------------------------------------------
    def test_eh01_the_pointer_on_header_or_body_hides_both_and_shows_the_handle_at_the_edge(self):
        cases = (({}, "right", 1900, "‹"),
                 ({"overlay_anchor": "top-left"}, "left", 0, "›"),
                 ({"overlay_anchor": "bottom-right", "overlay_offset": "0,24"}, "right", 1900, "‹"),
                 ({"overlay_anchor": "bottom-left", "overlay_offset": "0,300"}, "left", 0, "›"))
        for settings, side, handle_x, glyph in cases:
            for where in ("header", "body"):
                overlay = self.open(1, settings)
                expanded = self.whole(overlay)
                self.poll(overlay, FAR)
                self.assertEqual(self.state(overlay), EXPANDED)
                part = overlay.header if where == "header" else overlay.body
                self.poll(overlay, part.geometry().center())
                self.assertEqual(self.state(overlay), HIDDEN, (settings, where))
                handle = overlay._edge_handle
                height = 72
                self.assertEqual(handle.geometry().getRect(),
                                 (handle_x, expanded.y() + (expanded.height() - height) // 2, 20, height), settings)
                self.assertEqual(overlay._edge_rect, expanded)
                self.assertEqual(handle.glyph, glyph)
                self.assertEqual(handle.objectName(), "panel.edgeHandle")
                self.assertEqual((handle.accessibleName(), handle.toolTip()), ("패널 펼치기", "패널 펼치기"))
                self.assertTrue(S1.available[0] <= handle.x() and handle.geometry().right() < S1.available[0] + S1.available[2])
                self.assertEqual(handle.x() == 0, side == "left")
                overlay.close()

    def test_eh01_the_handle_stays_inside_the_work_area_and_on_the_panels_own_monitor(self):
        overlay = self.open(1)
        self.hide_under_pointer(overlay)
        overlay._edge_rect = QRect(1568, 1030, 352, 48)  # a panel pushed against the bottom: the centre would leave the area
        self.assertEqual(overlay._edge_handle_geometry().getRect(), (1900, 1040 - 72, 20, 72))
        overlay._edge_rect = QRect(1568, -20, 352, 48)
        self.assertEqual(overlay._edge_handle_geometry().y(), 0)
        overlay.close()
        self.cursor = QPoint(-100, 100)  # the panel opens on the left monitor, whose work area is its whole geometry
        other = self.open(1)
        self.hide_under_pointer(other)
        handle = other._edge_handle.geometry()
        self.assertEqual((handle.x(), handle.right() + 1), (-20, 0))  # flush with that monitor's right edge, not the primary's
        self.assertTrue(QRect(*S2.available).contains(handle))

    def test_eh01_the_handle_takes_the_mouse_but_never_the_activation_or_focus(self):
        overlay = self.open(1)
        windows = overlay._windows = RecordingWindows()
        self.hide_under_pointer(overlay)
        handle = overlay._edge_handle
        self.assertTrue(handle.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        flags = handle.windowFlags()
        for flag in (Qt.WindowType.Tool, Qt.WindowType.FramelessWindowHint, Qt.WindowType.WindowStaysOnTopHint,
                     Qt.WindowType.WindowDoesNotAcceptFocus):
            self.assertTrue(flags & flag, flag)
        self.assertFalse(flags & Qt.WindowType.WindowTransparentForInput)
        hwnd = overlay._handle_hwnd
        self.assertEqual(hwnd, int(handle.winId()))
        self.assertIn((hwnd, {"passive": True}), windows.styled)  # WS_EX_NOACTIVATE
        self.assertTrue(overlay._passive_window(hwnd))  # WM_MOUSEACTIVATE gets MA_NOACTIVATE, activation is given back
        self.assertEqual(windows.restored, [])  # showing it took nothing from the user's foreground window

    def test_eh01_the_header_window_stays_alive_while_hidden_for_hotkeys_and_the_message_path(self):
        overlay = self.open(1)
        hwnd = overlay._hotkey_window
        self.hide_under_pointer(overlay)
        self.assertEqual(overlay._hotkey_window, int(overlay.header.winId()), hwnd)  # hidden, not destroyed
        self.assertTrue(overlay._passive_window(hwnd))

    # EH-02: leaving expands (not pinned) -----------------------------------------------------------------------
    def test_eh02_leaving_rect_plus_margin_expands_after_the_delay_and_entering_hides_again(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        self.hide_under_pointer(overlay)
        # Near the old panel, or on the strip beside it: nothing flickers however long the pointer stays.
        for pointer in (overlay.header.geometry().center(), expanded.bottomLeft() + QPoint(-10, 10),
                        expanded.center() + QPoint(0, 80)):
            self.poll(overlay, pointer, seconds=5)
            self.assertEqual(self.state(overlay), HIDDEN, pointer)
        far = QPoint(expanded.x() - 200, expanded.center().y())
        self.poll(overlay, far)
        self.poll(overlay, far, seconds=0.1)
        self.assertEqual(self.state(overlay), HIDDEN)
        self.poll(overlay, far, seconds=0.5)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertEqual(self.whole(overlay), expanded)
        self.assertFalse(overlay._edge_pinned)  # auto-expand is not a pin
        self.poll(overlay, expanded.center(), seconds=0.1)  # coming back hides it again at once
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh02_a_pointer_that_leaves_only_for_a_moment_does_not_expand(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        self.hide_under_pointer(overlay)
        outside = QPoint(expanded.x() - 200, expanded.center().y())
        self.poll(overlay, outside, seconds=0.2)
        self.poll(overlay, expanded.center(), seconds=0.1)  # back inside: the timer restarts
        self.poll(overlay, outside, seconds=0.2)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh02_the_pointer_on_the_handle_never_counts_for_the_auto_expand(self):
        overlay = self.open(1)
        self.hide_under_pointer(overlay)
        handle = self.on_handle(overlay)
        # The handle lies inside rect + margin. Even where it would not (the rect says "away"), the pointer on it is no
        # "away": the left-timer stays off and only the rest on the handle expands it, and that one pins.
        with patch.object(overlay, "_near_edge_rect", return_value=False):
            self.poll(overlay, handle)
            self.poll(overlay, seconds=0.2)
            self.assertEqual(self.state(overlay), HIDDEN)
            self.assertIsNone(overlay._edge_left_at)
            self.poll(overlay, seconds=0.1)
            self.assertEqual(self.state(overlay), EXPANDED)
            self.assertTrue(overlay._edge_pinned)
        self.assertTrue(overlay._near_edge_rect(handle))  # in the real geometry the handle is inside rect + margin
        # Control: the same "away" verdict with the pointer off the handle expands (unpinned) after the delay.
        self.pointer = FAR
        again = self.open(1)
        self.hide_under_pointer(again)
        with patch.object(again, "_near_edge_rect", return_value=False):
            self.poll(again, QPoint(1700, 500))
            self.poll(again, seconds=0.5)
        self.assertEqual(self.state(again), EXPANDED)
        self.assertFalse(again._edge_pinned)

    # EH-03: expanding through the handle -----------------------------------------------------------------------
    def test_eh03_a_click_on_the_handle_expands_at_once_and_pins(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        self.hide_under_pointer(overlay)
        self.pointer = self.on_handle(overlay)
        self.click(overlay._edge_handle)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertEqual(self.whole(overlay), expanded)
        self.assertTrue(overlay._edge_pinned)
        for pointer in (expanded.center(), overlay.header.geometry().center()):  # pinned: the pointer may be on the panel
            self.poll(overlay, pointer, seconds=5)
            self.assertEqual(self.state(overlay), EXPANDED)

    def test_eh03_resting_on_the_handle_for_a_quarter_second_expands_and_pins_but_a_pass_does_not(self):
        overlay = self.open(1)
        self.hide_under_pointer(overlay)
        handle = self.on_handle(overlay)
        inside = QPoint(handle.x() - 100, handle.y())  # on the panel strip, off the handle
        self.poll(overlay, handle)
        self.poll(overlay, seconds=0.2)  # 0.2 s < 0.25 s
        self.assertEqual(self.state(overlay), HIDDEN)
        self.poll(overlay, inside, seconds=0.1)  # a pass: the rest starts over
        self.poll(overlay, handle)
        self.poll(overlay, seconds=0.2)
        self.assertEqual(self.state(overlay), HIDDEN)
        self.poll(overlay, seconds=0.1)  # 0.3 s on the handle
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertTrue(overlay._edge_pinned)
        self.poll(overlay, inside, seconds=5)  # pinned: stays with the pointer on the panel
        self.assertEqual(self.state(overlay), EXPANDED)

    # EH-04: pin release ---------------------------------------------------------------------------------------
    def test_eh04_a_pin_is_released_by_leaving_rect_plus_margin_and_then_entering_hides(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        self.hide_under_pointer(overlay)
        self.poll(overlay, self.on_handle(overlay))
        self.poll(overlay, seconds=0.5)  # pinned through the handle
        self.assertTrue(overlay._edge_pinned)
        edge = QPoint(expanded.x() - 20, expanded.center().y())  # outside the panel, inside the margin: still pinned
        self.poll(overlay, edge, seconds=1)
        self.assertTrue(overlay._edge_pinned)
        self.poll(overlay, QPoint(expanded.x() - 30, expanded.center().y()), seconds=0.0)  # outside rect + margin
        self.assertFalse(overlay._edge_pinned)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, expanded.center(), seconds=0.1)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh04_the_pin_holds_inside_the_margin_around_the_rect_and_goes_outside_it(self):
        overlay = self.open(1, {"overlay_anchor": "bottom-right", "overlay_offset": "0,300"})
        expanded = self.whole(overlay)
        overlay._set_edge_hidden(False, pinned=True)
        below = QPoint(expanded.center().x(), expanded.bottom() + 20)  # beside neither window but inside the margin
        self.poll(overlay, below)
        self.assertTrue(overlay._edge_pinned)
        self.poll(overlay, QPoint(expanded.center().x(), expanded.bottom() + 25))
        self.assertFalse(overlay._edge_pinned)

    # EH-05: what pins ------------------------------------------------------------------------------------------
    def test_eh05_show_with_the_pointer_already_on_the_panel_opens_pinned(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        overlay.hide()
        self.assertEqual(self.state(overlay), (False, False, False))
        self.pointer = expanded.center()  # the hotkey or the tray brings it up under the pointer
        overlay.show()
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertTrue(overlay._edge_pinned)
        self.poll(overlay, seconds=5)
        self.assertEqual(self.state(overlay), EXPANDED)
        overlay.hide()
        self.pointer = FAR
        overlay.show()
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertFalse(overlay._edge_pinned)
        self.poll(overlay, expanded.center())
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_pv04_a_reminder_in_edge_mode_finds_the_body_expanded(self):
        overlay = self.open(1)
        self.assertTrue(overlay.show_reminder("회의 준비", "10분 전", task_id=1))
        self.poll(overlay, seconds=3)
        self.assertEqual(self.shown(overlay), (True, True))
        self.assertTrue(overlay._alert.isVisible())

    def test_eh05_a_reminder_pins_the_expanded_panel_even_under_the_pointer(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        self.assertTrue(overlay.show_reminder("회의 준비", "10분 전", task_id=1))
        self.assertTrue(overlay._edge_pinned)
        self.poll(overlay, expanded.center(), seconds=3)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, FAR)
        self.assertFalse(overlay._edge_pinned)
        self.poll(overlay, expanded.center())
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh05_a_drop_pins_and_so_does_an_esc_cancel(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        start = overlay._heading.mapToGlobal(overlay._heading.rect().center())
        overlay._begin_drag(start)
        self.assertTrue(overlay.body.isVisible())  # the whole panel is dragged
        self.assertEqual(self.state(overlay)[2], False)
        drop = QPoint(100, 300)
        self.pointer = drop
        overlay._drag_to(drop)
        overlay._end_drag(commit=True)  # the pointer is on the dropped header
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertTrue(overlay._edge_pinned)
        self.assertEqual(overlay._edge_rect.x(), 0)
        self.poll(overlay, drop, seconds=5)
        self.assertEqual(self.state(overlay), EXPANDED)
        # Esc: the original place comes back expanded and pinned while the pointer is still on it.
        self.pointer = FAR
        overlay = self.open(1)  # the drop above is stored: this one opens at the new place
        start = overlay._heading.mapToGlobal(overlay._heading.rect().center())
        expanded, header = self.whole(overlay), overlay.header.geometry()
        overlay._begin_drag(start)
        for step in (QPoint(-100, 300), QPoint(-150, 120)):
            overlay._drag_to(start + step)
        self.assertNotEqual(overlay.header.geometry(), header)
        self.pointer = header.center()
        overlay._end_drag(commit=False)
        self.assertEqual(overlay.header.geometry(), header)
        self.assertEqual(overlay._edge_rect, expanded)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertTrue(overlay._edge_pinned)

    def test_eh05_cancelling_a_bottom_anchored_drag_far_from_the_panel_leaves_it_expanded_unpinned(self):
        overlay = self.open(1, {"overlay_anchor": "bottom-right", "overlay_offset": "0,511"})
        expanded = self.whole(overlay)
        header = overlay.header.geometry()
        overlay._begin_drag(header.center())
        for step in (QPoint(-900, 300), QPoint(-1000, 120)):
            self.pointer = header.center() + step
            overlay._drag_to(self.pointer)
        self.assertNotEqual(overlay.header.geometry(), header)
        overlay._end_drag(commit=False)  # Esc with the pointer far away from the panel
        self.assertEqual(overlay.header.geometry(), header)
        self.assertEqual(overlay._edge_rect, expanded)
        self.assertEqual(self.whole(overlay), expanded)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertFalse(overlay._edge_pinned)

    # EH-06: where there is no handle ---------------------------------------------------------------------------
    def test_eh06_no_handle_in_the_other_placements_or_in_an_appbar_fallback(self):
        for mode in (0, 2):
            overlay = self.open(mode)
            self.poll(overlay, self.whole(overlay).center(), seconds=5)
            self.assertEqual(self.shown(overlay), (True, True), mode)
            self.assertFalse(overlay._edge_hidden)
            self.assertTrue(overlay._edge_handle is None or not overlay._edge_handle.isVisible(), mode)
            overlay.close()
        fallback = self.make({"overlay_placement": "2"})
        fallback._appbar = FakeAppBar(fallback, fail=lambda key: True)  # the strip is refused: shown as a floating panel
        fallback.clock = lambda: self.now
        fallback.show()
        self.assertEqual(fallback._actual_placement, 0)
        self.poll(fallback, self.whole(fallback).center(), seconds=5)
        self.assertEqual(self.shown(fallback), (True, True))
        self.assertTrue(fallback._edge_handle is None or not fallback._edge_handle.isVisible())

    def test_eh06_switching_the_mode_away_takes_the_handle_and_the_state_with_it(self):
        overlay = self.open(1)
        self.hide_under_pointer(overlay)
        overlay.configure(replace(OverlaySettings.read(self.store), placement=0))
        self.assertFalse(overlay._edge_handle.isVisible())
        self.assertFalse(overlay._edge_hidden)
        self.assertEqual(self.shown(overlay), (True, True))

    def test_eh06_edit_mode_never_hides_and_has_no_handle_and_leaving_it_stays_open_under_the_pointer(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        self.hide_under_pointer(overlay)
        overlay._toggle_edit()  # from the hidden state: the panel comes back first
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertEqual(self.whole(overlay), expanded)
        self.poll(overlay, expanded.center(), seconds=5)
        self.assertEqual(self.state(overlay), EXPANDED)
        overlay._toggle_edit()
        self.poll(overlay, expanded.center(), seconds=0.1)
        self.assertEqual(self.state(overlay), EXPANDED)  # the pointer has not left since: still open
        self.poll(overlay, FAR)
        self.poll(overlay, expanded.center(), seconds=0.1)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh06_a_user_hide_takes_the_handle_and_a_new_show_starts_expanded(self):
        overlay = self.open(1)
        self.hide_under_pointer(overlay)
        overlay.hide()
        self.assertEqual(self.state(overlay), (False, False, False))
        self.assertFalse(overlay._edge_hidden)
        self.pointer = FAR
        overlay.show()
        self.assertEqual(self.state(overlay), EXPANDED)
        self.hide_under_pointer(overlay)
        handle = overlay._edge_handle
        overlay.close()  # shutdown
        self.assertFalse(handle.isVisible())
        self.assertIsNone(overlay._edge_handle)

    def test_eh06_a_workspace_window_over_the_panel_takes_the_handle_too(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        workspace = QWidget()
        self.addCleanup(workspace.close)
        workspace.setGeometry(expanded.x() - 300, expanded.y() + 40, 600, 300)  # covers the left part of the panel
        workspace.show()
        self.hide_under_pointer(overlay)
        windows = overlay._windows = FakeWindows()
        windows.foreground_widget = lambda: workspace
        overlay._workspace = workspace
        self.assertTrue(overlay._overlaps_workspace(False))  # judged on _edge_rect: the hidden header's frame is stale
        overlay.header.setGeometry(0, 0, 10, 10)  # a stale header frame does not change the verdict
        self.assertTrue(overlay._overlaps_workspace(False))
        self.poll(overlay)
        self.assertEqual(self.state(overlay), (False, False, False))
        workspace.move(0, 0)  # the workspace window leaves the panel's place
        self.poll(overlay)
        self.assertEqual(self.state(overlay), HIDDEN)
        overlay._workspace = None

    # EH-07: nothing wakes while hidden ------------------------------------------------------------------------
    def test_eh07_no_card_wakes_while_hidden(self):
        overlay = self.open(1)
        self.assertTrue(overlay._wake_allowed())
        self.hide_under_pointer(overlay)
        self.assertFalse(overlay._wake_allowed())
        self.poll(overlay, seconds=5)
        self.assertIsNone(overlay._wake)
        self.assertIsNone(overlay._wake_candidate)
        self.assertFalse(overlay._drag_allowed())  # nothing to grab either
        self.poll(overlay, self.on_handle(overlay))
        self.poll(overlay, seconds=1)  # expanded through the handle: cards wake again
        self.assertTrue(overlay._wake_allowed())

    def test_pv03_floating_mode_only_turns_translucent(self):
        overlay = self.open(0)
        self.poll(overlay, overlay.body.frameGeometry().center())
        self.assertEqual(self.shown(overlay), (True, True))
        self.assertTrue(overlay._hovered)
        self.poll(overlay, FAR)
        self.assertEqual(self.shown(overlay), (True, True))
        self.assertFalse(overlay._hovered)

    # EH-08: dragging ------------------------------------------------------------------------------------------
    def send(self, overlay, kind, point, buttons):
        widget = overlay._heading
        QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(widget.mapFromGlobal(point)), QPointF(point),
                                                   Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))

    def test_eh08_the_header_can_be_grabbed_only_while_expanded_and_the_drop_leaves_it_pinned(self):
        overlay = self.open(1, {"overlay_anchor": "bottom-right", "overlay_offset": "0,16"})
        self.hide_under_pointer(overlay)
        self.assertFalse(overlay._drag_allowed())
        self.pointer = self.on_handle(overlay)
        self.click(overlay._edge_handle)  # expand (pinned), then reach the header
        start = overlay._heading.mapToGlobal(overlay._heading.rect().center())
        self.poll(overlay, start, seconds=5)
        self.assertEqual(self.state(overlay), EXPANDED)
        press, move = QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove
        self.send(overlay, press, start, Qt.MouseButton.LeftButton)
        self.send(overlay, move, start + QPoint(-40, -30), Qt.MouseButton.LeftButton)
        self.assertIsNotNone(overlay._drag)
        self.assertFalse(overlay._edge_hidden)  # a drag is not the hidden state
        self.assertTrue(overlay.body.isVisible())
        self.assertFalse(overlay._edge_handle.isVisible())
        self.pointer = start + QPoint(-40, -30)
        self.send(overlay, QEvent.Type.MouseButtonRelease, self.pointer, Qt.MouseButton.NoButton)
        self.assertIsNone(overlay._drag)
        self.assertFalse(overlay._edge_hidden)

    def test_eh08_dragging_starts_where_the_header_is_for_a_bottom_anchor(self):
        overlay = self.open(1, {"overlay_anchor": "bottom-right", "overlay_offset": "0,16"})
        header = overlay.header.geometry()
        self.assertEqual(header.y(), self.whole(overlay).y())  # no tab drop to the bottom edge any more
        overlay._begin_drag(header.center())
        overlay._drag_to(header.center())
        self.assertEqual(overlay.header.geometry(), header)
        overlay._end_drag(commit=False)
        self.assertEqual(overlay.header.geometry(), header)
        self.assertEqual(self.shown(overlay), (True, True))

    def test_eh09_the_drop_then_hides_again_at_its_new_edge(self):
        overlay = self.open(1)
        start = overlay._heading.mapToGlobal(overlay._heading.rect().center())
        overlay._begin_drag(start)
        self.pointer = QPoint(100, 300)
        overlay._drag_to(self.pointer)
        overlay._end_drag(commit=True)
        self.poll(overlay, FAR)  # far away: stays expanded, the pin goes
        self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, overlay.body.geometry().center(), seconds=0.1)
        self.assertEqual(self.state(overlay), HIDDEN)
        self.assertEqual(overlay._edge_handle.x(), 0)
        self.assertEqual(overlay._edge_handle.glyph, "›")

    def test_eh10_the_description_and_the_names(self):
        self.assertEqual(PLACEMENTS, ("화면 위에 띄우기", "가장자리로 비키기", "자리 확보"))
        self.assertEqual(PLACEMENT_EFFECTS[1], "화면 가장자리에 붙여 둡니다. 마우스를 올리거나 평소 상태에 따라 화면 밖으로 숨고, "
                                               "가장자리의 화살표로 다시 펼칩니다.")

    def test_pv07_mode_names(self):
        self.assertEqual(PLACEMENTS, ("화면 위에 띄우기", "가장자리로 비키기", "자리 확보"))


if __name__ == "__main__":
    unittest.main()
