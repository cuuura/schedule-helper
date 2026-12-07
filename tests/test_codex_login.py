from contextlib import nullcontext
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import MagicMock, patch

from schedule_helper import codex, codex_login


class CodexLoginTests(unittest.TestCase):
    def test_profile_path_is_fixed_and_profile_environment_replaces_inherited_values(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            with patch.dict(codex_login.os.environ, {"LOCALAPPDATA": folder, "CODEX_HOME": "other-home",
                                                   "OPENAI_API_KEY": "private-key", "USERPROFILE": "other-user"}):
                profile = codex_login.integration_profile()
                self.assertEqual(profile, root / "ScheduleHelper" / "CodexProfile")
                self.assertFalse(profile.exists())
                with tempfile.TemporaryDirectory(dir=root) as work:
                    env = codex_login.profile_environment(work, profile)
                    self.assertEqual(env["CODEX_HOME"], str(profile))
                    self.assertTrue(Path(env["USERPROFILE"]).is_relative_to(work))
                    self.assertTrue(Path(env["APPDATA"]).is_relative_to(work))
                    self.assertNotIn("OPENAI_API_KEY", env)

    def test_explicit_signed_login_checks_only_the_same_profile_after_vendor_window_closes(self):
        with tempfile.TemporaryDirectory() as folder:
            cli = Path(folder) / "codex.exe"
            cli.touch()
            with (patch.object(codex_login.sys, "platform", "win32"),
                  patch.dict(codex_login.os.environ, {"LOCALAPPDATA": folder}),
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
            self.assertTrue(report.integration_subscription)
            self.assertEqual(report.version, "0.174.0")
            self.assertEqual(spawn.call_args.args[0][-1], "login")
            self.assertIn('cli_auth_credentials_store="keyring"', spawn.call_args.args[0])
            self.assertEqual(spawn.call_args.kwargs["creationflags"], 16)
            self.assertEqual(inspect.call_args.args[1][-2:], ["login", "status"])
            self.assertIn('cli_auth_credentials_store="keyring"', inspect.call_args.args[1])
            self.assertEqual(inspect.call_args.args[3]["CODEX_HOME"], spawn.call_args.kwargs["env"]["CODEX_HOME"])
            self.assertNotIn("OPENAI_API_KEY", spawn.call_args.kwargs["env"])

    def test_unsigned_candidate_is_never_launched_or_given_a_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            cli = Path(folder) / "codex.exe"
            cli.touch()
            with (patch.object(codex_login.sys, "platform", "win32"),
                  patch.dict(codex_login.os.environ, {"LOCALAPPDATA": folder}),
                  patch.object(codex, "_candidates", return_value=[cli]),
                  patch.object(codex, "open_executable", return_value=nullcontext()),
                  patch.object(codex, "_verified_publisher", return_value=False),
                  patch.object(codex_login.subprocess, "Popen") as spawn):
                report = codex_login.login_subscription()
                self.assertFalse(codex_login.integration_profile().exists())
            self.assertEqual(report.status_code, "unsigned_cli")
            self.assertFalse(report.subscription)
            spawn.assert_not_called()

    def test_canceled_vendor_console_does_not_recheck_or_open_another_account(self):
        with tempfile.TemporaryDirectory() as folder:
            cli = Path(folder) / "codex.exe"
            with (patch.dict(codex_login.os.environ, {"LOCALAPPDATA": folder}),
                  patch.object(codex_login.subprocess, "CREATE_NEW_CONSOLE", 16, create=True),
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
