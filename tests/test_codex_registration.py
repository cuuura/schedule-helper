"""SA-01, SA-03..SA-05 for Codex: one-shot `codex exec` calls against a local fixture executable."""
from contextlib import contextmanager
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from schedule_helper import ai_trace, codex, codex_registration as adapter
from schedule_helper.claude import ClaudeError, parse_receipt

TEXT = '{"materials":["합성 공문 · 일정표 제출 기한 2030-03-04"],"user_instruction":""}'
PNG = b'\x89PNG\r\n\x1a\nsynthetic fixture'
RECEIPT = '{"tasks":[{"title":"일정표 제출","due_date":"2030-03-04","date_status":"explicit","date_evidence":"기한 2030-03-04"}]}'
FIXTURE = Path(__file__).with_name("codex_cli_fixture.py").resolve()


class CodexOneShotTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.marker = Path(directory.name) / "received"

    @contextmanager
    def fixture(self, mode, version="0.165.0"):
        @contextmanager
        def installation(_work, _deadline):
            yield Path(sys.executable)

        with (patch.object(codex, "_signed_installation", installation),
              patch.object(codex, "_installed_version", return_value=version),
              patch.object(codex, "_launcher", return_value=([sys.executable, "-I", "-S", str(FIXTURE), mode, str(self.marker)],
                                                           sys.executable)),
              patch.object(adapter, "_stored_credentials_mode", return_value=None)):
            yield

    def call(self, mode, text=TEXT, images=(), **options):
        options.setdefault("transmission_guard", lambda: None)
        with self.fixture(mode, options.pop("version", "0.165.0")):
            return adapter.analyze_receipt(text, images, **options)

    def assert_failure(self, mode, code, **options):
        with self.assertRaises(adapter.CodexRegistrationError) as failure:
            self.call(mode, **options)
        self.assertEqual(failure.exception.code, code)
        return failure.exception

    def test_sa01_one_exec_call_with_schema_instructions_and_stdin_returns_the_wire_json(self):
        trace = ai_trace.AnalysisTrace("codex")
        sent = []
        with ai_trace.active(trace):
            raw = self.call("ok", images=[("image/png", PNG)], on_source_attempt=lambda: sent.append(1))
        self.assertEqual(sent, [1])
        self.assertEqual(adapter.parse_saved_receipt(raw)["tasks"][0]["title"], "안전점검표 제출")
        flags = json.loads(self.marker.with_suffix(".args").read_text(encoding="utf-8"))
        for expected in ("--skip-git-repo-check", "--ephemeral", "-s", "--output-schema", "-o", "-i",
                         "-c:model_instructions_file", "--ignore-user-config", "-c:web_search", "-"):
            self.assertIn(expected, flags)
        self.assertEqual((trace.command, trace.exit_code, trace.cli_version), ("codex exec", 0, "0.165.0"))
        self.assertIn("--output-schema", trace.flags)
        self.assertIn("--disable:shell_tool", trace.flags)
        self.assertNotIn("synthetic", json.dumps(trace.flags))

    def test_sa03_noise_fences_and_stdout_only_answers_are_read_and_stderr_never_carries_source_text(self):
        for mode in ("ok", "fenced", "stdout_only"):
            with self.subTest(mode=mode):
                trace = ai_trace.AnalysisTrace("codex")
                with ai_trace.active(trace):
                    raw = self.call(mode)
                self.assertEqual(adapter.parse_saved_receipt(raw)["tasks"][0]["due_date"], "2028-05-12")
                self.assertIn("fixture progress", trace.stderr)
                self.assertNotIn("합성 공문", trace.stderr)
                self.assertLessEqual(len(trace.stderr), 500)

    def test_only_the_final_answer_file_matters_not_protocol_notifications_or_requests(self):
        trace = ai_trace.AnalysisTrace("codex")
        with ai_trace.active(trace):
            raw = self.call("events")
        self.assertEqual(adapter.parse_saved_receipt(raw)["tasks"][0]["due_date"], "2028-05-12")
        self.assertEqual(trace.exit_code, 0)
        self.assertNotIn("turn/moderationMetadata", repr(vars(trace).get("counts")))

    def test_sa04_a_failed_request_fails_alone_and_the_next_one_runs(self):
        cases = (("auth", "auth"), ("limit", "limit"), ("network", "network"), ("crash", "cli_error"),
                 ("malformed", "invalid_response"), ("empty", "invalid_response"), ("oversized", "invalid_response"))
        for mode, code in cases:
            with self.subTest(mode=mode):
                trace = ai_trace.AnalysisTrace("codex")
                with ai_trace.active(trace):
                    self.assert_failure(mode, code)
                self.assertIsNotNone(trace.exit_code)
                self.marker.unlink(missing_ok=True)
                self.assertTrue(adapter.parse_saved_receipt(self.call("ok"))["tasks"])
                self.marker.unlink(missing_ok=True)

    def test_sa05_any_version_runs_and_is_recorded(self):
        for version in ("0.163.0", "0.174.0", "0.180.0-alpha.2"):
            with self.subTest(version=version):
                trace = ai_trace.AnalysisTrace("codex")
                with ai_trace.active(trace):
                    self.assertTrue(adapter.parse_saved_receipt(self.call("ok", version=version))["tasks"])
                self.assertEqual(trace.cli_version, version)

    def test_sa05_unknown_feature_and_argument_are_dropped_and_named_but_a_required_one_asks_for_an_update(self):
        trace = ai_trace.AnalysisTrace("codex")
        with ai_trace.active(trace):
            self.assertTrue(adapter.parse_saved_receipt(self.call("unknown_feature:browser_use"))["tasks"])
        self.assertEqual(trace.option_problems, ["--disable:browser_use"])
        self.assertNotIn("--disable:browser_use", trace.flags)
        trace = ai_trace.AnalysisTrace("codex")
        with ai_trace.active(trace):
            self.assertTrue(adapter.parse_saved_receipt(self.call("unknown_arg:--ignore-rules"))["tasks"])
        self.assertEqual(trace.option_problems, ["--ignore-rules"])
        trace = ai_trace.AnalysisTrace("codex")
        with ai_trace.active(trace):
            failure = self.assert_failure("unknown_arg:--output-schema", "unsupported_cli")
        self.assertIn("업데이트", str(failure))
        self.assertEqual(trace.option_problems, ["--output-schema"])

    def test_authorization_guard_runs_before_any_process_and_cancel_or_timeout_stop_a_stalled_cli(self):
        calls = []

        def guard():
            calls.append(1)
            raise ValueError("선택이 바뀌었습니다")

        with self.fixture("ok"), self.assertRaisesRegex(ValueError, "선택"):
            adapter.analyze_receipt(TEXT, transmission_guard=guard)
        self.assertEqual(calls, [1])
        self.assertFalse(self.marker.exists())
        self.assert_failure("ok", "authorization_changed", transmission_guard=None)
        cancel = Event()
        Thread(target=lambda: (sleep(1.5), cancel.set()), daemon=True).start()
        started = monotonic()
        self.assert_failure("stall", "cancelled", cancel=cancel, timeout=30)
        self.assertLess(monotonic() - started, 15)
        self.assert_failure("stall", "timeout", timeout=1.5)

    def test_credentials_store_choice_is_read_from_the_users_config_without_other_values(self):
        with TemporaryDirectory() as folder:
            Path(folder, "config.toml").write_text('model = "x"\ncli_auth_credentials_store = "keyring"\n', encoding="utf-8")
            with patch.object(codex, "_environment", return_value={"CODEX_HOME": folder}):
                self.assertEqual(adapter._stored_credentials_mode(), "keyring")
            Path(folder, "config.toml").write_text('cli_auth_credentials_store = "evil"\n', encoding="utf-8")
            with patch.object(codex, "_environment", return_value={"CODEX_HOME": folder}):
                self.assertIsNone(adapter._stored_credentials_mode())

    def test_preflight_only_looks_for_an_installed_cli_on_the_calling_thread(self):
        import types

        self.assertIs(type(adapter.analyze_receipt.preflight), types.FunctionType)
        with TemporaryDirectory() as folder:
            present = Path(folder) / "codex.exe"
            present.touch()
            with patch.object(codex, "registration_transport_available", return_value=True):
                with patch.object(codex, "_candidates", return_value=[Path(folder) / "missing.exe", present]):
                    self.assertIsNone(adapter.analyze_receipt.preflight())
                with patch.object(codex, "_candidates", return_value=[Path(folder) / "missing.exe"]):
                    self.assertEqual(adapter.analyze_receipt.preflight(), "unavailable")
        self.assertIn("Codex CLI", str(adapter.CodexRegistrationError("unavailable")))

    def test_removed_session_concepts_are_gone(self):
        import importlib.util

        self.assertIsNone(importlib.util.find_spec("schedule_helper.codex_capabilities"))
        for name in ("_JsonLines", "_analyze_synthetic", "_PASSIVE", "_REJECTED_METHODS"):
            self.assertFalse(hasattr(adapter, name), name)
        for name in ("open_registration_session", "version_problem", "SUPPORTED_VERSION", "ISOLATION_MESSAGE"):
            self.assertFalse(hasattr(codex, name), name)


