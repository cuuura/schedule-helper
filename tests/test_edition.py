import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from schedule_helper import edition

ROOT = Path(__file__).resolve().parents[1]


class EditionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.marker = Path(self.directory.name) / "edition.txt"
        patch = mock.patch.object(edition, "_MARKER", self.marker)
        patch.start()
        self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("SCHEDULEHELPER_EDITION", None)

    def test_default_is_standard_without_marker(self):
        self.assertEqual(edition.current(), "standard")
        self.assertEqual(edition.label(), "Standard Edition")

    def test_marker_file_selects_chorong(self):
        for text in ("chorong", "chorong\n", " Chorong \r\n"):
            self.marker.write_text(text, encoding="utf-8")
            self.assertEqual(edition.current(), "chorong", repr(text))
        self.assertEqual(edition.label(), "Chorong Edition")

    def test_environment_overrides_marker(self):
        self.marker.write_text("chorong", encoding="utf-8")
        os.environ["SCHEDULEHELPER_EDITION"] = "standard"
        self.assertEqual(edition.current(), "standard")
        self.marker.unlink()
        os.environ["SCHEDULEHELPER_EDITION"] = "CHORONG"
        self.assertEqual(edition.current(), "chorong")

    def test_invalid_values_fall_back_to_standard(self):
        self.marker.write_text("something-else", encoding="utf-8")
        self.assertEqual(edition.current(), "standard")
        self.marker.write_text("", encoding="utf-8")
        self.assertEqual(edition.current(), "standard")
        os.environ["SCHEDULEHELPER_EDITION"] = "bogus"
        self.marker.write_text("chorong", encoding="utf-8")
        self.assertEqual(edition.current(), "chorong")  # invalid override is ignored, marker still applies

    def test_source_checkout_has_no_marker_and_it_is_ignored(self):
        self.assertIn("schedule_helper/assets/edition.txt", (ROOT / ".gitignore").read_text(encoding="utf-8").split())


class EditionPackagingTests(unittest.TestCase):
    def test_setup_script_is_parametric_and_keeps_identity(self):
        iss = (ROOT / "windows_python" / "setup.iss").read_text(encoding="utf-8-sig")
        self.assertIn("#ifndef Edition", iss)
        self.assertRegex(iss, r"(?m)^OutputBaseFilename=\{#SetupName\}$")
        self.assertIn(r'Source: "..\{#DistDir}\ScheduleHelper\*"', iss)
        self.assertIn('"dist-" + LowerCase(Edition)', iss)
        self.assertIn("AppId={{65966A63-A51F-479C-80A3-FE004E6D025F}", iss)
        self.assertIn("DefaultDirName={localappdata}\\Programs\\ScheduleHelperPython", iss)

    def test_workflow_builds_and_publishes_both_editions(self):
        text = (ROOT / ".github" / "workflows" / "python-desktop.yml").read_text(encoding="utf-8")
        self.assertIn("/DEdition=Chorong", text)
        self.assertIn("--distpath dist-chorong", text)
        for name in ("ScheduleHelper-Python-Setup-Chorong.exe", "ScheduleHelper-Python-Portable-Chorong.zip"):
            self.assertIn(f"'release/{name}'", text)
        self.assertLess(text.index("/DEdition=Chorong"), text.index("SHA256SUMS.txt"))


if __name__ == "__main__":
    unittest.main()
