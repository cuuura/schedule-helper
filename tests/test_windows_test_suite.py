from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from windows_python import test_suite


class WindowsTestSuiteStartupTests(unittest.TestCase):
    def _run(self, platform, prefix, base_prefix):
        warning = StringIO()
        observed = []

        def run(command, *, timeout):
            observed.append((command, warning.getvalue()))
            return SimpleNamespace(returncode=0)

        module = Path("tests/test_fixture.py")
        with (patch.multiple(test_suite.sys, platform=platform, prefix=prefix, base_prefix=base_prefix),
              patch.object(test_suite.Path, "glob", return_value=[module]),
              patch.object(test_suite.subprocess, "run", side_effect=run),
              redirect_stderr(warning), redirect_stdout(StringIO())):
            test_suite.main()
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0][0][0], test_suite.sys.executable)
        return observed[0][1]

    def test_warns_before_starting_child_tests_under_windows_venv(self):
        warning = self._run("win32", "venv", "base")
        self.assertIn("Windows Job", warning)
        self.assertIn("standalone Python 3.12", warning)

    def test_no_warning_for_standalone_installations(self):
        for profile in (("win32", "base", "base"), ("linux", "base", "base")):
            with self.subTest(profile=profile):
                self.assertEqual(self._run(*profile), "")

    def test_other_hosts_warn_when_running_windows_acceptance_suite_in_venv(self):
        self.assertIn("standalone Python 3.12", self._run("linux", "venv", "base"))
