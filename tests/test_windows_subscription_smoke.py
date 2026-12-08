import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import os

from windows_python import subscription_smoke as smoke


class WindowsSubscriptionSmokeTests(TestCase):
    def test_diagnostics_stage_only_isolated_binaries_and_keep_existing_installation(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            existing = root / "existing" / ".local" / "bin" / "claude.exe"
            existing.parent.mkdir(parents=True)
            existing.write_bytes(b"existing binary")
            package = root / "ScheduleHelper.exe"
            package.touch()
            environments = []

            def packaged_probe(_exe, mode, _report, _expected_exit, *, env=None):
                if mode == "--offline":
                    return {"source_cases_attempted": 0, "text": {"valid_receipts": 20},
                            "image": {"valid_receipts": 5}, "deadline_details": {
                                "explicit_times": {"correct": 9},
                                "grounded_condition_phrases": {"correct": 8, "total": 13, "missing": 5}}}
                status = "native_required" if "WinGet Links" in env["PATH"] else "unavailable"
                return {"subscription_check": status, "source_cases_attempted": 0}

            def observe_candidate(_exe, workspace, binary, version, _expected, *, env):
                self.assertTrue(binary.is_relative_to(workspace), binary)
                home = Path(env["USERPROFILE"])
                self.assertTrue(home.is_relative_to(workspace), home)
                self.assertEqual(Path(env["HOME"]), home)
                self.assertTrue(Path(env["APPDATA"]).is_relative_to(home))
                self.assertTrue(Path(env["LOCALAPPDATA"]).is_relative_to(home))
                self.assertNotIn("ANTHROPIC_API_KEY", env)
                if version == smoke.SIGNED_UPDATE_VERSION:
                    self.assertEqual(Path(env["CLAUDE_CONFIG_DIR"]), workspace / "fixture-custom-config-profile")
                else:
                    self.assertNotIn("CLAUDE_CONFIG_DIR", env)
                self.assertIn(binary.parent, (home / ".local" / "bin", Path(env["PATH"].split(os.pathsep)[0])))
                environments.append((version, home))

            with (
                patch.object(smoke.Path, "home", return_value=existing.parents[2]),
                patch.dict(os.environ, {"SystemRoot": str(root / "Windows"), "HOME": str(existing.parents[2]),
                                        "USERPROFILE": str(existing.parents[2]), "CLAUDE_CONFIG_DIR": "configured",
                                        "ANTHROPIC_API_KEY": "must-not-inherit"}),
                patch.object(smoke, "probe", side_effect=packaged_probe),
                patch.object(smoke, "verify_signed_out", side_effect=observe_candidate),
            ):
                smoke.main(package)

            self.assertEqual([version for version, _ in environments],
                             [smoke.BASELINE_VERSION, smoke.SIGNED_UPDATE_VERSION, smoke.SIGNED_OLDER_VERSION])
            self.assertEqual(len({home for _, home in environments}), 3)
            self.assertEqual(existing.read_bytes(), b"existing binary")

    def test_registration_is_never_attempted_if_read_only_check_finds_a_login(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder)
            binary = workspace / "claude.exe"
            package = workspace / "ScheduleHelper.exe"
            env = {"SystemRoot": str(workspace / "Windows"), "USERPROFILE": str(workspace / "profile"),
                   "CLAUDE_CONFIG_DIR": str(workspace / "fixture-custom-config-profile")}
            payload = b"synthetic binary"

            def run(args, **options):
                if "curl.exe" == args[0].name:
                    args[args.index("--output") + 1].write_bytes(payload)
                else:
                    self.assertEqual(args[0], binary)
                    self.assertEqual(options["env"], {name: value for name, value in env.items()
                                                      if name != "CLAUDE_CONFIG_DIR"})
                return SimpleNamespace(stdout=b"--claudeai")

            with (
                patch.object(smoke.subprocess, "run", side_effect=run),
                patch.object(smoke, "probe", return_value={
                    "subscription_check": "verified", "source_cases_attempted": 0,
                }) as probe,
                self.assertRaisesRegex(AssertionError, "expected signed-out"),
            ):
                smoke.verify_signed_out(package, workspace, binary, "0.0.0",
                                        (len(payload), hashlib.sha256(payload).hexdigest()), env=env)
            self.assertEqual([call.args[1] for call in probe.call_args_list], ["--auth-only"])
            self.assertEqual(binary.read_bytes(), payload)
