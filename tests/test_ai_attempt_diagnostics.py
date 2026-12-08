"""SA-08: per-attempt diagnostics with command names, timings, exit code and a source-free stderr summary."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from schedule_helper import ai_cli, ai_diagnostics as diagnostics, ai_trace
from schedule_helper.desktop_store import DesktopStore


class AttemptDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "private-workspace.sqlite3"

    @staticmethod
    def finished_trace(engine="codex", command="codex exec"):
        trace = ai_trace.AnalysisTrace(engine)
        trace.cli_version = "0.174.0"
        trace.command_kind(command)
        trace.command_flags(["exec", "--skip-git-repo-check", "-c:model_instructions_file", "--disable:shell_tool", "-s"])
        trace.option_problem("--ignore-rules")
        trace.exit_status(0, "warning: fixture notice")
        trace.mark("sent")
        trace.mark("received")
        trace.response(json.dumps({"tasks": [{"title": "fixture-private-title"}] * 3}), wire=False)
        trace.set_results(registered=2, review=1)
        trace.mark("done")
        return trace

    def test_sa08_attempt_lists_command_flags_exit_stderr_timings_and_counts_without_content(self):
        trace = self.finished_trace()
        with DesktopStore(self.path) as store:
            self.assertTrue(diagnostics.record_attempt(store, trace, outcome="review_pending", source_attempted=True))
        with DesktopStore(self.path) as reopened:
            report = diagnostics.format_report(reopened)
        self.assertIn("최근 분석 시도", report)
        for expected in ("Codex", "0.174.0", "실행 · codex exec", "--skip-git-repo-check", "--disable:shell_tool",
                         "-c:model_instructions_file", "CLI가 받아들이지 않은 옵션 · --ignore-rules", "종료 코드 · 0",
                         "warning: fixture notice", "응답 업무 수 · 3건", "자동 등록 · 2건", "확인 대기 · 1건",
                         "review_pending", "전체", "CLI 자료 전송 시도 · 있음"):
            self.assertIn(expected, report)
        self.assertNotIn("fixture-private", report)

    def test_attempt_flags_never_carry_option_values(self):
        trace = ai_trace.AnalysisTrace("codex")
        trace.command_flags(["--output-schema", "C:/Users/private/schema.json", "synthetic source text", "-c:ok_key"])
        self.assertEqual(trace.flags, ["--output-schema", "-c:ok_key"])
        option = ai_cli.Option(("-c", 'model_instructions_file="C:/Users/private/x.txt"'), ("model_instructions_file",))
        self.assertEqual(option.label, "-c:model_instructions_file")
        option = ai_cli.Option(("-c", "no key here, free text"), ("x",))
        self.assertEqual(option.label, "-c")

    def test_stderr_summary_drops_lines_that_repeat_source_text_and_is_capped(self):
        source = '{"materials":["합성 공문 · 제출 기한 2030-03-04 까지 안전점검표를 제출하십시오"],"user_instruction":""}'
        stderr = ("workdir: fixture\nuser\n" + source + "\n제출 기한 2030-03-04 까지 안전점검표를 제출하십시오\n"
                  + "fixture progress\n" + "x" * 900).encode("utf-8")
        summary = ai_cli.summarize_stderr(stderr, source)
        self.assertNotIn("합성 공문", summary)
        self.assertNotIn("안전점검표", summary)
        self.assertIn("fixture progress", summary)
        self.assertIn("[원문과 겹치는 줄 생략]", summary)
        self.assertLessEqual(len(summary), 500)

    def test_keeps_only_the_last_five_attempts_newest_first(self):
        with DesktopStore(self.path) as store:
            for number in range(7):
                trace = ai_trace.AnalysisTrace("claude-code")
                trace.cli_version = "2.1.311"
                trace.set_results(registered=number, review=0)
                self.assertTrue(diagnostics.record_attempt(store, trace, outcome="complete"))
            attempts = diagnostics.read_attempts(store)
            report = diagnostics.format_report(store)
        self.assertEqual([entry["registered"] for entry in attempts], [6, 5, 4, 3, 2])
        self.assertIn("자동 등록 · 6건", report)
        self.assertNotIn("자동 등록 · 0건", report)

    def test_tampered_attempt_storage_is_filtered(self):
        with DesktopStore(self.path) as store:
            store.set_setting("ai_diagnostics:v1:attempts", json.dumps([{
                "engine": "codex", "utc": "2030-01-02T03:04:05.000006Z", "outcome": "complete",
                "command": "claude -p", "flags": ["--ok", "secret text here"], "option_problems": ["bad flag", "--fine"],
                "exit_code": "0", "stderr": "line\x00with control", "counts": {"good/name": 2, "secret text": 1},
                "cli_version": "evil", "tasks": -4, "rejected": {"task_format": 1, "free text": 9},
                "durations": {"response": 12, "bogus": 5}}]))
            report = diagnostics.format_report(store)
        self.assertIn("--ok", report)
        self.assertIn("--fine", report)
        self.assertIn("good/name×2", report)
        self.assertIn("linewith control", report)
        for text in ("secret text", "bad flag", "evil", "free text", "bogus"):
            self.assertNotIn(text, report)

    def test_unsupported_response_outcome_codes_stay_in_the_fixed_list(self):
        with DesktopStore(self.path) as store:
            trace = ai_trace.AnalysisTrace("codex")
            self.assertFalse(diagnostics.record_attempt(store, trace, outcome="not a status"))
            self.assertFalse(diagnostics.record_attempt(store, ai_trace.AnalysisTrace("other"), outcome="complete"))
            self.assertEqual(diagnostics.read_attempts(store), [])


if __name__ == "__main__":
    unittest.main()
