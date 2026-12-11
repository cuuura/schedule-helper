import ctypes
from ctypes import wintypes
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

if find_spec("PySide6") is not None:
    from schedule_helper.qt_overlay import _WindowsEvents
    from windows_python.placement_smoke import _assert_aligned, _passive_taps, _read_int, _replace_retry, main


@skipUnless(find_spec("PySide6") is not None, "PySide6 is required to load the native placement probe")
class NativePlacementProbeTests(TestCase):
    def test_dashboard_stage_runs_after_primary_checks_in_an_isolated_process(self):
        calls = []
        with TemporaryDirectory() as folder:
            root = Path(folder)

            def primary(path):
                self.assertEqual(path, root)
                calls.append("primary")
                return {"foreground": {"passive_panel": {"unexpected_events": 0}}}

            def child(command, *, check, timeout):
                order = ["primary", "child", "drag", "appbar-drag", "edge-drag", "edge-rest", "resize-floating", "resize-appbar"]
                self.assertEqual(calls, order[:len(calls)])  # each phase runs after the one before it
                self.assertEqual(command[1:3], ["-m", "windows_python.placement_smoke"])
                child_root = Path(command[4])
                self.assertNotEqual(child_root, root)
                self.assertTrue(check)
                self.assertGreater(timeout, 0)
                if command[3] == "--workspace-yield":
                    calls.append("child")
                    (child_root / "workspace-yield-result.json").write_text(
                        json.dumps({"passive_restore": {"unexpected_events": 0}}), encoding="utf-8")
                elif command[3] in ("--appbar-drag", "--edge-drag", "--edge-rest", "--resize-floating", "--resize-appbar", "--resize-edge"):  # M4 and resize phases, each in its own process
                    calls.append(command[3][2:])
                    (child_root / f"{command[3][2:]}-result.json").write_text(
                        json.dumps({"foreground_unchanged": True}), encoding="utf-8")
                else:
                    self.assertEqual(command[3], "--drag")  # phase "drag": its own process, after the yield stage
                    calls.append("drag")
                    (child_root / "drag-result.json").write_text(
                        json.dumps({"text_window_foreground_unchanged": True}), encoding="utf-8")

            with patch("windows_python.placement_smoke._probe", side_effect=primary), patch(
                "windows_python.placement_smoke.subprocess.run", side_effect=child
            ):
                main(root)
            self.assertEqual(calls, ["primary", "child", "drag", "appbar-drag", "edge-drag", "edge-rest", "resize-floating", "resize-appbar", "resize-edge"])
            result = json.loads((root / "placement-result.json").read_text(encoding="utf-8"))["foreground"]
            self.assertEqual(result["passive_panel"], {"unexpected_events": 0})
            self.assertEqual(result["workspace_yield"], {"passive_restore": {"unexpected_events": 0}})
            self.assertEqual(json.loads((root / "placement-result.json").read_text(encoding="utf-8"))["drag"],
                             {"text_window_foreground_unchanged": True})
            for phase in ("appbar-drag", "edge-drag", "edge-rest", "resize-floating", "resize-appbar", "resize-edge"):
                self.assertEqual(json.loads((root / "placement-result.json").read_text(encoding="utf-8"))[phase],
                                 {"foreground_unchanged": True})

    def test_cross_process_file_helpers_tolerate_the_windows_replace_race(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "n.txt").write_text("7", encoding="utf-8")
            self.assertEqual(_read_int(root / "n.txt"), 7)
            self.assertEqual(_read_int(root / "missing.txt"), 0)
            (root / "n.txt").write_text("", encoding="utf-8")
            self.assertEqual(_read_int(root / "n.txt"), 0)
            with patch("windows_python.placement_smoke.time.sleep"):
                with patch.object(Path, "read_text", side_effect=PermissionError(13, "denied")) as read:
                    self.assertEqual((_read_int(root / "n.txt"), read.call_count), (0, 20))
                with patch.object(Path, "read_text", side_effect=[PermissionError(13, "denied")] * 2 + ["9"]):
                    self.assertEqual(_read_int(root / "n.txt"), 9)
            real, calls = Path.replace, []

            def flaky(source, target):
                calls.append(1)
                if len(calls) < 3:
                    raise PermissionError(13, "denied")
                return real(source, target)

            (root / "a.tmp").write_text("1", encoding="utf-8")
            with patch.object(Path, "replace", flaky), patch("windows_python.placement_smoke.time.sleep"):
                _replace_retry(root / "a.tmp", root / "a.txt")
            self.assertEqual((len(calls), (root / "a.txt").read_text(encoding="utf-8")), (3, "1"))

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
