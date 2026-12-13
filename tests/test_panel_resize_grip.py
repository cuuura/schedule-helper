"""DI-12 (docs/qa/DEFERRED-IMPROVEMENTS.md): the panel's size handles draw a visible grip that darkens on hover."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtWidgets import QApplication
except ModuleNotFoundError:
    QApplication = None
else:
    from schedule_helper.qt_overlay import GRIP_BACKING, GRIP_HOVER, GRIP_REST, contrast_ratio, grip_hover, grip_rest

import test_panel_placement as base
import test_panel_settings_ui as ui

BODY_BACKGROUND = "#f3f6fa"  # QWidget#overlayBody
EDIT_FRAME = "#245c97"  # editing header and body border


class GripContrastTests(unittest.TestCase):
    @unittest.skipIf(QApplication is None, "PySide6 is not installed")
    def test_grip_contrast_is_at_least_4_5_to_1_on_both_editing_surfaces(self):
        for colour in (GRIP_REST, GRIP_HOVER):
            self.assertGreaterEqual(contrast_ratio(colour, GRIP_BACKING), 4.5, colour)
        # The white pill stays visible against the dark editing frame; the pill outline against the pale body.
        self.assertGreaterEqual(contrast_ratio(GRIP_BACKING, EDIT_FRAME), 4.5)
        self.assertGreaterEqual(contrast_ratio(GRIP_REST, BODY_BACKGROUND), 4.5)
        self.assertGreater(contrast_ratio(GRIP_HOVER, GRIP_BACKING), contrast_ratio(GRIP_REST, GRIP_BACKING))

    @unittest.skipIf(QApplication is None, "PySide6 is not installed")
    def test_contrast_formula_known_values(self):
        self.assertAlmostEqual(contrast_ratio("#000000", "#ffffff"), 21.0, places=1)
        self.assertAlmostEqual(contrast_ratio("#777777", "#777777"), 1.0, places=3)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class GripHoverTests(unittest.TestCase):
    setUpClass = base.PanelPlacementQtTests.setUpClass
    make = base.PanelPlacementQtTests.make

    def setUp(self):
        ui.PanelSettingsUiTests.setUp(self)

    def test_hover_darkens_the_grip_and_leaving_or_hiding_restores_it(self):
        overlay = self.make()
        overlay.show()
        overlay._toggle_edit()
        handle = overlay._handles["bw"]
        self.assertEqual(handle.grip_color(), grip_rest())
        before = handle.grab().toImage()
        QApplication.sendEvent(handle, QEnterEvent(QPointF(2, 2), QPointF(2, 2), QPointF(2, 2)))
        self.assertEqual(handle.grip_color(), grip_hover())
        self.assertNotEqual(handle.grab().toImage(), before)
        QApplication.sendEvent(handle, QEvent(QEvent.Type.Leave))
        self.assertEqual(handle.grip_color(), grip_rest())
        QApplication.sendEvent(handle, QEnterEvent(QPointF(2, 2), QPointF(2, 2), QPointF(2, 2)))
        overlay._toggle_edit()
        self.assertEqual(handle.grip_color(), grip_rest())

    def test_grip_is_painted_in_the_centre_of_every_handle_kind(self):
        overlay = self.make()
        overlay.show()
        overlay._toggle_edit()
        for key, handle in overlay._handles.items():
            if not handle.isVisible():
                continue
            image = handle.grab().toImage()
            colours = {image.pixelColor(x, y).name() for x in range(image.width()) for y in range(image.height())}
            self.assertIn(GRIP_REST, colours, key)
            self.assertIn(GRIP_BACKING, colours, key)


if __name__ == "__main__":
    unittest.main()