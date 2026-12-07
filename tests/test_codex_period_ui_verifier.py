import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from schedule_helper.ai_diagnostics import record
from schedule_helper.ai_selection import CODEX, select_engine
from schedule_helper.claude import build_source_prompt
from schedule_helper.codex_capabilities import SUPPORTED_VERSION
from schedule_helper.codex_registration import simulate_fixture_receipt
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import apply_auto
from windows_python import verify_codex_period_ui as verify


class CodexPeriodUiVerifierTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "period.db"
        verify.create(self.database)

    def _allow_codex(self, store):
        select_engine(store, CODEX)
        record(store, CODEX, "connection", status="verified", cli_version=SUPPORTED_VERSION,
               metadata_status="restricted", source_attempted=False)

    def _register_fixture(self, store):
        original = verify.FIXTURE.read_text(encoding="utf-8").strip()
        source_id = store.create_source(original)
        response = {"tasks": [{"title": "1학기 예비수강신청", "due_date": None, "date_status": "none",
                               "date_evidence": None, "schedule": {"period_start": "2027-01-28",
                               "period_end": "2027-01-29", "period_evidence": "2027년 1월 28일부터 1월 29일까지"}}]}
        body = build_source_prompt("", [original])
        receipt = simulate_fixture_receipt(body, (), response=json.dumps(response, ensure_ascii=False))
        revision = store.source(source_id)["revision"]
        self.assertTrue(store.save_receipt(source_id, receipt, expected_revision=revision, review_mode=1, codex_wire=True))
        self.assertEqual(store.replay_receipt(source_id), "applied")
        self.assertEqual(apply_auto(store, source_id), 1)

    def test_readonly_verifier_requires_preflight_and_same_automatic_period(self):
        self.assertEqual(verify.inspect(self.database, "opened"), {"tasks": 0, "sources": 0})
        with self.assertRaisesRegex(ValueError, "selected engine"):
            verify.inspect(self.database, "preflight")
        with DesktopStore(self.database, require_existing=True) as store:
            select_engine(store, CODEX)
            with self.assertRaisesRegex(ValueError, "preflight failed"):
                verify.inspect(self.database, "preflight")
            record(store, CODEX, "connection", status="verified", cli_version=SUPPORTED_VERSION, source_attempted=False)
            with self.assertRaisesRegex(ValueError, "preflight failed"):
                verify.inspect(self.database, "preflight")
            self._allow_codex(store)
            self.assertEqual(verify.inspect(self.database, "preflight")["tasks"], 0)
            self._register_fixture(store)
        registered = verify.inspect(self.database, "registered")
        restarted = verify.inspect(self.database, "restarted")
        self.assertEqual(registered, restarted)
        self.assertEqual((restarted["tasks"], restarted["sources"], restarted["auto_registered"]), (1, 1, 1))
        self.assertEqual((restarted["period_start"], restarted["period_end"], restarted["actual_due"]),
                         ("2027-01-28", "2027-01-29", None))

    def test_verifier_rejects_a_period_replayed_as_a_real_deadline(self):
        with DesktopStore(self.database, require_existing=True) as store:
            self._allow_codex(store)
            self._register_fixture(store)
            store._connection.execute("INSERT INTO task_deadlines(task_id,due_date) VALUES (?,?)",
                                      (store.tasks()[0]["id"], "2027-01-29"))
        with self.assertRaisesRegex(ValueError, "separately from the actual deadline"):
            verify.inspect(self.database, "restarted")

    def test_live_cli_requires_the_disposable_database_lock(self):
        with self.assertRaisesRegex(ValueError, "disposable database lock"):
            verify._require_exe_lock(self.database)
        with patch.object(verify, "database_lock", side_effect=OSError(32, "sharing violation")):
            verify._require_exe_lock(self.database)
