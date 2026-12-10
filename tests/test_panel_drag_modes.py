"""PP-12 / PP-13 (docs/qa/PANEL-PLACEMENT.md): dragging the panel in 자리 확보 (AppBar) and 가장자리로 비키기 modes.

Injected monitors; the Windows AppBar is replaced by a recorder so that the order of reserve and remove is visible.
The real work area is checked by windows_python/placement_smoke.py (phases "appbar-drag" and "edge-drag").
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
except ModuleNotFoundError:
    QApplication = None

import test_panel_placement as base
import test_panel_drag as drag_tests
from schedule_helper.overlay_placement import MonitorRef

S1, S2 = base.S1, base.S2


class FakeAppBar:
    """Records the shell calls in order. Reserving needs the header to be registered; remove forgets it."""

    callback = 0
    taskbar_created = 0

    def __init__(self, overlay, fail=None):
        self.overlay, self.calls, self.fail = overlay, [], fail
        self.registered = False
        self.strip = None

    def remove(self):
        if self.registered:
            self.calls.append(("remove", self.strip))
        self.registered, self.strip = False, None

    def forget(self):
        self.registered, self.strip = False, None

    def home(self, hwnd):
        self.calls.append(("home",))

    def reserve(self, hwnd, side, width):
        screen = self.overlay._target
        key = (screen.name, side)
        if self.fail is not None and self.fail(key):
            self.remove()
            return None
        if self.registered and self.strip != key:
            self.remove()  # the real class would only do this for another window; here the controller does it first
        if not self.registered:
            self.calls.append(("new", key))
        self.registered = True
        if self.strip != key:
            self.calls.append(("reserve", key, width))
        self.strip = key
        left, top, area_width, area_height = screen.geometry
        return (left if side == "left" else left + area_width - width, top, width, area_height)

    def place(self, hwnd, x, y, width, height):
        return True

    def names(self):
        return [call[0] for call in self.calls if call[0] != "home"]

    def keys(self):
        return [call[:2] for call in self.calls if call[0] != "home"]


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class ModeDragTests(unittest.TestCase):
    setUpClass = base.PanelPlacementQtTests.setUpClass
    make = base.PanelPlacementQtTests.make
    rect = staticmethod(base.PanelPlacementQtTests.rect)
    assert_inside = base.PanelPlacementQtTests.assert_inside
    action = base.PanelPlacementQtTests.action
    with_log = drag_tests.PanelDragTests.with_log

    def setUp(self):
        base.PanelPlacementQtTests.setUp(self)

    def open(self, mode, settings=None, fail=None):
        self.overlay = overlay = self.make({"overlay_placement": str(mode), **(settings or {})})
        self.bar = FakeAppBar(overlay, fail)
        if mode == 2:
            overlay._appbar = self.bar
        overlay.show()
        self.start = overlay._heading.mapToGlobal(overlay._heading.rect().center())
        return overlay

    def send(self, kind, point, widget=None):
        widget = widget or self.overlay._heading
        point = QPoint(*point)
        buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
        QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(widget.mapFromGlobal(point)), QPointF(point),
                                                   Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))

    def drag_to(self, target, *, release=True):
        """Press on the header, move in steps to the global point ``target``, release there."""
        self.send(QEvent.Type.MouseButtonPress, (self.start.x(), self.start.y()))
        for step in range(1, 5):
            self.send(QEvent.Type.MouseMove, (self.start.x() + (target[0] - self.start.x()) * step // 4,
                                              self.start.y() + (target[1] - self.start.y()) * step // 4))
        if release:
            self.send(QEvent.Type.MouseButtonRelease, target)

    def origin(self):
        return self.rect(self.overlay)[:2]

    def reserved(self):
        return self.bar.strip

    # PP-12 -----------------------------------------------------------------------------------------------
    def test_pp12_appbar_header_is_draggable_and_the_candidate_is_left_or_right_only(self):
        self.open(2)
        self.assertEqual(self.reserved(), (S1.name, "right"))
        self.assertTrue(self.overlay._drag_allowed())
        self.drag_to((200, 5), release=False)  # near the top edge, left half of screen 1
        drop = self.overlay._drag["drop"]
        self.assertEqual((drop[0], drop[1]), (S1, "top-left"))
        self.assertEqual(self.overlay._heading.text(), "화면 1 · 왼쪽 자리 확보")
        ghost = self.overlay._ghost
        self.assertTrue(ghost.isVisible())
        self.assertEqual(ghost.geometry().getRect(), (0, 0, 352, 1040))  # a full-height strip, never a top/bottom one
        self.assertTrue(ghost.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        self.assertTrue(ghost.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        self.assertEqual(self.reserved(), (S1.name, "right"))  # nothing changes before the drop
        self.send(QEvent.Type.MouseMove, (1800, 1030))  # bottom edge, right half
        self.assertEqual(self.overlay._drag["drop"][1], "bottom-right".replace("bottom", "top"))
        self.assertEqual(self.overlay._heading.text(), "화면 1 · 오른쪽 자리 확보")
        self.assertEqual(ghost.geometry().getRect(), (1568, 0, 352, 1040))
        self.send(QEvent.Type.MouseButtonRelease, (1800, 1030))
        self.assertFalse(ghost.isVisible())
        self.assertEqual(self.overlay._heading.text(), "업무 비서")

    def test_pp12_dropping_on_the_other_side_gives_the_old_strip_back_before_taking_the_new_one(self):
        self.open(2)
        self.bar.calls.clear()
        self.drag_to((100, 400))
        self.assertEqual(self.bar.keys(), [("remove", (S1.name, "right")), ("new", (S1.name, "left")),
                                           ("reserve", (S1.name, "left"))])
        self.assertEqual(self.reserved(), (S1.name, "left"))
        self.assertEqual(self.store.get_setting("overlay_anchor"), "top-left")
        self.assertEqual(self.store.get_setting("overlay_side"), "left")
        self.assertEqual(self.store.get_setting("overlay_monitor"), MonitorRef.of(S1).encode())

    def test_pp12_cross_screen_drop_reserves_on_the_new_screen_and_releases_the_old(self):
        self.open(2)
        self.bar.calls.clear()
        self.drag_to((-1800, 300))  # screen 2, left half
        self.assertEqual(self.bar.keys(), [("remove", (S1.name, "right")), ("new", (S2.name, "left")),
                                           ("reserve", (S2.name, "left"))])
        self.assertEqual(self.store.get_setting("overlay_monitor"), MonitorRef.of(S2).encode())
        self.assertEqual(self.overlay.target_screen().name, S2.name)
        self.assertEqual([call for call in self.bar.calls if call[0] in ("new", "reserve")].__len__(), 2)
        self.drag_to((-100, 300))  # and back to the right half of screen 2
        self.assertEqual(self.reserved(), (S2.name, "right"))
        self.assertEqual(self.bar.names().count("new"), self.bar.names().count("remove"))  # one reservation at a time

    def test_pp12_dropping_on_the_current_strip_changes_nothing(self):
        self.open(2)
        log = self.with_log()
        self.bar.calls.clear()
        self.drag_to((1700, 600))
        self.assertEqual(self.bar.keys(), [])
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertIsNone(log.latest("general"))
        self.assertEqual(self.reserved(), (S1.name, "right"))

    def test_pp12_escape_and_capture_loss_do_not_touch_the_reservation(self):
        for signal in ("esc", "capture"):
            self.open(2)
            self.bar.calls.clear()
            self.drag_to((-1800, 300), release=False)
            self.overlay.drag_signal = lambda value=signal: value
            self.overlay._poll_drag()
            self.assertIsNone(self.overlay._drag, signal)
            self.assertFalse(self.overlay._ghost.isVisible())
            self.send(QEvent.Type.MouseButtonRelease, (-1800, 300))  # a late release does nothing
            self.assertEqual(self.bar.keys(), [], signal)
            self.assertEqual(self.reserved(), (S1.name, "right"))
            self.assertIsNone(self.store.get_setting("overlay_anchor"))
            self.assertEqual(self.overlay._heading.text(), "업무 비서")
            self.overlay.close()

    def test_pp12_a_move_is_one_undoable_entry_and_undo_restores_screen_and_side(self):
        log = self.with_log() if False else None
        self.open(2)
        log = self.with_log()
        self.bar.calls.clear()
        self.drag_to((-1800, 300))
        self.assertEqual(log.latest("general").label, "패널 위치")
        self.assertEqual(self.reserved(), (S2.name, "left"))
        self.bar.calls.clear()
        self.assertTrue(log.undo("general").ok)
        self.assertEqual(self.reserved(), (S1.name, "right"))
        self.assertEqual(self.bar.keys(), [("remove", (S2.name, "left")), ("new", (S1.name, "right")),
                                           ("reserve", (S1.name, "right"))])
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertEqual(self.store.get_setting("overlay_monitor"), MonitorRef.of(S1).encode())  # undo goes back to screen 1
        self.assertIsNone(log.latest("general"))  # exactly one entry

    def test_pp12_a_refused_reservation_brings_the_original_strip_back(self):
        log = None
        self.open(2, fail=lambda key: key == (S2.name, "left"))
        log = self.with_log()
        self.bar.calls.clear()
        self.drag_to((-1800, 300))
        self.assertEqual(self.reserved(), (S1.name, "right"))
        self.assertEqual(self.bar.keys()[0], ("remove", (S1.name, "right")))
        self.assertEqual(self.bar.keys()[-2:], [("new", (S1.name, "right")), ("reserve", (S1.name, "right"))])
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertIsNone(self.store.get_setting("overlay_monitor"))
        self.assertIsNone(log.latest("general"))
        self.assertEqual(self.overlay._actual_placement, 2)
        self.assertEqual(self.overlay._preferences.side, "right")

    def test_pp12_a_refusal_before_anything_changes_keeps_the_strip(self):
        self.open(2)
        log = self.with_log()
        real = self.overlay.configure

        def refuse(requested):
            if requested.side == "left":
                raise ValueError("no")
            real(requested)
        self.overlay.configure = refuse
        self.bar.calls.clear()
        self.drag_to((100, 400))
        self.assertEqual(self.reserved(), (S1.name, "right"))
        self.assertEqual(self.bar.keys(), [])
        self.assertIsNone(log.latest("general"))

    def test_pp12_menus_route_through_the_same_commit_and_corners_map_to_their_side(self):
        self.open(2)
        log = self.with_log()
        self.bar.calls.clear()
        self.action(self.overlay, "overlay.menu.screen.2").trigger()
        self.assertEqual(self.reserved(), (S2.name, "right"))
        self.assertEqual(self.bar.keys(), [("remove", (S1.name, "right")), ("new", (S2.name, "right")),
                                           ("reserve", (S2.name, "right"))])
        self.action(self.overlay, "overlay.menu.corner.bottom-left").trigger()
        self.assertEqual(self.reserved(), (S2.name, "left"))
        self.action(self.overlay, "tray.position.corner.top-right", tray=True).trigger()
        self.assertEqual(self.reserved(), (S2.name, "right"))
        self.action(self.overlay, "tray.position.screen.1", tray=True).trigger()
        self.assertEqual(self.reserved(), (S1.name, "right"))
        self.assertEqual(self.bar.names().count("new"), self.bar.names().count("remove"))  # the first strip was removed too
        self.assertEqual(log.latest("general").label, "패널 위치")

    def test_pp12_switching_the_mode_away_releases_the_strip_and_closing_does_too(self):
        self.open(2)
        self.drag_to((100, 400))
        self.assertEqual(self.reserved(), (S1.name, "left"))
        from schedule_helper.overlay_placement import OverlaySettings
        self.overlay.configure(OverlaySettings(placement=0, anchor="top-left"))
        self.assertIsNone(self.reserved())
        self.assertFalse(self.bar.registered)
        self.overlay.configure(OverlaySettings(placement=2, anchor="top-left"))
        self.assertEqual(self.reserved(), (S1.name, "left"))
        self.overlay.close()
        self.assertFalse(self.bar.registered)
        self.assertEqual(self.bar.names().count("new"), self.bar.names().count("remove"))

    def test_pp12_hiding_during_a_drag_cancels_and_releases(self):
        self.open(2)
        self.drag_to((-1800, 300), release=False)
        self.overlay.hide()
        self.assertFalse(self.bar.registered)
        self.assertIsNone(self.overlay._drag)
        self.assertIsNone(self.store.get_setting("overlay_anchor"))

    def test_pp12_the_preview_panel_follows_the_cursor_inside_the_work_area(self):
        self.open(2)
        self.drag_to((-900, 500), release=False)
        self.assert_inside(self.overlay, S2.available)
        self.assertEqual(self.overlay._drag["screen"], S2)
        self.send(QEvent.Type.MouseButtonRelease, (-900, 500))

    # PP-13 -----------------------------------------------------------------------------------------------
    def test_pp13_edge_fold_default_is_unchanged(self):
        overlay = self.open(1)
        self.assertEqual(self.origin(), (1568, 16))
        self.assertEqual(overlay._actual_placement, 1)
        overlay.close()
        overlay = self.open(1, {"overlay_side": "left"})
        self.assertEqual(self.origin(), (16 - 16, 16))  # flush with the left edge
        self.assertEqual(overlay.header.x(), 0)

    def test_pp13_the_header_follows_the_cursor_vertically_and_sticks_to_the_nearer_side(self):
        self.open(1)
        self.drag_to((100, 300), release=False)  # left half
        self.assertEqual(self.origin()[0], 0)
        self.assertEqual(self.origin()[1], 16 + 300 - self.start.y())
        self.send(QEvent.Type.MouseMove, (1900, 300))  # right half
        self.assertEqual(self.origin()[0], 1920 - 352)
        self.send(QEvent.Type.MouseButtonRelease, (1900, 300))
        self.assertEqual(self.store.get_setting("overlay_anchor"), "top-right")
        self.assertEqual(self.store.get_setting("overlay_offset"), f"0,{16 + 300 - self.start.y()}")
        self.assertEqual(self.origin(), (1568, 16 + 300 - self.start.y()))

    def test_pp13_left_edge_and_a_bottom_anchor_for_a_low_drop_and_a_restart_keeps_them(self):
        self.open(1)
        self.drag_to((60, 1000))
        self.assertEqual(self.store.get_setting("overlay_anchor"), "bottom-left")
        self.assertEqual(self.store.get_setting("overlay_side"), "left")
        x, y = self.origin()
        self.assertEqual(x, 0)
        self.assert_inside(self.overlay, S1.available)
        offset = self.store.get_setting("overlay_offset")
        self.assertTrue(offset.startswith("0,"))
        again = self.make({"overlay_placement": "1"})
        again.show()
        # What is stored is the expanded panel: a restart puts it at the dropped place.
        self.assertEqual(self.rect(again)[:2], self.overlay._edge_rect.topLeft().toTuple())

    def test_pp13_dropping_on_the_other_screen_moves_the_panel_there(self):
        self.open(1)
        self.drag_to((-100, 500))
        self.assertEqual(self.store.get_setting("overlay_monitor"), MonitorRef.of(S2).encode())
        self.assertEqual(self.origin()[0], -352)
        self.assert_inside(self.overlay, S2.available)

    def test_pp13_dragging_is_only_possible_while_expanded_and_the_drop_leaves_the_panel_expanded(self):
        overlay = self.open(1)
        self.drag_to((100, 300), release=False)
        self.assertTrue(overlay.body.isVisible())  # the whole panel travels with the pointer
        self.assertFalse(overlay._edge_hidden)  # ... and that is not the hidden state: no arrow handle
        self.assertTrue(overlay._edge_handle is None or not overlay._edge_handle.isVisible())
        with unittest.mock.patch("schedule_helper.qt_overlay.QCursor.pos", lambda: QPoint(100, 300)):
            self.send(QEvent.Type.MouseButtonRelease, (100, 300))  # the pointer is on the dropped header
        self.assertTrue(overlay._edge_pinned)  # ... so it stays open
        self.assertTrue(overlay.header.isVisible() and overlay.body.isVisible())
        self.assertEqual(overlay.body.geometry().y(), overlay.header.geometry().bottom() + 1)

    def test_pp13_hide_and_expand_work_after_the_move(self):
        overlay = self.open(1)
        self.drag_to((100, 300))
        now = [__import__("time").monotonic()]
        overlay.clock = lambda: now[0]
        with unittest.mock.patch("schedule_helper.qt_overlay.QCursor.pos", lambda: self.cursor):
            self.cursor = QPoint(5000, 5000)
            overlay._poll_pointer()
            now[0] += 1
            overlay._poll_pointer()
            self.assertTrue(overlay.header.isVisible())
            self.assertTrue(overlay.body.isVisible())  # PV-01: expanded unless the pointer is over it
            top = overlay.header.y()
            self.cursor = overlay.body.frameGeometry().center()
            overlay._poll_pointer()
            self.assertFalse(overlay.body.isVisible())  # hidden: header and body both, the arrow handle stands at the edge
            self.assertFalse(overlay.header.isVisible())
            self.assertEqual(overlay._edge_handle.x(), 0)  # the dropped side
            self.assertEqual(overlay.header.y(), top)
            self.cursor = QPoint(5000, 5000)
            overlay._poll_pointer()
            now[0] += 1
            overlay._poll_pointer()
            self.assertTrue(overlay.body.isVisible())
            self.assertFalse(overlay._edge_handle.isVisible())
            self.assertEqual(overlay.body.geometry().x(), overlay.header.x())
            self.assertEqual(overlay.body.geometry().y(), overlay.header.geometry().bottom() + 1)

    def test_pp13_escape_and_capture_loss_put_the_tab_back(self):
        for signal in ("esc", "capture"):
            self.open(1)
            self.drag_to((100, 700), release=False)
            self.assertNotEqual(self.origin(), (1568, 16))
            self.overlay.drag_signal = lambda value=signal: value
            self.overlay._poll_drag()
            self.assertEqual(self.origin(), (1568, 16), signal)
            self.assertIsNone(self.store.get_setting("overlay_anchor"))
            self.assertIsNone(self.store.get_setting("overlay_offset"))
            self.send(QEvent.Type.MouseButtonRelease, (100, 700))
            self.assertFalse(self.overlay._editing)
            self.overlay.close()

    def test_pp13_a_move_is_one_undoable_entry(self):
        self.open(1)
        log = self.with_log()
        self.drag_to((100, 700))
        self.assertEqual(log.latest("general").label, "패널 위치")
        self.assertTrue(log.undo("general").ok)
        self.assertEqual(self.origin(), (1568, 16))
        self.assertIsNone(self.store.get_setting("overlay_offset"))
        self.assertIsNone(log.latest("general"))

    def test_pp13_menus_still_work_and_corners_choose_top_or_bottom_and_the_side(self):
        self.open(1)
        self.action(self.overlay, "overlay.menu.corner.bottom-left").trigger()
        self.assertEqual(self.origin()[0], 0)
        self.assert_inside(self.overlay, S1.available)
        self.assertGreater(self.origin()[1], 400)
        self.action(self.overlay, "overlay.menu.screen.2").trigger()
        self.assertEqual(self.overlay.target_screen().name, S2.name)
        self.assertEqual(self.origin()[0], -1920)
        self.action(self.overlay, "overlay.menu.position.reset").trigger()
        self.assertEqual(self.origin()[1], 16)


if __name__ == "__main__":
    unittest.main()
