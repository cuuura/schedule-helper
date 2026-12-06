import json
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from schedule_helper.claude import ClaudeError
from schedule_helper.registration_probe import verify_registration
from schedule_helper.subscription_probe import load_fixtures


class RegistrationCheckTests(TestCase):
    def setUp(self):
        self.case = load_fixtures()[0][0]
        self.cancel = Event()
        self.proposal = dict(title="보존 상자 수량표 제출", due_date="2026-12-11",
                             date_status="explicit", date_evidence="2026. 12. 11.까지")

    def invoke(self):
        def receipt(*_args, on_source_attempt, **_kwargs):
            on_source_attempt()
            return json.dumps({"tasks": [self.proposal]}, ensure_ascii=False)

        with patch("schedule_helper.registration_probe.analyze_receipt", side_effect=receipt) as engine:
            result = verify_registration(self.case, timeout=5, cancel=self.cancel)
        return result, engine

    def test_registration_reopens_without_including_source_or_title_in_report(self):
        report, engine = self.invoke()
        self.assertEqual(report, {"registration": {"status": "verified", "verified": True,
                                                   "stage": "complete", "receipt_received": True},
                                  "source_cases_attempted": 1})
        self.assertEqual(json.loads(engine.call_args.args[0])["materials"], [self.case["document"]])

    def test_wrong_deadline_is_a_failed_measurement(self):
        self.proposal["due_date"] = "2026-12-02"
        report, _ = self.invoke()
        self.assertEqual(report["registration"], {"status": "mismatch", "verified": False, "stage": "validation",
                                                   "receipt_received": True, "mismatch_fields": ["deadline"]})

    def test_cancel_before_source(self):
        self.cancel.set()
        report, engine = self.invoke()
        engine.assert_not_called()
        self.assertEqual(report["source_cases_attempted"], 0)

    def test_isolation_report_contains_only_a_known_check_identifier(self):
        for check, expected in (("tool_inventory", "tool_inventory"), ("private-path", None)):
            error = ClaudeError("isolation", "private-path", isolation_check=check)
            with (self.subTest(check=check),
                  patch("schedule_helper.registration_probe.analyze_receipt", side_effect=error)):
                report = verify_registration(self.case, timeout=5, cancel=self.cancel)
            self.assertEqual(report["source_cases_attempted"], 0)
            self.assertEqual(report["registration"]["status"], "isolation")
            self.assertEqual(report["registration"].get("isolation_check"), expected)
            self.assertNotIn("private-path", json.dumps(report))
