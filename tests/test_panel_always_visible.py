"""PV-01..PV-08 (docs/qa/PANEL-ALWAYS-VISIBLE.md): the panel body is shown by default and steps aside only under the pointer."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication
except ModuleNotFoundError:
    QApplication = None

import test_panel_placement as base
from test_panel_drag_modes import FakeAppBar
from schedule_helper.overlay_placement import PLACEMENTS

S1 = base.S1
FAR = QPoint(5000, 5000)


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

    @staticmethod
    def whole(overlay):
        return overlay.header.geometry().united(overlay.body.geometry())

    def test_pv01_every_mode_starts_expanded_with_the_pointer_outside(self):
        for mode in (0, 1, 2):
            overlay = self.open(mode)
            self.poll(overlay, seconds=3)
            self.assertEqual(self.shown(overlay), (True, True), mode)
            overlay.close()

    def test_pv02_edge_mode_folds_under_the_pointer_and_unfolds_after_leaving_with_margin_and_delay(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        self.poll(overlay, expanded.center())
        self.assertEqual(self.shown(overlay), (True, False))  # only the edge tab
        self.assertEqual(overlay.header.geometry().getRect(), (expanded.x(), expanded.y(), expanded.width(), 48))
        # On the tab, or just outside the old body: nothing flickers however long the pointer stays.
        for pointer in (overlay.header.geometry().center(), expanded.bottomLeft() + QPoint(-10, 10),
                        expanded.center() + QPoint(0, 80)):
            self.poll(overlay, pointer, seconds=5)
            self.assertEqual(self.shown(overlay), (True, False), pointer)
        # Outside the rectangle plus margin: still folded until the delay has passed.
        far = QPoint(expanded.x() - 200, expanded.center().y())
        self.poll(overlay, far)
        self.poll(overlay, far, seconds=0.1)
        self.assertEqual(self.shown(overlay), (True, False))
        self.poll(overlay, far, seconds=0.5)
        self.assertEqual(self.shown(overlay), (True, True))
        self.assertEqual(self.whole(overlay), expanded)
        # Coming back folds it again at once.
        self.poll(overlay, expanded.center(), seconds=0.1)
        self.assertEqual(self.shown(overlay), (True, False))

    def test_pv02_a_pointer_that_leaves_only_for_a_moment_does_not_unfold(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        self.poll(overlay, expanded.center())
        outside = QPoint(expanded.x() - 200, expanded.center().y())
        self.poll(overlay, outside, seconds=0.2)
        self.poll(overlay, expanded.center(), seconds=0.1)  # back inside: the timer restarts
        self.poll(overlay, outside, seconds=0.2)
        self.assertEqual(self.shown(overlay), (True, False))

    def test_pv02_the_tab_of_a_bottom_anchor_sits_at_the_edge_not_a_body_height_above(self):
        overlay = self.open(1, {"overlay_anchor": "bottom-right", "overlay_offset": "0,24"})
        expanded = self.whole(overlay)
        self.assertEqual(expanded.bottom() + 1, S1.available[1] + S1.available[3] - 24)
        self.poll(overlay, expanded.center())
        self.assertEqual(self.shown(overlay), (True, False))
        self.assertEqual(overlay.header.geometry().bottom() + 1, expanded.bottom() + 1)
        self.poll(overlay, FAR)
        self.poll(overlay, FAR, seconds=1)
        self.assertEqual(self.whole(overlay), expanded)

    def test_pv03_floating_mode_only_turns_translucent(self):
        overlay = self.open(0)
        self.poll(overlay, overlay.body.frameGeometry().center())
        self.assertEqual(self.shown(overlay), (True, True))
        self.assertTrue(overlay._hovered)
        self.poll(overlay, FAR)
        self.assertEqual(self.shown(overlay), (True, True))
        self.assertFalse(overlay._hovered)

    def test_pv04_a_reminder_in_edge_mode_finds_the_body_expanded(self):
        overlay = self.open(1)
        self.assertTrue(overlay.show_reminder("회의 준비", "10분 전", task_id=1))
        self.poll(overlay, seconds=3)
        self.assertEqual(self.shown(overlay), (True, True))
        self.assertTrue(overlay._alert.isVisible())

    def test_pv06_adjust_mode_never_folds_and_leaving_it_folds_again_under_the_pointer(self):
        overlay = self.open(1)
        expanded = self.whole(overlay)
        self.poll(overlay, expanded.center())
        self.assertEqual(self.shown(overlay), (True, False))
        overlay._toggle_edit()
        self.assertEqual(self.shown(overlay), (True, True))
        self.assertEqual(self.whole(overlay), expanded)
        self.poll(overlay, expanded.center(), seconds=5)
        self.assertEqual(self.shown(overlay), (True, True))
        overlay._toggle_edit()
        self.poll(overlay, expanded.center(), seconds=0.1)
        self.assertEqual(self.shown(overlay), (True, False))

    def test_pv06_cancelling_a_drag_of_a_folded_bottom_tab_puts_tab_and_panel_back(self):
        overlay = self.open(1, {"overlay_anchor": "bottom-right", "overlay_offset": "0,511"})
        expanded = self.whole(overlay)
        self.poll(overlay, expanded.center())
        tab = overlay.header.geometry()
        self.assertEqual(self.shown(overlay), (True, False))
        overlay._begin_drag(tab.center())
        for step in (QPoint(-100, 300), QPoint(-150, 120)):
            self.pointer = QPoint(tab.center().x() + step.x(), tab.center().y() + step.y())
            overlay._drag_to(self.pointer)
        self.assertNotEqual(overlay.header.geometry(), tab)
        overlay._end_drag(commit=False)  # Esc: the pointer is far away from the panel now
        self.assertEqual(overlay.header.geometry(), tab)  # the folded tab is exactly where it was
        self.assertEqual(overlay._edge_rect, expanded)
        self.assertFalse(overlay.body.isVisible())
        # With the pointer away the panel then unfolds, as it would without any drag: the expanded panel is back too.
        self.poll(overlay, seconds=0.0)
        self.poll(overlay, seconds=1.0)
        self.assertEqual(self.whole(overlay), expanded)

    def test_pv06_hovering_the_header_of_a_bottom_anchor_folds_it_and_the_tab_can_be_grabbed(self):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        overlay = self.open(1, {"overlay_anchor": "bottom-right", "overlay_offset": "0,16"})
        expanded_header = overlay.header.geometry()
        self.poll(overlay, expanded_header.center())  # hover the expanded header
        self.assertEqual(self.shown(overlay), (True, False))
        tab = overlay.header.geometry()
        self.assertGreater(tab.y(), expanded_header.y())  # the tab dropped to the edge, away from where the pointer was

        def send(kind, point, buttons):
            widget = overlay._heading
            QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(widget.mapFromGlobal(point)), QPointF(point),
                                                       Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))

        start = overlay._heading.mapToGlobal(overlay._heading.rect().center())
        self.pointer = start
        self.poll(overlay, start)
        self.assertEqual(self.shown(overlay), (True, False))  # still folded under the pointer
        send(QEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton)
        send(QEvent.Type.MouseMove, start + QPoint(-40, -30), Qt.MouseButton.LeftButton)
        self.assertIsNotNone(overlay._drag)
        send(QEvent.Type.MouseButtonRelease, start + QPoint(-40, -30), Qt.MouseButton.NoButton)

    def test_pv06_dragging_a_folded_bottom_tab_starts_where_the_tab_is(self):
        overlay = self.open(1, {"overlay_anchor": "bottom-right", "overlay_offset": "0,16"})
        self.poll(overlay, self.whole(overlay).center())
        tab = overlay.header.geometry()
        overlay._begin_drag(tab.center())
        overlay._drag_to(tab.center())
        self.assertEqual(overlay.header.geometry(), tab)
        overlay._end_drag(commit=False)
        self.assertEqual(overlay.header.geometry(), tab)

    def test_pv07_mode_names(self):
        self.assertEqual(PLACEMENTS, ("화면 위에 띄우기", "가장자리로 비키기", "자리 확보"))


if __name__ == "__main__":
    unittest.main()
