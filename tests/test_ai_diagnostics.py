import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from schedule_helper import ai_diagnostics as diagnostics
from schedule_helper.desktop_store import DesktopStore


class AiDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "private-workspace.sqlite3"

    def test_response_failure_detail_persists_after_a_successful_recheck(self):
        forbidden = "fixture-private-rpc-name-and-parameters"
        with DesktopStore(self.path) as store:
            diagnostics.record(store, "codex", "analysis", status="isolation", phase="response",
                               isolation_check="response_attestation", source_attempted=True, receipt_received=False)
            diagnostics.record(store, "codex", "analysis", status="complete", phase="complete",
                               isolation_check=forbidden, source_attempted=True, receipt_received=True)

        with DesktopStore(self.path) as reopened:
            report = diagnostics.format_report(reopened)
        self.assertIn("[complete]", report)
        self.assertIn("이전 자료 분석 실패 · Codex 분석 응답 차단 [isolation]", report)
        self.assertIn("attestation/generate", report)
        self.assertIn("[response_attestation]", report)
        self.assertIn("등록 응답 수신 · 없음", report)
        self.assertNotIn(forbidden, report)

    def test_last_observation_per_operation_and_engine_survives_reopen(self):
        with DesktopStore(self.path) as store:
            store.set_setting("ai_engine", "claude-code")
            self.assertTrue(diagnostics.record(store, "claude-code", "analysis", status="verified"))
            diagnostics.record(store, "claude-code", "analysis", status="isolation", phase="preflight",
                               isolation_check="tool_inventory", source_attempted=False, receipt_received=False)
            diagnostics.record(store, "claude-code", "registration", status="mismatch", phase="validation",
                               source_attempted=1, receipt_received=True, mismatch_fields=["deadline_evidence"])
            diagnostics.record(store, "claude-code", "connection", status="verified", cli_version="2.1.309")
            diagnostics.record(store, "codex", "connection", status="auth", cli_version="0.176.0-alpha.24",
                               metadata_status="unsupported")

        with DesktopStore(self.path) as reopened:
            self.assertTrue(diagnostics.has_records(reopened, "claude-code"))
            report = diagnostics.format_report(reopened)
            self.assertIn("선택된 AI · Claude Code", report)
            self.assertIn("[isolation]", report)
            self.assertIn("[tool_inventory]", report)
            self.assertIn("[mismatch]", report)
            self.assertIn("[deadline_evidence]", report)
            self.assertIn("[auth]", report)
            self.assertIn("ChatGPT 구독 로그인", report)
            self.assertIn("[unsupported]", report)
            self.assertIn("최근 연결 확인에 기록된 버전 · 2.1.309", report)
            self.assertIn("0.176.0-alpha.24", report)
            self.assertIn("CLI 자료 전송 시도 · 없음", report)
            self.assertIn("CLI 자료 전송 시도 · 있음", report)
            self.assertRegex(report, r"[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z")
            self.assertEqual(report.count("[verified]"), 1)
            self.assertNotIn("0.176.0-alpha.24", diagnostics.format_report(reopened, "claude-code"))
            self.assertEqual(diagnostics.most_recent_engine(reopened), "codex")
            self.assertEqual(reopened.tasks(), [])
            self.assertEqual(reopened.sources(), [])

    def test_restricted_codex_profile_is_in_support_report_after_restart(self):
        with DesktopStore(self.path) as store:
            diagnostics.record(store, "codex", "connection", status="verified", metadata_status="restricted")
        with DesktopStore(self.path) as store:
            self.assertIn("등록 사전 점검 확인 [restricted]", diagnostics.format_report(store, "codex"))

    def test_codex_connection_reasons_keep_fixed_codes_and_provider_label(self):
        with DesktopStore(self.path) as store:
            for status in ("unverified", "unsigned_cli", "login_unverified", "version_unreadable", "unsupported_platform"):
                with self.subTest(status=status):
                    diagnostics.record(store, "codex", "connection", status=status)
                    report = diagnostics.format_report(store, "codex")
                    self.assertIn(f"[{status}]", report)
                    self.assertNotIn("Claude Code", report)

    def test_unknown_connection_version_keeps_previous_observation_labelled(self):
        with DesktopStore(self.path) as store:
            diagnostics.record(store, "claude-code", "connection", status="verified", cli_version="2.1.309")
            diagnostics.record(store, "claude-code", "connection", status="unavailable")
            diagnostics.record(store, "claude-code", "analysis", status="failed")
            report = diagnostics.format_report(store, "claude-code")
        self.assertIn("[unavailable]", report)
        self.assertIn("최근 연결 확인에 기록된 버전 · 2.1.309", report)
        self.assertNotIn("감지한 CLI 버전 · 2.1.309", report)
        self.assertNotIn("[verified]", report)

    def test_rechecks_keep_only_last_failure_per_operation_after_reopen(self):
        with DesktopStore(self.path) as store:
            diagnostics.record(store, "claude-code", "connection", status="auth", phase="connection")
            diagnostics.record(store, "claude-code", "connection", status="isolation", phase="preflight",
                               isolation_check="tool_inventory", source_attempted=False)
            key = diagnostics._key("claude-code", "connection")
            original = json.loads(store.get_setting(key))
            diagnostics.record(store, "claude-code", "connection", status="verified", cli_version="2.1.309")
            diagnostics.record(store, "claude-code", "connection", status="cancelled")
            diagnostics.record(store, "claude-code", "analysis", status="timeout")
            diagnostics.record(store, "claude-code", "analysis", status="complete")
        with DesktopStore(self.path) as reopened:
            report = diagnostics.format_report(reopened, "claude-code")
            current = json.loads(reopened.get_setting(key))
            self.assertNotEqual(current["utc"], original["utc"])
            self.assertEqual(current["last_failure"], original)
            self.assertIn("[cancelled]", report)
            self.assertIn("이전 연결 확인 실패", report)
            self.assertIn(original["utc"], report)
            self.assertIn("[tool_inventory]", report)
            self.assertNotIn("[auth]", report)
            self.assertIn("이전 자료 분석 실패", report)
            self.assertIn("[timeout]", report)

    def test_codex_does_not_show_claude_only_registration_section(self):
        with DesktopStore(self.path) as store:
            report = diagnostics.format_report(store, "codex")
            self.assertNotIn("합성 등록 시험", report)
            self.assertIn("현재 Codex는 빠른 입력 등록만 지원합니다.", report)
            self.assertIn("합성 등록 시험", diagnostics.format_report(store, "claude-code"))

    def test_untrusted_values_stay_out_of_settings_and_export(self):
        private = "C:/Users/private-person/token-123456"
        with DesktopStore(self.path) as store:
            self.assertFalse(diagnostics.record(store, private, "analysis", status="verified"))
            self.assertFalse(diagnostics.record(store, "claude-code", private, status="verified"))
            diagnostics.record(store, "claude-code", "analysis", status=private, phase=private,
                               cli_version="2.1.309-private-person", isolation_check=private,
                               source_attempted=57, receipt_received="yes", metadata_status=private,
                               custom_config_ignored=private, mismatch_fields=[private])
            key = diagnostics._key("claude-code", "analysis")
            stored = json.loads(store.get_setting(key))
            self.assertEqual(set(stored), {"status", "utc"})
            self.assertEqual(stored["status"], "unknown")
            stored.update(phase=private, isolation_check=private, account=private, raw_source=private,
                          cli_version="2.1.309\n" + private, mismatch_fields=[private])
            stored["last_failure"] = dict(stored, status="isolation", cli_version=private)
            store.set_setting(key, json.dumps(stored))
            report = diagnostics.format_report(store)
            self.assertNotIn(private, report)
            self.assertNotIn("2.1.309", report)
            self.assertNotIn(str(self.path), report)
            self.assertIn("[unknown]", report)
            self.assertIn("[isolation]", report)

    def test_unobserved_diagnostics_and_platform_metadata_are_explicit(self):
        with DesktopStore(self.path) as store:
            with patch.object(diagnostics.sys, "platform", "win32"), patch.object(
                diagnostics.sys, "getwindowsversion", create=True,
                return_value=SimpleNamespace(major=6, minor=2, build=9200, platform_version=(10, 0, 26100)),
            ):
                report = diagnostics.format_report(store)
            self.assertIn("운영체제 · Windows 10.0.26100", report)
            self.assertIn("ScheduleHelper", report)
            self.assertIn("선택된 AI · 선택 안 함", report)
            self.assertIn("미관찰", report)
            self.assertIsNone(diagnostics.most_recent_engine(store))
            self.assertFalse(diagnostics.has_records(store, "codex"))

    def test_unavailable_settings_are_best_effort_and_do_not_leak(self):
        with DesktopStore(self.path) as store:
            error = sqlite3.OperationalError("path that never belongs in reports")
            with patch.object(store, "set_setting", side_effect=error):
                self.assertFalse(diagnostics.record(store, "claude-code", "analysis", status="failed"))
            with patch.object(store, "get_setting", side_effect=error):
                self.assertIn("미관찰", diagnostics.format_report(store))


if __name__ == "__main__":
    unittest.main()
