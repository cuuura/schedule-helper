import ctypes
from ctypes import wintypes
from importlib.util import find_spec
from types import SimpleNamespace
from unittest import TestCase, skipUnless

if find_spec("PySide6") is not None:
    from schedule_helper.qt_overlay import _WindowsEvents
    from windows_python.placement_smoke import _assert_aligned, _passive_taps


@skipUnless(find_spec("PySide6") is not None, "PySide6 is required to load the native placement probe")
class NativePlacementProbeTests(TestCase):
    def test_rectangles_accept_one_pixel_rounding_on_negative_origin_monitor(self):
        monitor = (-1920, -80, 0, 1000)
        header = (-452, -64, -12, -4)
        _assert_aligned(header, (-451, -3, -12, 544), monitor)
        with self.assertRaisesRegex(AssertionError, "edges do not line up"):
            _assert_aligned(header, (-448, -4, -12, 544), monitor)
        with self.assertRaisesRegex(AssertionError, "outside its selected monitor"):
            _assert_aligned(header, (-452, -4, -12, 1100), monitor)

    def test_passive_taps_sample_the_top_edge_and_four_distinct_interior_points(self):
        bounds = wintypes.RECT(-460, 70, -20, 595)
        points = _passive_taps(bounds)
        self.assertEqual(len(set(points)), 5)
        self.assertEqual(points[0][1], bounds.top + 8)
        for x, y in points:
            self.assertTrue(bounds.left < x < bounds.right)
            self.assertTrue(bounds.top < y < bounds.bottom)

    def test_taskbar_created_for_our_hwnd_forgets_registration_before_queuing_layout(self):
        calls = []
        appbar = SimpleNamespace(callback=0xC010, taskbar_created=0xC011, forget=lambda: calls.append("forget"))
        controller = SimpleNamespace(_hotkey_window=19, _appbar=appbar, _passive_window=lambda _: False,
                                     _queue_placement=lambda: calls.append("queue"))
        receiver = _WindowsEvents(controller)
        event = wintypes.MSG()
        event.message = appbar.taskbar_created
        event.hWnd = 20
        receiver.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(event))
        self.assertEqual(calls, [])
        event.hWnd = controller._hotkey_window
        receiver.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(event))
        self.assertEqual(calls, ["forget", "queue"])
