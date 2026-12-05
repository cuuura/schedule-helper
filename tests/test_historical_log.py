import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from schedule_helper.claude import ClaudeError
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.historical_log import draft_history, draft_to_tsv
from schedule_helper.planning import PlanningStore, parse_annual_tsv

ORIGINAL = "2024년 5월 12일\n교육활동 안전 점검 완료.\n기한이 없는 민원 정리."
ROW = dict(title="교육활동 안전 점검", observed="2024-05-12", category="시설",
           anchor="", evidence="교육활동 안전 점검 완료.")


class HistoricalLogTests(unittest.TestCase):
    def test_checked_cli_shape_and_review_transaction(self):
        raw = json.dumps({"observations": [ROW]}, ensure_ascii=False)
        with patch("schedule_helper.historical_log._run_request", return_value=raw) as transport:
            text = draft_history(ORIGINAL)
            self.assertEqual(transport.call_args.args[0], ORIGINAL)
            self.assertEqual(transport.call_args.args[1], ())
        self.assertEqual(parse_annual_tsv(text), [("교육활동 안전 점검", "2024-05-12", "시설", "")])
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "history.db") as store:
            planning = PlanningStore(store)
            ident = planning.start_history_draft(ORIGINAL)
            self.assertTrue(planning.save_history_draft(ident, text))
            self.assertEqual(planning.rows("SELECT * FROM annual_observations"), [])
            self.assertEqual(planning.history_drafts()[0]["original"], ORIGINAL)
            with self.assertRaises(ValueError):
                planning.apply_history_draft(ident, text.replace("시설", "다른 분류"))
            self.assertEqual(planning.apply_history_draft(ident, text), 1)
            with self.assertRaises(ValueError):
                planning.apply_history_draft(ident, text)
            self.assertEqual(len(planning.rows("SELECT * FROM annual_observations")), 1)
            self.assertEqual(store.tasks(), [])

    def test_reject_invented_date_evidence_and_actions(self):
        for unsafe in (dict(ROW, observed="2024-05-13"), dict(ROW, evidence="없는 본문"),
                       dict(ROW, action="COMPLETE"), dict(ROW, observed=None)):
            with self.subTest(unsafe=unsafe), self.assertRaises(ClaudeError):
                draft_to_tsv(ORIGINAL, json.dumps({"observations": [unsafe]}))
        self.assertEqual(parse_annual_tsv(draft_to_tsv(ORIGINAL, '{"observations":[]}')), [])


if __name__ == "__main__":
    unittest.main()
