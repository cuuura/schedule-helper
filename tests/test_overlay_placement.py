import ctypes
import unittest
from unittest.mock import patch

from schedule_helper.overlay_placement import (
    DEFAULT_HOTKEY, OverlaySettings, WindowsAppBar, hotkey_native, hotkey_text, parse_hotkey, select_tasks,
)


class CallableApi:
    def __init__(self, function):
        self.function = function

    def __call__(self, *args):
        return self.function(*args)


class FakeWindows:
    def __init__(self):
        self.shell_messages = []
        self.window_positions = []
        self.fail = set()
        self.MonitorFromWindow = CallableApi(lambda hwnd, _: hwnd)
        self.GetMonitorInfoW = CallableApi(self.monitor_info)
        self.RegisterWindowMessageW = CallableApi(lambda name: 0xC100 if "Position" in name else 0xC101)
        self.SetWindowPos = CallableApi(self.position)
        self.SHAppBarMessage = CallableApi(self.appbar)

    @staticmethod
    def monitor_info(handle, pointer):
        rect = pointer._obj.monitor
        rect.left, rect.top, rect.right, rect.bottom = (-1920, 0, 0, 1080)
        return 1

    def position(self, *args):
        self.window_positions.append(args)
        return 1

    def appbar(self, message, pointer):
        data = pointer._obj
        if message == 2:
            data.rect.bottom -= 40  # Simulate a taskbar occupying the bottom.
        self.shell_messages.append((message, data.hwnd, data.edge))
        return 0 if message in self.fail else 1


class OverlayPlacementTests(unittest.TestCase):
    def test_v7_hotkey_config_and_invalid_combinations(self):
        text = "Ctrl+Alt+H"
        self.assertEqual(parse_hotkey(text), DEFAULT_HOTKEY)
        self.assertEqual(hotkey_text(DEFAULT_HOTKEY), text)
        self.assertEqual(hotkey_native(parse_hotkey("Ctrl+Shift+F12")), (0x4006, 0x7B))
        for invalid in ("H", "Ctrl+Ctrl+Z", "Meta+X", "Ctrl+A, Ctrl+B"):
            with self.assertRaises(ValueError):
                parse_hotkey(invalid)

    def test_quick_input_key_is_a_second_configurable_key_that_must_differ_from_the_hide_key(self):
        from schedule_helper.overlay_placement import DEFAULT_QUICK_HOTKEY
        self.assertEqual(DEFAULT_QUICK_HOTKEY, 0x20020)
        self.assertEqual(parse_hotkey("Ctrl+Space"), DEFAULT_QUICK_HOTKEY)
        self.assertEqual(hotkey_native(DEFAULT_QUICK_HOTKEY), (0x4002, 0x20))
        self.assertEqual(hotkey_native(parse_hotkey("Ctrl+Alt+Space")), (0x4003, 0x20))
        with self.assertRaisesRegex(ValueError, r"빠른 입력 단축키\(Ctrl\+Space\)"):
            parse_hotkey("Ctrl+Space", DEFAULT_QUICK_HOTKEY, "빠른 입력 단축키")
        self.assertEqual(parse_hotkey("Ctrl+Alt+Space", DEFAULT_QUICK_HOTKEY, "빠른 입력 단축키"), 0x60020)

    def test_filters_keep_imminent_items_even_with_low_priority(self):
        tasks = tuple((idx, "일반", "", "할 일", 0) for idx in range(1, 9)) + (
            (10, "높은 우선순위", "", "할 일", 2),
            (11, "마감 업무", "2030-01-01", "마감 초과", 0),
        )
        group = lambda due, status: 0 if "초과" in status else 5
        self.assertEqual([task[0] for task in select_tasks(tasks, 0, group)], [11])
        self.assertEqual([task[0] for task in select_tasks(tasks, 2, group)], [11, 10])
        self.assertEqual([task[0] for task in select_tasks(((12,"먼 마감","2031-02-04","할 일",0),), 0, group)], [12])  # AL-02: 마감만 lists every dated task
        self.assertEqual([task[0] for task in select_tasks(tasks, 3, group)], [11, 10, 1, 2, 3, 4])
        self.assertEqual(len(select_tasks(tasks, 1, group)), 10)

    def test_appbar_reserves_native_pixels_and_removes_registration(self):
        os_api = FakeWindows()
        with patch.object(ctypes, "WinDLL", return_value=os_api, create=True):
            bar = WindowsAppBar(os_api)
        self.assertEqual(bar.reserve(100, "right", 440), (-440, 0, 440, 1040))
        self.assertEqual([entry[0] for entry in os_api.shell_messages], [0, 2, 3])
        self.assertEqual(bar.reserve(100, "right", 440), (-440, 0, 440, 1040))
        self.assertEqual([entry[0] for entry in os_api.shell_messages], [0, 2, 3, 2])
        self.assertEqual(bar.reserve(100, "left", 440), (-1920, 0, 440, 1040))
        self.assertEqual(os_api.shell_messages[-1], (3, 100, 0))
        self.assertTrue(bar.place(100, -1920, 0, 440, 60))
        self.assertEqual(os_api.window_positions[-1][2:6], (-1920, 0, 440, 60))
        bar.remove()
        self.assertEqual(os_api.shell_messages[-1][0], 1)
        self.assertFalse(bar.registered)

    def test_appbar_failure_rolls_back_shell_registration(self):
        os_api = FakeWindows()
        os_api.fail.add(3)
        with patch.object(ctypes, "WinDLL", return_value=os_api, create=True):
            bar = WindowsAppBar(os_api)
        self.assertIsNone(bar.reserve(100, "right", 440))
        self.assertEqual([entry[0] for entry in os_api.shell_messages], [0, 2, 3, 1])
        self.assertFalse(bar.registered)

    def test_appbar_recreates_registration_after_explorer_restart(self):
        os_api = FakeWindows()
        with patch.object(ctypes, "WinDLL", return_value=os_api, create=True):
            bar = WindowsAppBar(os_api)
        self.assertIsNotNone(bar.reserve(100, "left", 400))
        bar.forget()
        self.assertIsNotNone(bar.reserve(100, "left", 400))
        self.assertEqual([message[0] for message in os_api.shell_messages], [0, 2, 3, 0, 2, 3])


if __name__ == "__main__":
    unittest.main()
