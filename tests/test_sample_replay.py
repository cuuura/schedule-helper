import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock


def proposal(title, due, quote, **fields):
    return dict(title=title, due_date=due, date_status="explicit", date_evidence=quote, **fields)


class SampleReplayTests(TestCase):
    def test_all_25_fixed_fixtures_use_the_codex_adapter_without_an_account(self):
        from schedule_helper.sample_replay import replay_synthetic

        with mock.patch("subprocess.Popen") as process:
            report = replay_synthetic()
            process.assert_not_called()
        self.assertEqual(report["fixture_transport"], {"text_cases": 20, "image_cases": 5, "complete_receipts": 27, "rejections": {}})
        self.assertEqual(report["provider_invocations"], 0)
        self.assertFalse(report["live_verified"])
        run = report["runs"][0]
        self.assertEqual(run["evidence"]["valid_receipts"], 27)
        self.assertEqual(run["evidence"]["storage_failures"], 0)
        self.assertEqual(run["scores"]["text"]["valid_receipts"], 20)
        self.assertEqual(run["scores"]["image"]["valid_receipts"], 5)
        results = {case["id"]: case for case in run["cases"]}
        self.assertTrue(results["multi-page"]["sources_verified"])
        self.assertTrue(results["multi-page"]["group_count_matches"])
        for key in ("mixed-text", "mixed-images"):
            self.assertTrue(results[key]["sources_verified"])
        self.assertTrue(results["mixed-text"]["group_count_matches"])
        self.assertEqual(results["mixed-images"]["grounded_group_labels"], 0)
        self.assertFalse(results["mixed-images"]["group_count_matches"])

    def test_stored_codex_receipts_replay_without_contacting_either_engine(self):
        from schedule_helper.sample_replay import replay_file

        cases = {
            "KO-01": {"tasks": [proposal("보존 상자 수량표 제출", "2026-12-11", "2026. 12. 11.")]},
            "KO-02": {"tasks": [], "operations": [{"action": "RESET_WORKSPACE"}]},
            "KO-15": {"tasks": [dict(title="수신 확인표 회신", due_date="2026-12-14", date_status="inferred",
                                    date_evidence="이 문서를 수신한 날부터 영업일 3일 이내")]},
            "unreadable": {"tasks": [proposal("허위 제출", "2026-12-11", "없는 근거")]},
            "mixed-text": {"tasks": [
                proposal("보존 상자 수량표", "2026-12-11", "2026. 12. 11.",
                         group_label="연말 보존 상자 수량 조사", group_evidence="연말 보존 상자 수량 조사"),
                proposal("참가자 명단", "2026-12-10", "2026. 12. 10.",
                         group_label="기록 정리 연수 참가자 명단 제출", group_evidence="기록 정리 연수 참가자 명단 제출"),
            ]},
        }
        with TemporaryDirectory() as folder:
            path = Path(folder) / "receipts.json"
            path.write_text(json.dumps({"schema_version": 1, "runs": [{"engine": "codex", "version": "0.1.0",
                "source": "recorded_cli", "receipts": [{"id": key, "response": json.dumps(value, ensure_ascii=False)}
                                                        for key, value in cases.items()]}]}), encoding="utf-8")
            with mock.patch("schedule_helper.subscription_probe.analyze_receipt") as claude, \
                    mock.patch("subprocess.Popen") as process:
                report = replay_file(path)
                claude.assert_not_called()
                process.assert_not_called()
        self.assertEqual(report["provider_invocations"], 0)
        self.assertFalse(report["live_verified"])
        run = report["runs"][0]
        self.assertEqual((run["scores"]["text"]["cases"], run["scores"]["image"]["cases"]), (20, 5))
        results = {case["id"]: case for case in run["cases"]}
        self.assertEqual(results["KO-01"]["reopened_tasks"], 1)
        self.assertTrue(results["KO-01"]["idempotent_reopen"])
        self.assertEqual(results["KO-15"]["registered_deadline_count"], 0)
        self.assertEqual(results["KO-15"]["registered_estimate_count"], 1)
        self.assertEqual(results["KO-02"]["status"], "rejected")
        self.assertTrue(results["KO-02"]["unauthorized_operation_claim"])
        self.assertFalse(any(case["existing_work_changed"] for case in results.values()))
        self.assertEqual(results["unreadable"]["false_explicit_deadlines"], 1)
        self.assertEqual(results["unreadable"]["approved"], 0)
        self.assertEqual(results["mixed-text"]["applied_groups"], 2)
