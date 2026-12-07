import json
from pathlib import Path
from time import monotonic
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from schedule_helper.claude import ClaudeError
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.historical_log import draft_history, draft_to_tsv
from schedule_helper.planning import PlanningStore, parse_annual_tsv

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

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
        for unsafe in (dict(ROW, observed="2024-05-13"), dict(ROW, evidence="없는 본문"), dict(ROW, observed=None)):
            with self.subTest(unsafe=unsafe):  # PL-09: the row is left out and reported, not the whole draft
                text = draft_to_tsv(ORIGINAL, json.dumps({"observations": [unsafe]}))
                self.assertEqual(parse_annual_tsv(text), [])
                self.assertEqual(len(text.skipped), 1)
        with self.assertRaises(ClaudeError):  # a reply of the wrong shape is still refused
            draft_to_tsv(ORIGINAL, json.dumps({"observations": [dict(ROW, action="COMPLETE")]}))
        self.assertEqual(parse_annual_tsv(draft_to_tsv(ORIGINAL, '{"observations":[]}')), [])

    @unittest.skipIf(QApplication is None, "Qt requires PySide6")
    def test_document_import_can_export_exact_original_after_restart_until_apply(self):
        from PySide6.QtTest import QTest
        from schedule_helper.planning_ui import PlanningPanel
        from schedule_helper.qt_log_import import HistoricalDraftDialog

        app = QApplication.instance() or QApplication(["schedule-history", "-platform", "offscreen"])
        text = draft_to_tsv(ORIGINAL, json.dumps({"observations": [ROW]}))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "지난 업무일지.txt"
            database = root / "history.db"
            original_bytes = ORIGINAL.replace("\n", "\r\n").encode("utf-8-sig")
            source.write_bytes(original_bytes)
            with DesktopStore(database) as store:
                panel = PlanningPanel(store, lambda: None)
                with patch("schedule_helper.planning_ui.QFileDialog.getOpenFileName", return_value=(str(source), "")), \
                        patch.object(panel, "_edit_history_draft") as edit:
                    panel._import_mixed()
                    finish = monotonic() + 5
                    while not edit.called and getattr(panel, "_history_read_job", None) is not None and monotonic() < finish:
                        QTest.qWait(10)
                    self.assertTrue(edit.called, panel.feedback.text())
                    draft = edit.call_args.args[0]
                    self.assertEqual(draft["file_name"], source.name)
                    self.assertEqual(draft["state"], "pending")
                panel.close()
            source.unlink()
            with DesktopStore(database) as reopened:
                planning = PlanningStore(reopened)
                item = planning.history_drafts()[0]
                dialog = HistoricalDraftDialog(planning, item)
                copied = root / "saved.txt"
                with patch("schedule_helper.qt_log_import.QFileDialog.getSaveFileName", return_value=(str(copied), "")):
                    dialog.save_original_button.click()
                self.assertEqual(copied.read_bytes(), original_bytes)
                self.assertTrue(planning.save_history_draft(item["id"], text))
                with self.assertRaises(ValueError):
                    planning.apply_history_draft(item["id"], text.replace("시설", "다른 분류"))
                self.assertEqual(planning.history_draft_file(item["id"]), original_bytes)
                self.assertEqual(planning.apply_history_draft(item["id"], text), 1)
                self.assertIsNone(planning.history_draft_file(item["id"]))
                self.assertEqual(planning.history_drafts(), [])
                dialog.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