class WireReceiptTests(unittest.TestCase):
    def test_reopen_preserves_raw_codex_receipt_until_validation(self):
        from schedule_helper.desktop_store import DesktopStore

        raw = '{"tasks":[],"action":"DELETE_TASK"}'
        with TemporaryDirectory() as folder:
            path = Path(folder) / "work.db"
            with DesktopStore(path) as store:
                source = store.create_source(TEXT)
                self.assertTrue(store.save_receipt(source, raw, codex_wire=True))
            with DesktopStore(path) as reopened:
                pending = reopened._connection.execute("SELECT response,codex_wire FROM ai_registration_receipts").fetchone()
                self.assertEqual(tuple(pending), (raw, 1))
                self.assertEqual(reopened.replay_receipt(source), "rejected")
                self.assertEqual(reopened.tasks(), [])

    def test_wire_schema_requires_all_fields_and_normalizes_only_known_nullable_keys(self):
        def verify_object_rules(value):
            if isinstance(value, dict):
                if value.get('type') == 'object':
                    self.assertEqual(set(value['properties']), set(value['required']))
                    self.assertIs(value['additionalProperties'], False)
                for child in value.values():
                    verify_object_rules(child)
            elif isinstance(value, list):
                for child in value:
                    verify_object_rules(child)

        verify_object_rules(adapter._receipt_schema())
        wire = json.loads(adapter._fixture_wire_receipt(RECEIPT))
        self.assertIsNone(wire['document'])
        self.assertIsNone(wire['no_action_required'])
        self.assertIsNone(wire['tasks'][0]['schedule'])
        self.assertEqual(adapter.simulate_fixture_receipt(TEXT, [('image/png', PNG)], response=RECEIPT),
                         adapter._fixture_wire_receipt(RECEIPT))
        for key in ('document', 'surprise'):
            changed = dict(wire)
            if key in changed:
                del changed[key]
            else:
                changed[key] = None
            with self.subTest(key=key), self.assertRaises(adapter.CodexRegistrationError):
                adapter.parse_saved_receipt(json.dumps(changed))
        self.assertEqual(parse_receipt(RECEIPT)['tasks'][0]['title'], '일정표 제출')

    def test_reference_only_keeps_non_null_document_and_reason(self):
        raw = json.dumps({'tasks': [], 'document': {'number': '합성-1', 'sender': None, 'issued': None,
                                                    'evidence': '문서번호: 합성-1'},
                          'no_action_required': '별도 업무 없이 참고'}, ensure_ascii=False)
        self.assertEqual(adapter.parse_saved_receipt(adapter.simulate_fixture_receipt(TEXT, response=raw)), json.loads(raw))

    def test_synthetic_check_rejects_unusable_input_and_malformed_answers(self):
        with self.assertRaises(ValueError):
            adapter.simulate_fixture_receipt('', response=RECEIPT)
        with self.assertRaises(adapter.CodexRegistrationError):
            adapter.simulate_fixture_receipt(TEXT, response='{"tasks":"x"}')


if __name__ == "__main__":
    unittest.main()
