from contextlib import nullcontext
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import MagicMock, patch

from schedule_helper import codex, codex_login


class CodexLoginTests(unittest.TestCase):
    def test_explicit_signed_login_uses_the_default_profile_and_checks_it_after_the_vendor_window_closes(self):
        with tempfile.TemporaryDirectory() as folder:
            cli = Path(folder) / "codex.exe"
            cli.touch()
            with (patch.object(codex_login.sys, "platform", "win32"),
                  patch.dict(os.environ, {"OPENAI_API_KEY": "private-key", "CODEX_HOME": folder}),
                  patch.object(codex, "_candidates", return_value=[cli]),
                  patch.object(codex, "open_executable", return_value=nullcontext()),
                  patch.object(codex, "_verified_publisher", return_value=True),
                  patch.object(codex_login.subprocess, "CREATE_NEW_CONSOLE", 16, create=True),
                  patch.object(codex_login.subprocess, "Popen") as spawn,
                  patch.object(codex, "_run", side_effect=[(0, ["codex-cli 0.174.0"]),
                                                            (0, ["Logged in using ChatGPT"])]) as inspect):
                spawn.return_value.wait.return_value = 0
                report = codex_login.login_subscription()
            self.assertTrue(report.subscription)
            self.assertEqual(report.version, "0.174.0")
            self.assertEqual(spawn.call_args.args[0], [str(cli.resolve()), "login"])
            self.assertEqual(spawn.call_args.kwargs["creationflags"], 16)
            self.assertEqual(inspect.call_args.args[1], ["login", "status"])
            # The user's own CODEX_HOME is the default profile; API keys are never passed on.
            self.assertEqual(spawn.call_args.kwargs["env"]["CODEX_HOME"], folder)
            self.assertNotIn("OPENAI_API_KEY", spawn.call_args.kwargs["env"])

    def test_unsigned_candidate_is_never_launched(self):
        with tempfile.TemporaryDirectory() as folder:
            cli = Path(folder) / "codex.exe"
            cli.touch()
            with (patch.object(codex_login.sys, "platform", "win32"),
                  patch.object(codex, "_candidates", return_value=[cli]),
                  patch.object(codex, "open_executable", return_value=nullcontext()),
                  patch.object(codex, "_verified_publisher", return_value=False),
                  patch.object(codex_login.subprocess, "Popen") as spawn):
                report = codex_login.login_subscription()
            self.assertEqual(report.status_code, "unsigned_cli")
            self.assertFalse(report.subscription)
            spawn.assert_not_called()

    def test_canceled_vendor_console_does_not_recheck_or_open_another_account(self):
        with tempfile.TemporaryDirectory() as folder:
            cli = Path(folder) / "codex.exe"
            with (patch.object(codex_login.subprocess, "CREATE_NEW_CONSOLE", 16, create=True),
                  patch.object(codex_login.subprocess, "Popen") as spawn,
                  patch.object(codex, "_run", return_value=(0, ["codex-cli 0.174.0"])) as inspect):
                spawn.return_value.wait.return_value = 1
                with tempfile.TemporaryDirectory(dir=folder) as work:
                    report = codex_login._login(cli, work, codex_login.Deadline(45.0, None))
            self.assertFalse(report.subscription)
            self.assertEqual(report.status_code, "login_closed")
            spawn.assert_called_once()
            inspect.assert_called_once()

    def test_stopping_vendor_login_terminates_only_its_child_and_bounds_the_wait(self):
        cancel = Event()
        child = MagicMock()

        def wait(timeout):
            if not cancel.is_set():
                cancel.set()
                raise codex_login.subprocess.TimeoutExpired("codex", timeout)
            return 1

        child.wait.side_effect = wait
        with self.assertRaises(codex_login.ProcessInterrupted) as interrupted:
            codex_login._wait_for_login(child, codex_login.Deadline(3.0, cancel))
        self.assertEqual(interrupted.exception.code, "cancelled")
        child.terminate.assert_called_once_with()
        self.assertEqual(child.wait.call_count, 2)
        child.kill.assert_not_called()

    def test_dedicated_profile_concepts_are_gone(self):
        for name in ("integration_profile", "profile_environment", "PROFILE_AUTH_STORE"):
            self.assertFalse(hasattr(codex_login, name), name)


if __name__ == "__main__":
    unittest.main()
