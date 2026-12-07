import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from schedule_helper import claude, codex, codex_registration
from windows_python import live_registration_acceptance as qa


class LiveRegistrationAcceptanceTests(unittest.TestCase):
    @staticmethod
    def reply(title="보존 상자 수량표 제출", due="2026-12-11", evidence="2026. 12. 11.까지"):
        return json.dumps({"tasks": [{"title": title, "due_date": due, "date_status": "explicit",
                                     "date_evidence": evidence}]}, ensure_ascii=False)

    def claude_case(self, raw):
        def analyze(text, images, *, timeout, cancel, required_version, on_source_attempt):
            self.assertEqual(required_version, "2.1.309")
            self.assertFalse(images)
            self.assertIn("보존 상자 수량표", json.loads(text)["materials"][0])
            on_source_attempt()
            return raw

        with (patch.object(qa, "_is_windows", return_value=True),
              patch.object(qa, "_cases", return_value=qa._cases()[:1]),
              patch.object(claude, "check_subscription", return_value="2.1.309"),
              patch.object(claude, "analyze_receipt", side_effect=analyze) as adapter):
            status, report = qa.run("claude-code", allow_synthetic_transmission=True)
        adapter.assert_called_once()
        return status, report

    def test_claude_response_saves_before_replay_and_calendar_survives_reopen(self):
        status, report = self.claude_case(self.reply())
        self.assertEqual((status, report["status"], report["live_receipts"]), (0, "verified", 1))
        case = report["cases"][0]
        self.assertTrue(case["receipt_reopened"] and case["sources_verified"] and case["idempotent"])
        self.assertEqual(case["calendar_deadlines"], ["2026-12-11"])
        self.assertNotIn("보존 상자", json.dumps(report, ensure_ascii=False))

    def test_valid_but_wrong_due_never_enters_calendar(self):
        status, report = self.claude_case(self.reply(due="2026-12-02"))
        self.assertNotEqual(status, 0)
        case = report["cases"][0]
        self.assertEqual((case["status"], case["receipt_reopened"], case["registered"],
                          case["calendar_deadlines"]), ("proposal_mismatch", True, 0, []))

    def test_release_report_distinguishes_isolation_before_and_after_source(self):
        def denied(*_args, on_source_attempt, **_kwargs):
            if sent:
                on_source_attempt()
            raise claude.ClaudeError("isolation", isolation_check="tool_event")

        for sent in (False, True):
            with (self.subTest(sent=sent), patch.object(qa, "_is_windows", return_value=True),
                  patch.object(claude, "check_subscription", return_value="2.1.309"),
                  patch.object(claude, "analyze_receipt", side_effect=denied)):
                status, report = qa.run("claude-code", suite="period", allow_synthetic_transmission=True)
            self.assertEqual((status, report["status"], report["source_attempted"], report["live_receipts"]),
                             (1, "failed", 1, 0) if sent else (2, "blocked", 0, 0))
            self.assertEqual(report["cases"][0]["isolation_check"], "tool_event")

    def test_captures_use_the_reviewed_date_and_require_distinct_mixed_groups(self):
        table, pages, mixed = qa._cases()[1:]
        table_claim = dict(title="장비 점검표 제출", due_date="2026-12-11", date_status="explicit",
                           date_evidence="2026년 12월 11일")
        pages_claim = dict(title="자료 제출", due_date="2026-12-18", date_status="explicit",
                           date_evidence="2026년 12월 18일")
        claims = iter(([table_claim], [pages_claim], [table_claim, pages_claim]))

        def analyze(text, images, **options):
            self.assertEqual(json.loads(text)["materials"], [])
            self.assertIn(len(images), (1, 2, 3))
            options["on_source_attempt"]()
            return json.dumps({"tasks": next(claims)}, ensure_ascii=False)

        with (patch.object(qa, "_is_windows", return_value=True),
              patch.object(qa, "_cases", return_value=(table, pages, mixed)),
              patch.object(claude, "check_subscription", return_value="2.1.309"),
              patch.object(claude, "analyze_receipt", side_effect=analyze)):
            status, report = qa.run("claude-code", allow_synthetic_transmission=True)
        self.assertNotEqual(status, 0)
        first, second, mixed = report["cases"]
        self.assertEqual([first["status"], second["status"], mixed["status"]],
                         ["verified", "verified", "grouping_mismatch"])
        self.assertEqual([first["reviewed_image_dates"], second["reviewed_image_dates"],
                          mixed["reviewed_image_dates"]], [1, 1, 2])
        self.assertEqual(mixed["calendar_deadlines"], ["2026-12-11", "2026-12-18"])
        self.assertEqual((mixed["expected_groups"], mixed["actual_groups"]), (2, 1))

    def test_codex_auth_success_cannot_bypass_analysis_hold(self):
        connection = codex.CodexStatus(True, True, "0.176.0-alpha.24", "private text",
                                       metadata_status="unsupported")
        with (patch.object(qa, "_is_windows", return_value=True),
              patch.object(codex, "check_subscription", return_value=connection),
              patch.object(codex, "registration_transport_available", return_value=False),
              patch.object(codex_registration, "analyze_receipt") as adapter,
              patch.object(codex_registration, "simulate_fixture_receipt") as simulation):
            status, report = qa.run("codex", allow_synthetic_transmission=True)
        adapter.assert_not_called()
        simulation.assert_not_called()
        self.assertNotEqual(status, 0)
        self.assertEqual((report["status"], report["cause"], report["source_attempted"], report["live_receipts"]),
                         ("blocked", "isolation", 0, 0))
        self.assertNotIn("private text", json.dumps(report))

    def test_codex_preflight_protocol_stage_is_reported_before_any_source_attempt(self):
        connection = codex.CodexStatus(True, True, codex.SUPPORTED_VERSION, "verified", analysis_available=True)
        failure = codex_registration.CodexRegistrationError("isolation_unverified", isolation_check="protocol_account")
        with (patch.object(qa, "_is_windows", return_value=True),
              patch.object(codex, "check_subscription", return_value=connection),
              patch.object(codex, "registration_transport_available", return_value=True),
              patch.object(codex_registration, "analyze_receipt", side_effect=failure)):
            code, report = qa.run("codex", suite="period", allow_synthetic_transmission=True)
        self.assertEqual((code, report["cause"], report["source_attempted"]), (2, "isolation_unverified", 0))
        self.assertEqual(report["cases"][0]["isolation_check"], "protocol_account")

    def test_period_suite_for_enabled_codex_preserves_both_calendar_endpoints(self):
        connection = codex.CodexStatus(True, True, codex.SUPPORTED_VERSION, "private text", analysis_available=True)
        receipt = {"tasks": [dict(title="1학기 예비수강신청", due_date=None, date_status="none", date_evidence=None,
                                  schedule=dict(period_start="2027-01-28", period_end="2027-01-29",
                                                period_evidence="2027년 1월 28일부터 1월 29일까지"))]}

        def analyze(text, images, *, timeout, cancel, transmission_guard, on_source_attempt, required_version):
            self.assertEqual(required_version, connection.version)
            self.assertIn("2027년 1월 28일부터 1월 29일까지", json.loads(text)["materials"][0])
            self.assertFalse(images)
            transmission_guard()
            on_source_attempt()
            return codex_registration.simulate_fixture_receipt(text, images, response=json.dumps(receipt))

        with (patch.object(qa, "_is_windows", return_value=True),
              patch.object(codex, "check_subscription", return_value=connection),
              patch.object(codex, "registration_transport_available", return_value=True),
              patch.object(codex_registration, "analyze_receipt", side_effect=analyze) as adapter,
              patch.object(qa.DesktopStore, "approve", side_effect=AssertionError("Period trial requested manual approval"))):
            status, report = qa.run("codex", suite="period", allow_synthetic_transmission=True)
        adapter.assert_called_once()
        self.assertEqual((status, report["status"], report["source_attempted"], report["live_receipts"]),
                         (0, "verified", 1, 1))
        case = report["cases"][0]
        self.assertEqual((case["review_mode"], case["auto_registered"], case["registered"]), ("risk", 1, 1))
        self.assertTrue(case["receipt_reopened"] and case["sources_verified"] and case["idempotent"])
        self.assertTrue(case["period_evidence_verified"])
        self.assertEqual(case["calendar_period"], {"start": "2027-01-28", "end": "2027-01-29"})
        self.assertEqual(case["calendar_deadlines"], [])

    def test_period_suite_reports_pending_review_after_policy_tightens(self):
        product_apply_auto = qa.apply_auto

        def analyze(*args, on_source_attempt, **options):
            on_source_attempt()
            return json.dumps({"tasks": [dict(title="1학기 예비수강신청", due_date=None, date_status="none", date_evidence=None,
                                              schedule=dict(period_start="2027-01-28", period_end="2027-01-29",
                                                            period_evidence="2027년 1월 28일부터 1월 29일까지"))]})

        modes = []

        def select_conservative_mode(store, source):
            modes.append(qa.registration_review_mode(store))
            qa.set_review_mode(store, "confirm")
            return product_apply_auto(store, source)

        with (patch.object(qa, "_is_windows", return_value=True),
              patch.object(claude, "check_subscription", return_value="2.1.309"),
              patch.object(claude, "analyze_receipt", side_effect=analyze),
              patch.object(qa, "apply_auto", side_effect=select_conservative_mode),
              patch.object(qa.DesktopStore, "approve", side_effect=AssertionError("Period trial requested manual approval"))):
            status, report = qa.run("claude-code", suite="period", allow_synthetic_transmission=True)
        case = report["cases"][0]
        self.assertEqual(modes, [1, 0])
        self.assertEqual((status, case["status"], case["review_mode"], case["auto_registered"], case["registered"]),
                         (1, "review_required", "risk", 0, 0))
        self.assertTrue(case["receipt_reopened"])

    def test_cli_does_not_contact_engines_without_windows_and_opt_in(self):
        with TemporaryDirectory() as folder, patch.object(claude, "check_subscription") as auth:
            output = Path(folder) / "result.json"
            args = ["--engine", "claude-code", "--report", str(output)]
            with patch.object(qa, "_is_windows", return_value=True):
                code = qa.main(args)
            self.assertNotEqual(code, 0)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["cause"], "consent_required")
            with patch.object(qa, "_is_windows", return_value=False):
                output.unlink()
                code = qa.main([*args, "--allow-synthetic-transmission"])
            self.assertNotEqual(code, 0)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["cause"], "windows_required")
        auth.assert_not_called()


if __name__ == "__main__":
    unittest.main()
