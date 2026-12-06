import contextlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import ModuleType
import unittest
from unittest.mock import patch

from schedule_helper import claude, subscription_probe as probe
from schedule_helper.claude import ClaudeError, parse_receipt
import schedule_helper_app


class SubscriptionProbeTests(unittest.TestCase):
    def test_auth_probe_passes_shared_connection_budget_or_shorter_user_limit(self):
        for timeout, expected in ((150.0, probe.CONNECTION_TIMEOUT), (5.0, 5.0)):
            with self.subTest(timeout=timeout), patch.object(probe, "check_subscription", return_value="2.1.337") as check:
                probe.run_probe("auth-only", timeout=timeout)
                self.assertEqual(check.call_args.kwargs["timeout"], expected)

    def test_offline_cli_dispatcher_without_console_writes_new_report(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "구독 확인 결과.json"
            arguments = ["ScheduleHelper.exe", "--subscription-check", "--offline", "--report", str(output)]
            with patch.object(sys, "argv", arguments), patch.object(sys, "stdout", None):
                status = schedule_helper_app.run()
            self.assertEqual(status, 0)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["source_cases_attempted"], 0)
            self.assertEqual(report["text"]["valid_receipts"], 20)
            self.assertEqual(report["image"]["valid_receipts"], 5)
            self.assertEqual(report["deadline_details"]["explicit_times"]["correct"], 9)
            with self.assertRaises(FileExistsError):
                probe.write_report(output, {"replace": True})
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), report)
            self.assertEqual(list(output.parent.glob("*.tmp")), [])

    def test_swapped_task_deadlines_are_not_an_exact_case(self):
        case = next(c for c in probe.load_fixtures()[0] if c["id"] == "KO-09")
        parsed = json.loads(probe._fixture_reply(case))
        self.assertTrue(probe._matches_task_deadlines(case, parsed))
        first, second = parsed["tasks"]
        first["title"], second["title"] = second["title"], first["title"]
        self.assertFalse(probe._matches_task_deadlines(case, parsed))

    def test_ko08_current_receipt_forms_and_single_quote_fixture(self):
        case = next(c for c in probe.load_fixtures()[0] if c["id"] == "KO-08")
        one, two = case["expected"]["condition_phrases"]
        fixture = parse_receipt(probe._fixture_reply(case))
        self.assertEqual(fixture["tasks"][0]["condition"], one)
        task = {key: value for key, value in fixture["tasks"][0].items() if key != "condition"}
        examples = {
            "single": ([dict(task, condition=one)], True, 1, 0),
            "array in condition": ([dict(task, condition=[one, two])], False, 0, 0),
            "new conditions key": ([dict(task, conditions=[one, two])], False, 0, 0),
            "duplicated task": ([dict(task, condition=one), dict(task, condition=two)], False, 0, 0),
            "slash-joined": ([dict(task, condition=f"{one} / {two}")], True, 0, 1),
        }
        for name, (tasks, valid, correct, unsupported) in examples.items():
            with self.subTest(form=name):
                raw = json.dumps({"tasks": tasks}, ensure_ascii=False)
                if valid:
                    parsed = parse_receipt(raw)
                    score = probe._deadline_detail_score([case], [(case, parsed)])["grounded_condition_phrases"]
                    self.assertEqual((score["total"], score["correct"], score["missing"], score["unsupported_claims"]),
                                     (2, correct, 2 - correct, unsupported))
                else:
                    with self.assertRaises(ClaudeError):
                        parse_receipt(raw)

    def test_fixed_sample_report_separates_eligible_cases_deadline_rows_and_provider_calls(self):
        status, report = probe.run_probe("offline")
        self.assertEqual(status, 0)
        text, image = report["text"], report["image"]
        self.assertEqual(report["source_cases_attempted"], 0)
        self.assertEqual((text["cases"], text["valid_receipts"], text["readable_document_numbers"],
                          text["matched_document_numbers"]), (20, 20, 17, 17))
        self.assertEqual((text["cases_with_explicit_dates"], text["matched_cases_with_explicit_dates"],
                          text["expected_explicit_deadlines"], text["matched_explicit_deadlines"]), (14, 14, 17, 17))
        self.assertEqual((image["cases"], image["valid_receipts"], image["deadline"]["total"],
                          image["document_number"]["total"]), (5, 5, 3, 4))

    def test_shared_score_does_not_credit_conditions_inside_one_long_grounded_quote(self):
        case = next(c for c in probe.load_fixtures()[0] if c["id"] == "KO-08")
        first, second = case["expected"]["condition_phrases"]
        source = case["document"]
        long_quote = source[source.index(first):source.index(second) + len(second)]
        self.assertIn("2026. 12. 16.까지 변경표를 제출합니다.", long_quote)
        for quote, correct in ((long_quote, 0), (first.replace(" ", "\n"), 1), (second, 1)):
            with self.subTest(quote=quote):
                reply = json.loads(probe._fixture_reply(case))
                reply["tasks"][0]["condition"] = quote
                parsed = parse_receipt(json.dumps(reply, ensure_ascii=False))
                report = probe.score_parsed_fixtures([case], [], {case["id"]: parsed}, {},
                                                     tried_text=1, tried_image=0)
                self.assertEqual(report["deadline_details"]["grounded_condition_phrases"], {
                    "correct": correct, "total": 2, "missing": 2 - correct, "unsupported_claims": 0,
                })

    def test_auth_failure_report_sanitized_and_never_transmits_material(self):
        with (
            patch.object(probe, "check_subscription", side_effect=ClaudeError("auth", "synthetic secret")),
            patch.object(probe, "analyze_receipt") as analyze,
        ):
            status, report = probe.run_probe("live")
        self.assertEqual(status, 3)
        self.assertEqual(report["subscription_check"], "auth")
        self.assertEqual(report["source_cases_attempted"], 0)
        self.assertNotIn("secret", json.dumps(report))
        analyze.assert_not_called()

    def test_windowed_status_request_still_writes_signed_out_report(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "signed-out.json"
            with (
                patch.object(sys, "stdout", None),
                patch.object(probe, "check_subscription", side_effect=ClaudeError("auth")),
            ):
                result = probe.main(["--auth-only", "--report", str(path)])
            self.assertEqual(result, 3)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["subscription_check"], "auth")

    def test_external_cancellation_stops_later_cases_and_keeps_aggregate(self):
        event = Event()
        progress = []

        def cancel_during_case(_text, _images, *, timeout, cancel):
            self.assertIs(cancel, event)
            cancel.set()
            raise ClaudeError("cancelled")

        with (
            patch.object(probe, "check_subscription", return_value="2.1.332"),
            patch.object(probe, "analyze_receipt", side_effect=cancel_during_case) as analyze,
        ):
            result, report = probe.run_probe("live", cancel=event, progress=lambda *value: progress.append(value))
        self.assertEqual(result, 130)
        self.assertTrue(report["cancelled"])
        self.assertEqual(report["source_cases_attempted"], 1)
        self.assertEqual(report["errors"], {"cancelled": 1})
        self.assertEqual(progress, [("auth", 0, 1), ("auth", 1, 1), ("text", 1, 20)])
        analyze.assert_called_once()

    def test_guard_revoked_after_one_send_discards_its_reply_and_stops_the_live_batch(self):
        revoked = False
        sent = []

        def guard():
            if revoked:
                raise ClaudeError(probe.AUTHORIZATION_CHANGED, "시험 설정 변경")

        def send(body, images, *, timeout, cancel, transmission_guard):
            nonlocal revoked
            transmission_guard()
            sent.append((body, images))
            revoked = True
            return '{"tasks":[]}'

        with patch.object(probe, "check_subscription", return_value="2.1.332"), \
                patch.object(probe, "analyze_receipt", side_effect=send):
            result, report = probe.run_probe("live", transmission_guard=guard)
        self.assertEqual(result, 1)
        self.assertEqual(report["status"], probe.AUTHORIZATION_CHANGED)
        self.assertEqual(report["source_cases_attempted"], 1)
        self.assertEqual(report["text"]["valid_receipts"], 0)
        self.assertEqual(len(sent), 1)

    def test_registration_mode_uses_only_first_fixture_and_propagates_failure(self):
        verifier = ModuleType("schedule_helper.registration_probe")
        observed = []

        def verify(case, *, timeout, cancel, progress):
            observed.append((case["id"], timeout, cancel.is_set()))
            return {"source_cases_attempted": 1, "registration": {"verified": False, "status": "mismatch"}}

        verifier.verify_registration = verify
        with (
            patch.dict(sys.modules, {verifier.__name__: verifier}),
            patch.object(probe, "check_subscription", return_value=None),
            contextlib.redirect_stdout(io.StringIO()) as console,
        ):
            result = probe.main(["--registration-only", "--timeout", "10"])
        self.assertEqual(result, 1)
        self.assertEqual(observed, [("KO-01", 10.0, False)])
        self.assertEqual(json.loads(console.getvalue())["registration"]["status"], "mismatch")

    def test_real_registration_verifier_distinguishes_inconclusive_response(self):
        from schedule_helper import registration_probe

        case = probe.load_fixtures()[0][0]

        def empty_reply(*_args, on_source_attempt, **_kwargs):
            on_source_attempt()
            return '{"tasks":[]}'

        with (
            patch.object(registration_probe, "analyze_receipt", side_effect=empty_reply),
            patch.object(registration_probe, "disable_ai_for_session") as disable,
        ):
            report = registration_probe.verify_registration(case, timeout=10.0, cancel=Event())
        self.assertEqual(report, {"source_cases_attempted": 1,
                                  "registration": {"status": "no_proposals", "verified": False,
                                                   "stage": "validation", "receipt_received": True}})
        disable.assert_not_called()

    def test_registration_reports_source_boundary_and_specific_validated_mismatch(self):
        fixture = Path(__file__).with_name("claude_cli_fixture.py").resolve()
        cases = {
            "verified": ("verified", "complete", 1, True, None),
            "verified_reply": ("verified", "complete", 1, True, None),
            "verified_year_end": ("verified", "complete", 1, True, None),
            "prepare_and_send": ("mismatch", "validation", 1, True, ["deadline_evidence"]),
            "preflight_unknown": ("isolation", "preflight", 0, False, None),
            "preflight_tool": ("isolation", "preflight", 0, False, None),
            "preflight_eof": ("cli_error", "preflight", 0, False, None),
            "response_tool": ("isolation", "response", 1, False, None),
            "invalid_receipt": ("invalid_response", "validation", 1, True, None),
            "wrong_date": ("mismatch", "validation", 1, True, ["deadline"]),
            "wrong_title": ("mismatch", "validation", 1, True, ["task_identity"]),
            "wrong_title_negated": ("mismatch", "validation", 1, True, ["task_identity"]),
            "wrong_count": ("mismatch", "validation", 1, True, ["task_count"]),
            "wrong_evidence": ("mismatch", "validation", 1, True, ["deadline_evidence"]),
            "unsupported_details": ("mismatch", "validation", 1, True, ["unexpected_time", "unexpected_condition"]),
        }
        checks = {"preflight_unknown": "stream_event", "preflight_tool": "tool_inventory",
                  "response_tool": "tool_event"}
        for scenario, (status, stage, attempted, received, fields) in cases.items():
            with self.subTest(scenario=scenario), TemporaryDirectory() as location:
                marker = Path(location) / "source_received"

                @contextlib.contextmanager
                def binary(_deadline):
                    yield ([sys.executable, "-I", "-S", str(fixture), f"registration_{scenario}", str(marker)],
                           sys.executable, None)

                with (patch.object(claude, "_verified_binary", binary), patch.object(claude, "_check_policy"),
                      patch.object(claude, "_SESSION", claude._SessionPolicy())):
                    exit_code, report = probe.run_probe("registration-only", timeout=8)
                details = report["registration"]
                self.assertEqual((report["subscription_check"], report["cli_version"]), ("verified", "2.1.309"))
                self.assertEqual((exit_code, details["status"], report["source_cases_attempted"], marker.exists()),
                                 (int(status != "verified"), status, attempted, bool(attempted)))
                self.assertEqual((details["stage"], details["receipt_received"], details.get("mismatch_fields")),
                                 (stage, received, fields))
                self.assertEqual(details.get("isolation_check"), checks.get(scenario))
                self.assertNotIn("보존", json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
