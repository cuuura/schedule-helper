"""SA-02..SA-05 for Claude Code: one-shot `claude -p` calls against a local fixture executable."""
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

from schedule_helper import ai_trace, claude


class ClaudeOneShotTests(unittest.TestCase):
    fixture = Path(__file__).with_name("claude_cli_fixture.py").resolve()
    images = (("image/png", b"\x89PNG\r\n\x1a\n"),)
    source = "한국어 합성 원문"

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.marker = Path(directory.name) / "received"

    def run_cli(self, mode, **options):
        @contextmanager
        def fixture_binary(_deadline):
            yield [sys.executable, "-I", "-S", str(self.fixture), mode, str(self.marker)], sys.executable, None

        with (
            patch.object(claude, "_verified_binary", fixture_binary),
            patch.dict(os.environ, {"ANTHROPIC_API_KEY": "fake-secret", "ANTHROPIC_AUTH_TOKEN": "fake-token",
                                    "OPENAI_API_KEY": "fake-key", "CLAUDE_CODE_OAUTH_TOKEN": "fake-token",
                                    "ANTHROPIC_BASE_URL": "https://example.invalid", "PYTHONPATH": "unsafe-path"}),
        ):
            return claude.analyze_receipt(self.source, self.images, **options)

    def assert_failure(self, mode, code, **options):
        with self.assertRaises(claude.ClaudeError) as error:
            self.run_cli(mode, **options)
        self.assertEqual(error.exception.code, code)
        self.assertNotIn("fake", str(error.exception))
        return error.exception

    def test_sa02_one_call_with_schema_system_prompt_and_restrictions_returns_the_json(self):
        trace = ai_trace.AnalysisTrace("claude-code")
        with ai_trace.active(trace):
            raw = self.run_cli("ok")
        self.assertEqual(claude.parse_receipt(raw)["tasks"][0]["title"], "안전점검표 제출")
        self.assertTrue(self.marker.exists())
        flags = json.loads(self.marker.with_suffix(".args").read_text())
        for expected in ("-p", "--json-schema", "--system-prompt-file", "--tools", "--strict-mcp-config", "--permission-mode",
                         "--no-session-persistence", "--disable-slash-commands"):
            self.assertIn(expected, flags)
        self.assertEqual((trace.command, trace.exit_code, trace.cli_version), ("claude -p", 0, "2.1.332"))
        self.assertIn("--json-schema", trace.flags)
        self.assertNotIn("fake", repr(vars(trace)))

    def test_sa03_noise_around_the_result_is_ignored_and_json_forms_are_read(self):
        for mode in ("noise", "structured", "fenced"):
            trace = ai_trace.AnalysisTrace("claude-code")
            with self.subTest(mode=mode), ai_trace.active(trace):
                raw = self.run_cli(mode)
                self.assertEqual(claude.parse_receipt(raw)["tasks"][0]["due_date"], "2028-05-12")
            if mode == "noise":
                # An informational rate_limit_event, system/*, control_* and stream events never fail the request.
                for kind in ("rate_limit_event", "control_request", "control_response", "stream_event", "system/init"):
                    self.assertIn(kind, trace.counts)
                self.assertIn("assistant", trace.counts)
                self.assertIn("system/fixture-new-event", trace.counts)
                self.assertIn("fixture progress line", trace.stderr)

    def test_sa04_a_failed_request_fails_alone_and_the_next_one_runs(self):
        cases = (("malformed", "invalid_response"), ("empty", "invalid_response"), ("oversized", "invalid_response"),
                 ("limit", "limit"), ("analysis_auth", "auth"), ("analysis_network", "cli_error"),
                 ("analysis_eof", "cli_error"))
        for mode, code in cases:
            with self.subTest(mode=mode):
                self.assert_failure(mode, code)
                self.marker.unlink(missing_ok=True)
                self.assertTrue(claude.parse_receipt(self.run_cli("ok"))["tasks"])
                self.marker.unlink(missing_ok=True)

    def test_sa05_any_cli_version_is_used_and_recorded(self):
        for mode, version in (("old_version", "2.0.1"), ("new_version", "2.9.9"), ("bad_version", None)):
            with self.subTest(mode=mode):
                trace = ai_trace.AnalysisTrace("claude-code")
                with ai_trace.active(trace):
                    self.assertTrue(claude.parse_receipt(self.run_cli(mode if mode != "bad_version" else "ok"))["tasks"])
                self.assertEqual(trace.cli_version, "2.1.332" if mode == "bad_version" else version)

    def test_sa05_an_unknown_optional_flag_is_dropped_and_named_but_a_required_one_updates_guidance(self):
        trace = ai_trace.AnalysisTrace("claude-code")
        with ai_trace.active(trace):
            raw = self.run_cli("unknown_flag:--max-turns")
        self.assertTrue(claude.parse_receipt(raw)["tasks"])
        self.assertEqual(trace.option_problems, ["--max-turns"])
        self.assertNotIn("--max-turns", trace.flags)
        trace = ai_trace.AnalysisTrace("claude-code")
        with ai_trace.active(trace), self.assertRaises(claude.ClaudeError) as error:
            self.run_cli("unknown_flag:--system-prompt-file")
        self.assertEqual(error.exception.code, "unsupported_cli")
        self.assertIn("업데이트", str(error.exception))
        self.assertEqual(trace.option_problems, ["--system-prompt-file"])

    def test_text_size_and_image_limits_stop_before_any_process(self):
        with patch.object(claude, "_verified_binary") as binary:
            for text, images in (("x" * (claude.MAX_INPUT_CHARS + 1), ()), ("", ()), ("\0", ()),
                                 ("본문", (("image/gif", b"GIF89a"),))):
                with self.subTest(text=text[:5]), self.assertRaises(ValueError):
                    claude.analyze_receipt(text, images)
            binary.assert_not_called()

    def test_transmission_guard_blocks_before_source_and_cancel_stops_a_stalled_cli(self):
        def guard():
            raise claude.ClaudeError("auth")

        with self.assertRaises(claude.ClaudeError):
            self.run_cli("ok", transmission_guard=guard)
        self.assertFalse(self.marker.exists())
        cancel = Event()
        Thread(target=lambda: (sleep(1.5), cancel.set()), daemon=True).start()
        started = monotonic()
        self.assert_failure("stall", "cancelled", cancel=cancel, timeout=30)
        self.assertLess(monotonic() - started, 15)
        self.assert_failure("stall", "timeout", timeout=1.5)

    def test_check_subscription_reports_install_and_login_without_a_model_call(self):
        @contextmanager
        def binary_for(mode):
            yield [sys.executable, "-I", "-S", str(self.fixture), mode, str(self.marker)], sys.executable, None

        for mode, code in (("ok", None), ("auth", "auth"), ("auth_exit", "cli_error")):
            with self.subTest(mode=mode), patch.object(claude, "_verified_binary", lambda _d, mode=mode: binary_for(mode)):
                if code is None:
                    self.assertEqual(claude.check_subscription(), "2.1.332")
                else:
                    with self.assertRaises(claude.ClaudeError) as failure:
                        claude.check_subscription()
                    self.assertEqual(failure.exception.code, code)
                self.assertFalse(self.marker.exists())

    def test_removed_session_concepts_are_gone(self):
        for name in ("disable_ai_for_session", "session_block_reason", "ISOLATION_CHECKS", "OFFICIAL_VERSION", "BINARIES"):
            self.assertFalse(hasattr(claude, name), name)


if __name__ == "__main__":
    unittest.main()
