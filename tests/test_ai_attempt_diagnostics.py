"""CR-06/CR-07: per-attempt analysis diagnostics that contain names and counts only."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from schedule_helper import ai_diagnostics as diagnostics
from schedule_helper import ai_trace
from schedule_helper.desktop_store import DesktopStore
from tests.test_codex_registration import RECEIPT, TEXT, THREAD, TURN, ScriptedPipe, complete, item, notice


class AttemptDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "private-workspace.sqlite3"

    def codex_trace(self, *events):
        from schedule_helper import codex_registration as adapter

        trace = ai_trace.AnalysisTrace("codex")
        trace.cli_version = "0.174.0"
        try:
            with ai_trace.active(trace):
                adapter._analyze_synthetic(ScriptedPipe(*events), TEXT)
        except adapter.CodexRegistrationError:
            pass
        return trace

    def test_cr06_unknown_blocking_notification_name_is_in_the_report(self):
        from schedule_helper import codex_registration as adapter

        trace = ai_trace.AnalysisTrace("codex")
        with ai_trace.active(trace), self.assertRaises(adapter.CodexRegistrationError):
            adapter._analyze_synthetic(ScriptedPipe(dict(id=9, method="vendor/new/request", params={}), item(),
                                                    complete()), TEXT)
        self.assertEqual(trace.rejected_name, "vendor/new/request")
        with DesktopStore(self.path) as store:
            diagnostics.record(store, "codex", "analysis", status="isolation", phase="response",
                               isolation_check="response_server_request", rejected_name=trace.rejected_name)
            report = diagnostics.format_report(store)
        self.assertIn("차단한 메시지 · vendor/new/request", report)

    def test_cr06_rejected_name_must_be_a_plain_identifier(self):
        with DesktopStore(self.path) as store:
            diagnostics.record(store, "codex", "analysis", status="isolation", phase="response",
                               isolation_check="response_notification", rejected_name="fixture-private text with spaces")
            report = diagnostics.format_report(store)
        self.assertNotIn("fixture-private", report)
        self.assertNotIn("차단한 메시지", report)

    def test_cr07_attempt_lists_counts_ignored_names_and_results_without_content(self):
        trace = self.codex_trace(
            notice("remoteControl/status/changed", status="disabled"),
            notice("thread/foo/updated", threadId=THREAD, value="fixture-private-value"),
            notice("thread/foo/updated", threadId=THREAD), item(), complete())
        trace.mark("sent")
        trace.mark("received")
        trace.response(json.dumps({"tasks": [{"title": "fixture-private-title"}] * 3}), wire=False)
        trace.set_results(registered=2, review=1)
        trace.mark("done")
        with DesktopStore(self.path) as store:
            self.assertTrue(diagnostics.record_attempt(store, trace, outcome="review_pending"))
        with DesktopStore(self.path) as reopened:
            report = diagnostics.format_report(reopened)
        self.assertIn("최근 분석 시도", report)
        self.assertIn("Codex", report)
        self.assertIn("0.174.0", report)
        self.assertIn("remoteControl/status/changed×1", report)
        self.assertIn("item/completed×1", report)
        self.assertIn("무시한 알림 · thread/foo/updated", report)
        self.assertIn("응답 업무 수 · 3건", report)
        self.assertIn("자동 등록 · 2건", report)
        self.assertIn("확인 대기 · 1건", report)
        self.assertIn("review_pending", report)
        self.assertIn("전체", report)
        for secret in ("fixture-private", RECEIPT[:12]):
            self.assertNotIn(secret, report)

    def test_cr07_rejected_item_counts_by_reason_code(self):
        from schedule_helper.claude import parse_receipt

        raw = json.dumps({"tasks": [
            {"title": "정상 업무", "due_date": None, "date_status": "none", "date_evidence": None},
            {"title": "나쁜 업무", "due_date": "2030-13-45", "date_status": "explicit", "date_evidence": "x"},
            {"title": "시각 문제", "due_date": None, "date_status": "none", "date_evidence": None,
             "due_time": "99:99", "due_time_evidence": "x"}]}, ensure_ascii=False)
        trace = ai_trace.AnalysisTrace("claude-code")
        trace.response(raw, wire=False)
        self.assertEqual(trace.tasks, 3)
        self.assertEqual(sum(trace.rejected.values()), 2)
        self.assertEqual(trace.rejected.get("task_format"), 1)
        self.assertEqual(parse_receipt(raw, lenient=True)["tasks"][0]["title"], "정상 업무")

    def test_cr07_keeps_only_the_last_five_attempts_newest_first(self):
        with DesktopStore(self.path) as store:
            for number in range(7):
                trace = ai_trace.AnalysisTrace("codex")
                trace.cli_version = "0.174.0"
                trace.set_results(registered=number, review=0)
                self.assertTrue(diagnostics.record_attempt(store, trace, outcome="complete"))
            attempts = diagnostics.read_attempts(store)
            report = diagnostics.format_report(store)
        self.assertEqual([entry["registered"] for entry in attempts], [6, 5, 4, 3, 2])
        self.assertNotIn("자동 등록 · 0건", report)
        self.assertIn("자동 등록 · 6건", report)

    def test_cr07_tampered_attempt_storage_is_filtered(self):
        with DesktopStore(self.path) as store:
            store.set_setting("ai_diagnostics:v1:attempts", json.dumps([{
                "engine": "codex", "utc": "2030-01-02T03:04:05.000006Z", "outcome": "complete",
                "counts": {"good/name": 2, "secret text here": 1}, "ignored": ["ok/name", "bad name"],
                "rejected_name": "x" * 500, "cli_version": "evil", "tasks": -4,
                "rejected": {"task_format": 1, "free text": 9}, "durations": {"response": 12, "bogus": 5}}]))
            report = diagnostics.format_report(store)
        self.assertIn("good/name×2", report)
        self.assertIn("ok/name", report)
        for text in ("secret text", "bad name", "evil", "free text", "bogus", "xxxx"):
            self.assertNotIn(text, report)

    def test_cr07_claude_stop_names_stream_and_tool_events(self):
        from tests.test_claude import ClaudeTransportTests
        from schedule_helper import claude

        suite = ClaudeTransportTests("test_isolation_failure_reports_only_the_check_and_keeps_it_visible_until_restart")
        suite.setUp()
        try:
            for mode, expected in (("registration_preflight_unknown", "system/unknown_fixture_event"),
                                   ("tool_block", "assistant/tool_use")):
                with self.subTest(mode=mode), patch.object(claude, "_SESSION", claude._SessionPolicy()):
                    trace = ai_trace.AnalysisTrace("claude-code")
                    with ai_trace.active(trace), self.assertRaises(claude.ClaudeError):
                        suite.call(mode)
                    self.assertEqual(trace.rejected_name, expected)
                    self.assertTrue(trace.counts)
        finally:
            suite.doCleanups()


if __name__ == "__main__":
    unittest.main()
