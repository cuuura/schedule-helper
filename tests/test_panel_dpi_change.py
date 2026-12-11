"""PANEL-DPI-CHANGE (docs/qa/PANEL-DPI-CHANGE.md): a live scale or resolution change re-places the always-on panel."""
import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QObject, QPoint, Signal
    from PySide6.QtWidgets import QApplication
except ModuleNotFoundError:
    QApplication = None

from schedule_helper.overlay_placement import ScreenInfo

NAME = "\\\\.\\DISPLAY1"
AT_125 = ScreenInfo(NAME, (0, 0, 1536, 1152), (0, 0, 1536, 1152 - 32), 1.25, True)
AT_150 = ScreenInfo(NAME, (0, 0, 1280, 960), (0, 0, 1280, 960 - 27), 1.5, True)

if QApplication is not None:
    class FakeScreen(QObject):
        """A monitor that appears after the panel was built (screenAdded)."""
        logicalDotsPerInchChanged = Signal(float)
        physicalDotsPerInchChanged = Signal(float)
        geometryChanged = Signal(object)
        availableGeometryChanged = Signal(object)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class PanelDpiChangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_overlay import OverlayController
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "dpi.db")
        self.addCleanup(self.store.close)
        self.screens = [AT_125]
        self.overlay = OverlayController(lambda: None, lambda: None, lambda _: None, settings=self.store,
                                         screens=lambda: list(self.screens))
        self.overlay.cursor_pos = lambda: QPoint(10, 10)
        self.addCleanup(self.overlay.close)
        self.overlay.show()

    def pump(self):
        for _ in range(3):
            self.app.processEvents()
            time.sleep(0.005)

    def rects(self):
        return self.overlay.header.geometry(), self.overlay.body.geometry()

    def assert_joined_inside(self, area):
        header, body = self.rects()
        self.assertEqual(header.bottom() + 1, body.top(), "gap or overlap between header and body")
        self.assertEqual((header.x(), header.width()), (body.x(), body.width()))
        united = header.united(body)
        left, top, width, height = area
        self.assertTrue(left <= united.x() and top <= united.y() and united.right() < left + width
                        and united.bottom() < top + height, f"{united} outside {area}")

    def make_stale(self):
        """What the device showed: the old scale's physical size applied again (440 instead of 352)."""
        header, body = self.rects()
        self.overlay.header.setFixedWidth(440)
        self.overlay.body.setFixedWidth(440)
        self.overlay.header.setGeometry(header.x() - 88, header.y(), 440, 60)
        self.overlay.body.setGeometry(header.x() - 88, header.y() + 48, 440, body.height())
        self.assertEqual(self.overlay.header.width(), 440)

    def test_screen_dpi_signal_queues_a_placement_that_restores_size_and_pairing(self):
        screen = self.app.primaryScreen()
        self.make_stale()
        self.screens = [AT_150]
        with patch.object(self.overlay, "_place", wraps=self.overlay._place) as place:
            screen.logicalDotsPerInchChanged.emit(144.0)
            self.assertTrue(self.overlay._replace_pending)
            place.assert_not_called()  # queued, not run inside the signal
            self.pump()
        self.assertTrue(place.called)
        self.assertFalse(self.overlay._replace_pending)
        header, body = self.rects()
        self.assertEqual((header.width(), header.height(), body.width()), (352, 48, 352))
        self.assert_joined_inside(AT_150.available)
        self.assertEqual(self.overlay.target_screen().ratio, 1.5)

    def test_every_screen_signal_requests_a_placement(self):
        screen = self.app.primaryScreen()
        for name, argument in (("logicalDotsPerInchChanged", 120.0), ("physicalDotsPerInchChanged", 120.0),
                               ("geometryChanged", screen.geometry()),
                               ("availableGeometryChanged", screen.availableGeometry())):
            with self.subTest(name):
                self.overlay._replace_pending = False
                getattr(screen, name).emit(argument)
                self.assertTrue(self.overlay._replace_pending)
                self.pump()
                self.assertFalse(self.overlay._replace_pending)

    def test_a_screen_added_later_and_the_window_screen_change_are_watched_too(self):
        late = FakeScreen()
        self.addCleanup(late.deleteLater)
        self.overlay._watch_screen(late)
        self.overlay._watch_screen(late)  # once only
        self.assertEqual(sum(1 for known in self.overlay._watched_screens if known is late), 1)
        late.logicalDotsPerInchChanged.emit(144.0)
        self.assertTrue(self.overlay._replace_pending)
        self.pump()
        self.overlay.header.winId()
        self.overlay.body.winId()
        self.overlay._watch_windows()
        self.assertEqual(len(self.overlay._watched_windows), 2)
        self.overlay._replace_pending = False
        self.overlay.header.windowHandle().screenChanged.emit(self.app.primaryScreen())
        self.assertTrue(self.overlay._replace_pending)
        self.pump()
        self.assertFalse(self.overlay._replace_pending)

    def test_a_burst_of_signals_runs_one_settled_series_and_stale_series_are_dropped(self):
        screen = self.app.primaryScreen()
        with patch.object(self.overlay, "_place", wraps=self.overlay._place) as place:
            for _ in range(5):
                screen.logicalDotsPerInchChanged.emit(144.0)
                screen.geometryChanged.emit(screen.geometry())
            self.pump()
            self.assertEqual(place.call_count, 1)  # the 0 ms step; later steps wait for their delay
            time.sleep(0.2)
            self.pump()
            self.assertEqual(place.call_count, 2)  # the 150 ms step re-applies once Qt has settled

    def test_resolution_change_keeps_the_corner_and_stays_inside_the_work_area(self):
        self.store.set_setting("overlay_anchor", "bottom-right")
        self.overlay._preferences = type(self.overlay._preferences).read(self.store)
        self.overlay._place()
        self.screens = [ScreenInfo(NAME, (0, 0, 1280, 800), (0, 0, 1280, 768), 1.25, True)]
        self.app.primaryScreen().geometryChanged.emit(self.app.primaryScreen().geometry())
        self.pump()
        self.assert_joined_inside((0, 0, 1280, 768))
        header, body = self.rects()
        self.assertEqual(body.bottom() + 1, 768 - 16)  # still the bottom-right corner, 16 px in
        self.assertEqual(header.right() + 1, 1280 - 16)

    def test_drifted_windows_are_corrected_by_the_poll_even_without_a_signal(self):
        self.make_stale()
        self.assertTrue(self.overlay._placement_drifted())
        self.overlay._poll_pointer()
        self.assertFalse(self.overlay._placement_drifted())
        self.assertEqual(self.overlay.header.width(), 352)
        self.assert_joined_inside(AT_125.available)

    def test_an_unfixable_drift_is_retried_only_a_few_times(self):
        with patch.object(self.overlay, "_placement_drifted", return_value=True), \
                patch.object(self.overlay, "_place", wraps=self.overlay._place) as place:
            for _ in range(20):
                self.overlay._poll_pointer()
        self.assertEqual(place.call_count, 4)

    def test_placement_waits_for_a_drag_or_menu_and_runs_afterwards(self):
        for attribute, busy, idle in (("_drag", object(), None), ("_menu_open", True, False)):
            with self.subTest(attribute):
                self.make_stale()
                self.overlay._replace_pending = False
                setattr(self.overlay, attribute, busy)
                self.app.primaryScreen().logicalDotsPerInchChanged.emit(144.0)
                self.pump()
                self.assertTrue(self.overlay._replace_pending, "deferred, not dropped")
                self.assertEqual(self.overlay.header.width(), 440)
                setattr(self.overlay, attribute, idle)
                self.overlay._poll_pointer()
                self.assertFalse(self.overlay._replace_pending)
                self.assertEqual(self.overlay.header.width(), 352)

    def test_placement_is_not_blocked_by_a_modal_dialog_and_the_panel_stays_shown(self):
        self.make_stale()
        with patch("schedule_helper.qt_overlay.QApplication.activeModalWidget", return_value=object()):
            self.app.primaryScreen().logicalDotsPerInchChanged.emit(144.0)
            self.pump()
        self.assertEqual(self.overlay.header.width(), 352)
        self.assertTrue(self.overlay.header.isVisible() and self.overlay.body.isVisible())

    def test_a_hidden_panel_ignores_the_signals_and_places_afresh_when_shown(self):
        self.overlay.hide()
        self.app.primaryScreen().logicalDotsPerInchChanged.emit(144.0)
        self.assertFalse(self.overlay._replace_pending)
        self.screens = [AT_150]
        self.overlay.show()
        self.assert_joined_inside(AT_150.available)

    def test_the_appbar_work_area_change_does_not_loop_but_dpi_still_counts(self):
        self.overlay._actual_placement = 2
        screen = self.app.primaryScreen()
        screen.availableGeometryChanged.emit(screen.availableGeometry())
        self.assertFalse(self.overlay._replace_pending)
        screen.logicalDotsPerInchChanged.emit(144.0)
        self.assertTrue(self.overlay._replace_pending)
        self.overlay._actual_placement = 0


if __name__ == "__main__":
    unittest.main()
