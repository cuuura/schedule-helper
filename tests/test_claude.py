import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from contextlib import contextmanager
from io import BytesIO
from types import SimpleNamespace

from schedule_helper import claude


class ClaudeTransportTests(unittest.TestCase):
    fixture = Path(__file__).with_name("claude_cli_fixture.py").resolve()
    images = (("image/png", b"\x89PNG\r\n\x1a\n"),)
    source = "한국어 합성 원문"

    def setUp(self):
        patcher = patch.object(claude, "_SESSION", claude._SessionPolicy())
        patcher.start()
        self.addCleanup(patcher.stop)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.marker = Path(directory.name) / "received"

    def call(self, mode, **options):
        @contextmanager
        def fixture_binary(_deadline):
            yield [sys.executable, "-I", "-S", str(self.fixture), mode, str(self.marker)], sys.executable, None

        with (
            patch.object(claude, "_verified_binary", fixture_binary),
            patch.object(claude, "_check_policy"),
            patch.dict(os.environ, {"ANTHROPIC_API_KEY": "fake-secret", "ANTHROPIC_AUTH_TOKEN": "fake-token",
                                    "OPENAI_API_KEY": "fake-key", "CLAUDE_CODE_OAUTH_TOKEN": "fake-token",
                                    "ANTHROPIC_BASE_URL": "https://example.invalid", "PYTHONPATH": "unsafe-path"}),
        ):
            return claude.analyze_receipt(self.source, self.images, **options)

    def assert_failure(self, mode, code, **options):
        with self.assertRaises(claude.ClaudeError) as error:
            self.call(mode, **options)
        self.assertEqual(error.exception.code, code)
        self.assertNotIn("fake", str(error.exception))

    def check_connection(self, mode, *, timeout=5):
        @contextmanager
        def fixture_binary(_deadline):
            yield [sys.executable, "-I", "-S", str(self.fixture), mode, str(self.marker)], sys.executable, None

        with patch.object(claude, "_verified_binary", fixture_binary), patch.object(claude, "_check_policy"):
            return claude.check_connection(timeout=timeout)

    def test_connection_checks_restricted_controls_without_prompts_and_can_retry(self):
        for mode, code, check in (("connection_mcp", "isolation", "mcp_inventory"),
                                  ("connection_unexpected", "isolation", "stream_event"),
                                  ("connection_bad_exit", "cli_error", None), ("auth", "auth", None)):
            with self.subTest(mode=mode):
                with self.assertRaises(claude.ClaudeError) as error:
                    self.check_connection(mode)
                failure = error.exception
                self.assertEqual((failure.code, failure.isolation_check), (code, check))
                self.assertEqual(failure.cli_version, "2.1.332" if mode == "auth" else "2.1.309")
                self.assertIs(failure.subscription_verified, mode != "auth")
                self.assertNotIn("fixture", str(failure))
                self.assertIsNone(claude.session_block_reason())
        self.marker.unlink(missing_ok=True)
        with self.assertRaises(claude.ClaudeError) as invalid_version:
            self.check_connection("connection_bad_version")
        self.assertIsNone(invalid_version.exception.cli_version)
        self.assertEqual(invalid_version.exception.code, "version_unreadable")
        self.assertFalse(invalid_version.exception.subscription_verified)
        self.assertNotIn("fixture", str(invalid_version.exception))
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.check_connection("connection_ok"), "2.1.309")
        self.assertEqual(self.marker.read_text(encoding="ascii"), "closed")

    def test_connection_closes_input_and_times_out_if_cli_does_not_exit(self):
        started = monotonic()
        with self.assertRaises(claude.ClaudeError) as error:
            self.check_connection("connection_hang", timeout=2.5)
        self.assertEqual((error.exception.code, error.exception.cli_version), ("timeout", "2.1.309"))
        self.assertLess(monotonic() - started, 8)
        self.assertEqual(self.marker.read_text(encoding="ascii"), "closed")

    def test_korean_multimodal_and_document(self):
        receipt = self.call("ok")
        parsed = claude.parse_receipt(receipt)
        self.assertTrue(self.marker.exists())
        self.assertEqual(parsed["tasks"][0]["title"], "안전점검표 제출")
        self.assertEqual(parsed["tasks"][0]["due_date"], "2028-05-12")
        self.assertEqual(parsed["document"]["issued"], "2028-05-01")

    def test_same_session_restrictions_allow_analysis_without_global_tool_listing(self):
        for mode in ("scoped_missing_global_inventory", "scoped_deny_controls"):
            with self.subTest(mode=mode), patch.object(claude, "_SESSION", claude._SessionPolicy()):
                self.marker.unlink(missing_ok=True)
                receipt = self.call(mode)
                self.assertTrue(self.marker.exists())
                self.assertEqual(claude.parse_receipt(receipt)["tasks"][0]["title"], "안전점검표 제출")

    def test_actual_file_shell_or_external_tool_exposure_blocks_the_source(self):
        for mode in ("tool_inventory", "scoped_shell_exposed", "scoped_external_exposed", "scoped_bad_global_inventory"):
            with self.subTest(mode=mode), patch.object(claude, "_SESSION", claude._SessionPolicy()):
                attempted = Event()
                with self.assertRaises(claude.ClaudeError) as failure:
                    self.call(mode, on_source_attempt=attempted.set)
                self.assertEqual((failure.exception.code, failure.exception.isolation_check),
                                 ("isolation", "tool_inventory"))
                self.assertFalse(attempted.is_set())
                self.assertFalse(self.marker.exists())

    def test_unqualified_cli_without_tool_capability_evidence_keeps_source_local(self):
        attempted = Event()
        with self.assertRaises(claude.ClaudeError) as failure:
            self.call("scoped_unknown_without_inventory", on_source_attempt=attempted.set)
        self.assertEqual((failure.exception.code, failure.exception.isolation_check, failure.exception.cli_version),
                         ("isolation", "tool_capabilities", "9.1.0"))
        self.assertFalse(attempted.is_set())
        self.assertFalse(self.marker.exists())

    def test_new_cli_version_with_same_session_tool_evidence_can_continue(self):
        self.assertIn("tasks", claude.parse_receipt(self.call("scoped_unknown_with_inventory")))
        self.assertTrue(self.marker.exists())

    def test_normal_request_rejects_unreadable_cli_version_before_source(self):
        self.assert_failure("scoped_version_unreadable", "version_unreadable")
        self.assertFalse(self.marker.exists())

    def test_quality_recording_checks_same_executable_version_before_source(self):
        self.assert_failure("ok", "version_changed", required_version="2.1.333")
        self.assertFalse(self.marker.exists())
        self.assertIn("tasks", claude.parse_receipt(self.call("ok", required_version="2.1.332")))
        self.assertTrue(self.marker.exists())

    def test_auth_and_tool_fail_closed_before_source(self):
        for mode, code in (("auth", "auth"), ("tool_inventory", "isolation"), ("tool_block", "isolation"),
                           ("unexpected_plugin", "isolation")):
            with self.subTest(mode=mode), patch.object(claude, "_SESSION", claude._SessionPolicy()):
                self.assert_failure(mode, code)
                self.assertFalse(self.marker.exists())

    def test_auth_probe_reports_detected_version_and_only_presence_of_ignored_profile(self):
        from schedule_helper import subscription_probe

        @contextmanager
        def fixture_binary(_deadline):
            yield ([sys.executable, "-I", "-S", str(self.fixture), "auth_profile", str(self.marker)],
                   sys.executable, None)

        for profile in ("", "fixture-auth-directory"):
            with (
                self.subTest(custom=bool(profile)),
                patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": profile}),
                patch.object(claude, "_verified_binary", fixture_binary),
                patch.object(claude, "_check_policy"),
            ):
                status, report = subscription_probe.run_probe("auth-only", timeout=5)
                self.assertEqual((status, report["subscription_check"], report["source_cases_attempted"]), (3, "auth", 0))
                self.assertEqual((report.get("cli_version"), report["protocol_baseline"]), ("2.1.337", "2.1.332"))
                self.assertIs(report.get("custom_config_ignored"), bool(profile))
                self.assertNotIn("fixture-", json.dumps(report))
                with self.assertRaises(claude.ClaudeError) as raised:
                    self.call("auth_profile")
                self.assertEqual("CLAUDE_CONFIG_DIR" in str(raised.exception), bool(profile))
                self.assertNotIn("fixture-", str(raised.exception))
                self.assertFalse(self.marker.exists())

    def test_tool_isolation_blocks_next_workflow_without_sending_source(self):
        self.assert_failure("tool_inventory", "isolation")
        self.assert_failure("ok", "session_disabled")
        self.assertFalse(self.marker.exists())
        self.assertIn("수동", claude.session_block_reason())

    def test_isolation_failure_reports_only_the_check_and_keeps_it_visible_until_restart(self):
        cases = {"fixture_control": "initialize_control", "fixture_pending": "pending_requests",
                 "fixture_mcp": "mcp_inventory", "fixture_context": "local_context",
                 "tool_inventory": "tool_inventory", "tool_block": "tool_event",
                 "unexpected_plugin": "plugins", "fixture_cwd": "work_directory",
                 "fixture_preflight_reply": "preflight_reply", "registration_preflight_unknown": "stream_event"}
        for mode, expected in cases.items():
            with self.subTest(mode=mode), patch.object(claude, "_SESSION", claude._SessionPolicy()):
                with self.assertRaises(claude.ClaudeError) as raised:
                    self.call(mode)
                error = raised.exception
                self.assertEqual((error.code, error.isolation_check), ("isolation", expected))
                reason = claude.ISOLATION_CHECKS[expected]
                self.assertIn(reason, str(error))
                self.assertIn(reason, claude.session_block_reason())
                self.assertNotIn("fixture", str(error))
                self.assertNotIn("fixture", claude.session_block_reason())
                self.assert_failure("ok", "session_disabled")
                self.assertFalse(self.marker.exists())

    def test_isolation_diagnostic_report_contains_the_check_only(self):
        from schedule_helper import subscription_probe

        with patch.object(claude.Path, "lstat", return_value=object()):
            status, report = subscription_probe.run_probe("auth-only", timeout=5)
        self.assertEqual((status, report["subscription_check"], report["source_cases_attempted"]), (3, "isolation", 0))
        self.assertEqual(report.get("isolation_check"), "policy")
        self.assertIsNone(claude.ClaudeError("isolation", isolation_check="fixture-private-path").isolation_check)
        for mode in ("live", "cancel-only"):
            failure = claude.ClaudeError("isolation", isolation_check="tool_inventory")
            with (self.subTest(mode=mode), patch.object(subscription_probe, "check_subscription", return_value="2.1.309"),
                  patch.object(subscription_probe, "analyze_receipt", side_effect=failure)):
                status, report = subscription_probe.run_probe(mode, timeout=5, cancel_after=1)
            self.assertEqual((status, report.get("status"), report.get("isolation_check")),
                             (1, "isolation", "tool_inventory"))

    def test_policy_change_during_isolation_preflight_stops_source(self):
        from schedule_helper.transmission import TransmissionError

        checks = []

        def guard():
            checks.append(None)
            if len(checks) == 3:
                raise TransmissionError("fixture policy revision changed")

        with self.assertRaises(TransmissionError):
            self.call("ok", transmission_guard=guard)
        self.assertEqual(len(checks), 3)
        self.assertFalse(self.marker.exists())

    def test_active_schema_failure_blocks_later_workflow(self):
        with patch.object(claude, "analyze_receipt", return_value="{malformed"):
            with self.assertRaises(claude.ClaudeError) as error:
                claude.analyze(self.source, self.images)
            self.assertEqual(error.exception.code, "invalid_response")
        self.assert_failure("ok", "session_disabled")
        self.assertFalse(self.marker.exists())

    def test_limit_and_oversized_output(self):
        self.assert_failure("limit", "limit")
        self.marker.unlink()
        self.assert_failure("oversized", "invalid_response")

    def test_receipt_precedes_validation(self):
        receipt = self.call("malformed")
        self.assertEqual(receipt, "{not json")
        with self.assertRaises(claude.ClaudeError):
            claude.parse_receipt(receipt)

    def test_interactive_login_launches_only_verified_cli_then_checks_subscription(self):
        program = "C:/Test Profile/.local/bin/claude.exe"

        @contextmanager
        def verified(_deadline):
            yield [program], program, None

        with (
            patch.object(claude.sys, "platform", "win32"),
            patch.object(claude, "_check_policy"),
            patch.object(claude, "_verified_binary", verified),
            patch.object(claude.subprocess, "CREATE_NEW_CONSOLE", 16, create=True),
            patch.object(claude.subprocess, "Popen") as launch,
            patch.object(claude, "check_subscription", return_value="2.1.337") as check,
            patch.dict(os.environ, {"ANTHROPIC_API_KEY": "synthetic", "CLAUDE_CODE_OAUTH_TOKEN": "synthetic"}),
        ):
            launch.return_value.wait.return_value = 0
            self.assertEqual(claude.login_subscription(), "2.1.337")
            self.assertEqual(launch.call_args.args[0], [program, "--restricted", "--safe-mode", "--setting-sources", "",
                                                       "auth", "login", "--claudeai"])
            options = launch.call_args.kwargs
            self.assertEqual(options["executable"], program)
            self.assertEqual(options["creationflags"], 16)
            self.assertNotIn("ANTHROPIC_API_KEY", options["env"])
            self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", options["env"])
            self.assertNotIn("stdout", options)
            check.assert_called_once_with()
            launch.return_value.wait.return_value = 1
            with self.assertRaises(claude.ClaudeError) as cancelled:
                claude.login_subscription()
            self.assertEqual(cancelled.exception.code, "login_closed")
            check.assert_called_once_with()

    def test_windows_path_accepts_only_verified_native_executables_and_identifies_shims(self):
        from schedule_helper._claude_process import Deadline

        fixture_root = self.marker.parent.resolve()
        profile = fixture_root / "profile"
        default = profile / ".local" / "bin"
        candidate = fixture_root / "WinGet Links"
        default.mkdir(parents=True)
        candidate.mkdir()
        unsigned = default / "claude.exe"
        official = candidate / "claude.exe"
        unsigned.write_bytes(b"unsigned")
        official.write_bytes(b"signed fixture")
        (candidate / "claude.cmd").write_bytes(b"never execute this shim")
        search = os.pathsep.join(("relative", f'"{candidate}"'))
        with (
            patch.object(claude.Path, "home", return_value=profile),
            patch.object(claude.sys, "platform", "win32"),
            patch.object(claude.platform, "machine", return_value="AMD64"),
            patch.dict(os.environ, {"PATH": search}),
            patch.object(claude, "verify_publisher", side_effect=lambda path, *_: path == official) as verify,
        ):
            with claude._verified_binary(Deadline(5, None)) as (command, program, fd):
                self.assertEqual((command, program, fd), ([str(official)], str(official), None))
            self.assertEqual([call.args[:2] for call in verify.call_args_list],
                             [(unsigned, "Anthropic, PBC"), (official, "Anthropic, PBC")])
            unsigned.unlink()
            official.unlink()
            with self.assertRaises(claude.ClaudeError) as shim:
                with claude._verified_binary(Deadline(5, None)):
                    self.fail("A script wrapper must never become the CLI executable")
            self.assertEqual(shim.exception.code, "native_required")
            self.assertEqual(verify.call_count, 2)

    def test_locked_windows_installation_does_not_hide_a_later_verified_candidate(self):
        from schedule_helper._claude_process import Deadline

        root = self.marker.parent.resolve()
        blocked, candidate = (root / name for name in ("blocked", "working"))
        for directory in (blocked, candidate):
            directory.mkdir()
            (directory / "claude.exe").write_bytes(b"synthetic executable")
        official = candidate / "claude.exe"
        open_executable = claude.open_executable

        def held_binary(path):
            if path.parent == blocked:
                raise PermissionError("Synthetic sharing violation in the first installation")
            return open_executable(path)

        with (
            patch.object(claude.sys, "platform", "win32"),
            patch.object(claude.platform, "machine", return_value="AMD64"),
            patch.object(claude, "_cli_directories", return_value=iter((blocked, candidate))),
            patch.object(claude, "open_executable", side_effect=held_binary),
            patch.object(claude, "verify_publisher", side_effect=lambda path, *_: path == official),
        ):
            with claude._verified_binary(Deadline(5, None)) as (command, program, fd):
                self.assertEqual((command, program, fd), ([str(official)], str(official), None))

    def test_process_deadline_and_cancel(self):
        before = monotonic()
        self.assert_failure("stall", "timeout", timeout=4)
        self.assertLess(monotonic() - before, 9)
        self.assertTrue(self.marker.exists())
        self.marker.unlink()

        cancel = Event()

        def cancel_after_cli_ready():
            end = monotonic() + 5
            while monotonic() < end and not self.marker.is_file():
                sleep(0.02)
            if self.marker.is_file():
                cancel.set()

        watcher = Thread(target=cancel_after_cli_ready, daemon=True)
        watcher.start()
        self.assert_failure("stall", "cancelled", timeout=7, cancel=cancel)
        watcher.join(timeout=1)
        self.assertTrue(cancel.is_set())

    def test_cli_recovers_from_an_official_transient_api_retry(self):
        report = claude.parse_receipt(self.call("retry"))
        self.assertEqual(report["tasks"][0]["title"], "안전점검표 제출")
        self.assertTrue(self.marker.is_file())
        self.assertIsNone(claude.session_block_reason())

    def test_shutdown_before_preflight_cannot_send_source_or_block_a_later_request(self):
        for mode in ("auth_exit", "control_eof", "startup_eof", "startup_error"):
            with self.subTest(mode=mode):
                self.assert_failure(mode, "cli_error")
                self.assertFalse(self.marker.exists())
                self.assertIsNone(claude.session_block_reason())
        self.assertTrue(claude.parse_receipt(self.call("ok"))["tasks"])

    def test_named_provider_errors_with_no_receipt_keep_current_session_available(self):
        for mode, code in (("analysis_eof", "cli_error"), ("analysis_network", "cli_error"),
                           ("analysis_auth", "auth")):
            with self.subTest(mode=mode):
                self.assert_failure(mode, code)
                self.assertTrue(self.marker.exists())
                self.marker.unlink()
                self.assertIsNone(claude.session_block_reason())
        self.assertTrue(claude.parse_receipt(self.call("ok"))["tasks"])

    def test_malformed_retry_does_not_make_unsafe_protocol_events_passive(self):
        self.assert_failure("bad_retry", "isolation")
        self.assertFalse(self.marker.exists())
        self.assertIsNotNone(claude.session_block_reason())

    def test_cancelled_write_does_not_put_payload_on_cli_stdin(self):
        from schedule_helper._claude_process import CliProcess, Deadline, ProcessInterrupted

        cancel = Event()
        session = object.__new__(CliProcess)
        session.deadline = Deadline(3, cancel)
        session.process = SimpleNamespace(stdin=BytesIO())
        session.writer = None
        cancel.set()
        with self.assertRaises(ProcessInterrupted) as error:
            session.send(b"private source bytes")
        if session.writer is not None:
            session.writer.join(timeout=1)
        self.assertEqual(error.exception.code, "cancelled")
        self.assertEqual(session.process.stdin.getvalue(), b"")

    def test_strict_proposal_and_reference_schema(self):
        for raw in (
            '{"tasks":[],"delete":true}', '{"tasks":[],"tasks":[]}',
            '{"tasks":[],"document":{"number":null,"sender":null,"issued":"2027-02-29","evidence":"x"}}',
            '{"tasks":[],"no_action_required":"\ud800"}',
            '{"tasks":[{"title":"일","due_date":"2028-02-29","date_status":"none","date_evidence":null}]}',
        ):
            with self.subTest(raw=ascii(raw)), self.assertRaises(claude.ClaudeError):
                claude.parse_receipt(raw)
        self.assertEqual(claude.parse_receipt('{"tasks":[],"no_action_required":"참고용 일정"}')["tasks"], [])


if __name__ == "__main__":
    unittest.main()
