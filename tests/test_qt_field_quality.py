"""Native field QA uses selected local files and exports only aggregate values."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import Mock, patch

try:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class FieldQualityDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["field-quality", "-platform", "offscreen"])

    def test_diagnostics_opens_offline_comparison_without_starting_any_check(self):
        from schedule_helper.qt_subscription_probe import SubscriptionProbeDialog

        runner = Mock(side_effect=AssertionError("No subscription check requested"))
        diagnostics = SubscriptionProbeDialog(runner=runner)
        try:
            diagnostics.show()
            diagnostics.field_quality.click()
            dialog = diagnostics._field_dialog
            self.assertTrue(dialog.isVisible())
            self.assertFalse(dialog.compare.isEnabled())
            self.assertFalse(dialog.save.isEnabled())
            dialog.reject()
            self.assertIsNone(diagnostics._field_dialog)
            runner.assert_not_called()
        finally:
            diagnostics.close()
            diagnostics.deleteLater()
            QCoreApplication.sendPostedEvents(diagnostics, QEvent.Type.DeferredDelete)

    def test_explicit_comparison_and_export_omit_identifiers_source_and_response(self):
        from schedule_helper.field_quality import score_files
        from schedule_helper.qt_field_quality import FieldQualityDialog

        private = "do-not-export-local-content"
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            annotations, replies, exported = (folder / name for name in ("정답.json", "응답.json", "집계.json"))
            notices = [{"id": f"sample-{index:02}", "expected": {
                "outcome": "reference_only", "tasks": [], "document": None,
            }} for index in range(50)]
            annotations.write_text(json.dumps({
                "schema_version": 1, "provenance": "real_redacted", "notices": notices,
            }), encoding="utf-8")
            replies.write_text(json.dumps({"schema_version": 1, "runs": [{
                "engine": "claude-code", "version": "2.1.332", "source": "recorded_cli",
                "receipts": [{
                    "id": notices[0]["id"], "response": json.dumps({"tasks": [], "no_action_required": private}),
                }, {"id": notices[1]["id"], "response": None}],
            }]}), encoding="utf-8")

            def score(*args, **kwargs):
                report = score_files(*args, **kwargs)
                report["case_material"] = private
                report["groups"][0]["coverage"]["file_path"] = private
                return report

            scorer = Mock(side_effect=score)
            dialog = FieldQualityDialog(scorer=scorer)
            try:
                dialog.show()
                with patch.object(QFileDialog, "getOpenFileName", side_effect=[
                    (str(annotations), "JSON"), (str(replies), "JSON"),
                ]):
                    dialog._pickers["annotations"][1].click()
                    self.assertFalse(dialog.compare.isEnabled())
                    dialog._pickers["receipts"][1].click()
                self.assertTrue(dialog.compare.isEnabled())
                scorer.assert_not_called()
                dialog.compare.click()
                limit = monotonic() + 3
                while dialog._cancel is not None and monotonic() < limit:
                    QTest.qWait(10)
                self.assertIsNone(dialog._cancel)
                self.assertEqual(scorer.call_args.args, (annotations, replies))
                self.assertTrue(dialog.save.isEnabled())
                preview = dialog.summary.toPlainText()
                self.assertIn("기준 미충족", preview)
                self.assertIn("기록 2/50", preview)
                self.assertIn("마감일 일치 0/0", preview)
                self.assertIn("문서번호 일치 0/0", preview)
                self.assertNotIn(private, preview)
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(exported), "JSON")):
                    dialog.save.click()
                    current = exported.read_text(encoding="utf-8")
                    self.assertNotIn(private, current)
                    self.assertNotIn(notices[0]["id"], current)
                    self.assertNotIn(str(folder), current)
                    self.assertEqual(json.loads(current)["groups"][0]["coverage"]["valid"], 1)
                    dialog.save.click()
                    self.assertIn("이미 있는 파일", dialog.status.text())
                    self.assertEqual(exported.read_text(encoding="utf-8"), current)
            finally:
                dialog.close()
                dialog.deleteLater()
                QCoreApplication.sendPostedEvents(dialog, QEvent.Type.DeferredDelete)
