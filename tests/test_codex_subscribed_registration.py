"""A synthetic subscribed app-server stream from connection check through calendar storage."""
from contextlib import nullcontext
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from schedule_helper import codex, codex_capabilities as capability, codex_registration as registration
from schedule_helper._claude_process import Deadline
from schedule_helper.claude import build_source_prompt
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import calendar_entries, resume_analyses
from schedule_helper.planning import PlanningStore
from test_codex_capabilities import MetadataFixture


class SubscribedFixture(MetadataFixture):
    def send(self, data):
        frame = json.loads(data) if data else {}
        if frame.get("method") == "account/read":
            self.output.append({"method": "account/updated", "params": {
                "authMode": "chatgpt", "planType": "plus", "reason": "workspaceRoutingReady"}})
        if frame.get("method") != "turn/start":
            return super().send(data)
        self.frames.append("turn/start")
        self.input_parts = frame["params"]["input"]
        task = dict(title="학과 회의", date_status="none", due_date=None, date_evidence=None,
                    schedule=dict(period_start="2027-01-29", period_end="2027-01-29", period_evidence="2027년 1월 29일"))
        answer = registration._fixture_wire_receipt(json.dumps({"tasks": [task]}))
        self.output.extend([
            {"id": frame["id"], "result": {"turn": {"id": "test-turn", "status": "inProgress", "items": []}}},
            {"method": "model/verification", "params": {"threadId": "thread-one", "turnId": "test-turn",
                                                           "verifications": ["trustedAccessForCyber"]}},
            {"method": "turn/completed", "params": {"threadId": "thread-one", "turn": {
                "id": "test-turn", "status": "completed", "error": None,
                "items": [{"id": "answer", "type": "agentMessage", "phase": "final_answer", "text": answer}]}}},
        ])


class SubscribedRegistrationTests(TestCase):
    def test_response_failure_carries_the_version_of_its_own_verified_process(self):
        from test_codex_registration import ScriptedPipe

        with TemporaryDirectory() as directory:
            pipe = ScriptedPipe({"id": 9, "method": "unrecognized", "params": {}}, thread_already_open=True)
            session = (pipe, "synthetic-thread", 3)
            sent = Mock()
            with (patch.object(codex, "_signed_installation", return_value=nullcontext(Path(directory) / "codex.exe")),
                  patch.object(codex, "_installed_version", return_value=capability.SUPPORTED_VERSION),
                  patch.object(codex, "registration_transport_available", return_value=True),
                  patch("schedule_helper.codex_login.integration_profile", return_value=Path(directory)),
                  patch.object(codex, "restricted_session", return_value=nullcontext(session)),
                  self.assertRaises(registration.CodexRegistrationError) as failure):
                registration.analyze_receipt("합성 일정", transmission_guard=lambda: None, on_source_attempt=sent)
            sent.assert_called_once_with()
            self.assertEqual(failure.exception.code, "isolation")
            self.assertEqual(getattr(failure.exception, "cli_version", None), capability.SUPPORTED_VERSION)

    def test_account_routing_and_model_verification_allow_one_persisted_calendar_event(self):
        original = "2027년 1월 29일 학과 회의 등록해줘"
        body = build_source_prompt("", [original])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            profile = root / "profile"
            profile.mkdir()
            sessions = []
            def process(command, executable, cwd, env, deadline, **options):
                fixture = SubscribedFixture(profile, cwd, subscribed=True)
                sessions.append(fixture)
                return nullcontext(fixture)

            executable = root / "codex.exe"
            transmitted = Mock()
            with (patch.object(capability, "CliProcess", side_effect=process),
                  patch.object(codex, "_installed_version", return_value=capability.SUPPORTED_VERSION),
                  patch.object(codex, "_signed_installation", return_value=nullcontext(executable)),
                  patch.object(codex, "registration_transport_available", return_value=True),
                  patch("schedule_helper.codex_login.integration_profile", return_value=profile)):
                status = codex._integration_status(executable, root, profile, Deadline(5, None))
                self.assertTrue(status.analysis_available, status)
                receipt = registration.analyze_receipt(body, transmission_guard=lambda: None,
                                                       on_source_attempt=transmitted)
            transmitted.assert_called_once_with()
            check, active = sessions
            self.assertNotIn("turn/start", check.frames)
            self.assertEqual(active.frames.count("turn/start"), 1)
            self.assertEqual(active.frames[-2:], ["thread/settings/update", "turn/start"])
            self.assertEqual(active.input_parts, [{"type": "text", "text": body}])
            database = root / "sample.db"
            with DesktopStore(database, product_profile=True) as store:
                source = store.create_source(original)
                self.assertTrue(store.save_receipt(source, receipt, review_mode=1, codex_wire=True))
            with DesktopStore(database, product_profile=True) as reopened:
                resume_analyses(reopened)
                task, = reopened.tasks()
                entries = calendar_entries(reopened, PlanningStore(reopened), 2027, [task], date(2027, 1, 29))
                self.assertEqual(entries["2027-01-29"], [("일정", "학과 회의", task["id"])])
