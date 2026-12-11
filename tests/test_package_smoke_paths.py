"""running_from() of windows_python/package_smoke.py must match short (8.3) and long, mixed-case paths alike."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_smoke():
    spec = importlib.util.spec_from_file_location("package_smoke_under_test", ROOT / "windows_python" / "package_smoke.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(sys.platform == "win32", "Windows path handling")
class RunningFromTests(unittest.TestCase):
    def test_short_and_long_forms_match(self):
        smoke = load_smoke()
        with tempfile.TemporaryDirectory(prefix="ScheduleHelper long name ") as raw:
            folder = Path(raw) / "설치 폴더"
            folder.mkdir()
            exe = folder / "ScheduleHelper.exe"
            exe.write_bytes(b"")
            long_exe = smoke.long_path(exe)
            import ctypes
            buffer = ctypes.create_unicode_buffer(1024)
            length = ctypes.windll.kernel32.GetShortPathNameW(str(folder), buffer, 1024)
            short_folder = buffer.value if 0 < length < 1024 else str(folder)
            lines = "\n".join([
                f"101|{long_exe}",
                f"102|{str(long_exe).upper()}",
                f"103|{Path(raw) / 'other' / 'ScheduleHelper.exe'}",
                "104|",
                "garbage",
            ])
            self.assertEqual(smoke.matching_pids(lines, folder), [101, 102])
            self.assertEqual(smoke.matching_pids(lines, short_folder), [101, 102])
            short_lines = f"201|{short_folder}" + os.sep + "ScheduleHelper.exe"
            self.assertEqual(smoke.matching_pids(short_lines, folder), [201])

    def test_long_path_falls_back_to_input(self):
        smoke = load_smoke()
        missing = r"Z:\no such folder\ScheduleHelper.exe"
        self.assertEqual(smoke.long_path(missing), missing)


if __name__ == "__main__":
    unittest.main()
