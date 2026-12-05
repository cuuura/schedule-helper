import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, mock

from schedule_helper import quality_runner
from schedule_helper.claude import ClaudeError
from schedule_helper.field_quality import score_files


class FieldCaptureTests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.manifest = self.root / "materials.json"
        self.output = self.root / "receipts.json"
        version = mock.patch.object(quality_runner, "check_subscription", return_value="2.1.332")
        self.version = version.start()
        self.addCleanup(version.stop)
        send = mock.patch.object(quality_runner, "analyze_receipt")
        self.send = send.start()
        self.addCleanup(send.stop)

    def write_manifest(self, records):
        self.manifest.write_text(json.dumps({"schema_version": 1, "provenance": "real_redacted",
                                             "notices": records}, ensure_ascii=False), encoding="utf-8")

    def capture(self, **arguments):
        return quality_runner.capture(self.manifest, self.output, confirm_deidentified=True, **arguments)

    def receipts(self):
        return json.loads(self.output.read_text(encoding="utf-8"))["runs"][0]["receipts"]

    def test_explicit_opt_in_and_preflight_all_cases_before_any_engine_calls(self):
        self.write_manifest([{"id": "N001", "text": "교육 행사 운영 안내"}])
        with self.assertRaises(ValueError):
            quality_runner.capture(self.manifest, self.output)
        self.write_manifest([{"id": "N001", "text": "교육 행사 운영 안내"},
                             {"id": "N002", "images": ["../external.png"]}])
        with self.assertRaises(ValueError):
            self.capture()
        self.write_manifest([{"id": "N001", "text": "교육 행사 운영 안내", "expected": {"tasks": []}}])
        with self.assertRaises(ValueError):
            self.capture()
        self.version.assert_not_called()
        self.send.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_cancelled_batch_keeps_raw_response_and_resumes_remaining_cases(self):
        image = Path(__file__).parent.parent / "poc2_fixtures" / "table.png"
        original_bytes = image.read_bytes()
        (self.root / "case.png").write_bytes(original_bytes)
        self.write_manifest([{"id": "N001", "text": "교육 행사 운영 안내", "images": ["case.png"]},
                             {"id": "N002", "text": "팀별 점검 사항"},
                             {"id": "N003", "text": "참고 자료"}])
        raw = ' { "tasks" : [] } \n'
        cancel = Event()
        progress = []

        def analyse(prompt, attachments, *, timeout, cancel, required_version):
            if json.loads(prompt)["materials"] == ["팀별 점검 사항"]:
                cancel.set()
            return raw

        self.send.side_effect = analyse
        result = self.capture(cancel=cancel, progress=lambda done, total: progress.append((done, total)))
        self.assertEqual(result, quality_runner.CaptureResult("cancelled", 1, 3))
        self.assertEqual(progress, [(1, 3)])
        self.assertEqual(self.receipts(), [{"id": "N001", "response": raw}])
        prompt, attachments = self.send.call_args_list[0].args
        self.assertEqual(json.loads(prompt), {"user_instruction": "", "materials": ["교육 행사 운영 안내"]})
        self.assertEqual(attachments, (("image/png", original_bytes),))
        self.assertEqual(self.send.call_args_list[0].kwargs["required_version"], "2.1.332")

        cancel.clear()
        self.send.reset_mock(side_effect=True)
        self.send.return_value = '{"tasks":[]}'
        result = self.capture(cancel=cancel)
        self.assertEqual(result, quality_runner.CaptureResult("complete", 3, 3))
        self.assertEqual([item["id"] for item in self.receipts()], ["N001", "N002", "N003"])
        self.assertEqual(self.receipts()[0]["response"], raw)
        self.assertEqual([json.loads(call.args[0])["materials"] for call in self.send.call_args_list],
                         [["팀별 점검 사항"], ["참고 자료"]])
        self.send.reset_mock()
        self.version.reset_mock()
        self.assertEqual(self.capture(), result)
        self.send.assert_not_called()
        self.version.assert_not_called()

    def test_partial_checkpoint_rejects_different_sources_and_cli_versions(self):
        self.write_manifest([{"id": "N001", "text": "먼저 저장할 원문"}, {"id": "N002", "text": "다음 원문"}])
        self.send.side_effect = ['{"tasks":[]}', ClaudeError("limit")]
        self.assertEqual(self.capture(), quality_runner.CaptureResult("limit", 1, 2))
        previous = self.output.read_bytes()
        self.send.reset_mock()
        self.version.reset_mock()
        self.write_manifest([{"id": "N001", "text": "변경 원문"}, {"id": "N002", "text": "다음 원문"}])
        with self.assertRaisesRegex(ValueError, "자료 목록"):
            self.capture()
        self.version.assert_not_called()
        self.write_manifest([{"id": "N001", "text": "먼저 저장할 원문"}, {"id": "N002", "text": "다음 원문"}])
        self.version.return_value = "2.1.333"
        with self.assertRaisesRegex(ValueError, "CLI 버전"):
            self.capture()
        self.send.assert_not_called()
        self.assertEqual(self.output.read_bytes(), previous)

    def test_actual_invalid_reply_remains_available_to_the_offline_scorer(self):
        self.write_manifest([{"id": "N001", "text": "행사 운영 안내"}, {"id": "N002", "text": "다른 공문"}])
        self.send.return_value = '{"not_a_product_receipt":[]}'
        with mock.patch.object(quality_runner, "disable_ai_for_session") as blocked:
            self.assertEqual(self.capture(), quality_runner.CaptureResult("invalid_response", 1, 2))
        blocked.assert_called_once_with("invalid_response")
        self.send.assert_called_once()
        self.assertEqual(self.receipts(), [{"id": "N001", "response": '{"not_a_product_receipt":[]}'}])

    def test_valid_checkpoint_works_with_offline_comparison(self):
        self.write_manifest([{"id": "N001", "text": "행사 운영 참고용 안내"}])
        self.send.return_value = '{"tasks":[],"no_action_required":"참고용 안내"}'
        self.assertEqual(self.capture(), quality_runner.CaptureResult("complete", 1, 1))
        labels = self.root / "labels.json"
        annotations = [{"id": f"N{index:03}", "expected": {"outcome": "reference_only", "tasks": [], "document": None}}
                       for index in range(1, 51)]
        labels.write_text(json.dumps({"schema_version": 1, "provenance": "real_redacted", "notices": annotations}),
                          encoding="utf-8")
        report = score_files(labels, self.output)["groups"][0]
        self.assertEqual(report["version"], "2.1.332")
        self.assertEqual(report["coverage"]["valid"], 1)
        self.assertEqual(report["coverage"]["missing"], 49)

    def test_uncommitted_checkpoint_failure_preserves_completed_receipts(self):
        self.write_manifest([{"id": "N001", "text": "행사 안내"}, {"id": "N002", "text": "다른 공문"}])
        self.send.side_effect = ['{"tasks":[]}', ClaudeError("timeout")]
        self.assertEqual(self.capture(), quality_runner.CaptureResult("timeout", 1, 2))
        previous = self.output.read_bytes()
        self.send.side_effect = None
        self.send.return_value = '{"tasks":[]}'
        with mock.patch.object(quality_runner.os, "replace", side_effect=OSError("simulated write problem")):
            with self.assertRaisesRegex(OSError, "simulated write problem"):
                self.capture()
        self.assertEqual(self.output.read_bytes(), previous)
        self.assertEqual(list(self.root.glob(".schedule-quality-*")), [])
