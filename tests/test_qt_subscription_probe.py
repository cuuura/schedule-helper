import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
except ModuleNotFoundError:
    QApplication = None
else:
    from schedule_helper.claude import CONNECTION_TIMEOUT
    from schedule_helper.qt_subscription_probe import SubscriptionProbeDialog


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class SubscriptionProbeDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_dialog(self, runner=None):
        dialog = SubscriptionProbeDialog(runner=runner)
        dialog.show()
        self.addCleanup(dialog.close)
        return dialog

    def wait_for(self, predicate, dialog):
        if predicate():
            return
        loop = QEventLoop()
        updates = QTimer(interval=20)
        updates.timeout.connect(lambda: loop.quit() if predicate() else None)
        deadline = QTimer(singleShot=True, interval=10000)
        deadline.timeout.connect(loop.quit)
        updates.start()
        deadline.start()
        loop.exec()
        updates.stop()
        deadline.stop()
        self.assertTrue(predicate(), f"Background verification did not finish: {dialog.status.text()}")

    def test_offline_is_local_and_report_creates_new_file_only(self):
        with patch("schedule_helper.subscription_probe.check_subscription") as auth, \
                patch("schedule_helper.subscription_probe.analyze_receipt") as live:
            dialog = self.make_dialog()
            dialog.offline.click()
            self.wait_for(dialog.save.isEnabled, dialog)
            auth.assert_not_called()
            live.assert_not_called()
        self.assertIn("오프라인 검사", dialog.status.text())
        self.assertEqual(dialog._report["text"]["valid_receipts"], 20)
        self.assertEqual(dialog._report["source_cases_attempted"], 0)
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / "report.json"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(report), "")):
                dialog.save.click()
                previous = report.read_bytes()
                dialog.save.click()
            self.assertEqual(report.read_bytes(), previous)
            self.assertEqual(json.loads(previous)["mode"], "offline-fixtures")
            self.assertIn("이미 있는 파일", dialog.status.text())

    def test_direct_auth_uses_shared_connection_timeout_and_reports_no_material(self):
        calls = []

        def runner(**options):
            calls.append((options["mode"], options["timeout"]))
            return 3, {"mode": "auth-only", "subscription_check": "timeout", "source_cases_attempted": 0,
                       "private_error": "fixture-personal@example.test"}

        dialog = self.make_dialog(runner)
        dialog.auth.click()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertEqual(calls, [("auth-only", CONNECTION_TIMEOUT)])
        self.assertIn("제한 시간", dialog.status.text())
        self.assertIn("0건", dialog.summary.toPlainText())
        self.assertNotIn("fixture-personal", str(dialog._report))

    def test_intro_emphasizes_one_registration_and_collapses_diagnostics(self):
        dialog = self.make_dialog()
        self.assertTrue(dialog.registration.isVisible())
        self.assertTrue(dialog.auth.isVisible())
        self.assertFalse(dialog.summary.isVisible())
        self.assertFalse(dialog.live.isVisible())
        dialog.advanced_toggle.click()
        self.assertTrue(dialog.live.isVisible())
        self.assertTrue(dialog.offline.isVisible())

    def test_failed_login_names_next_step_and_preserves_manual_work(self):
        dialog = self.make_dialog(lambda **_: (3, {"mode": "auth-only", "subscription_check": "auth"}))
        dialog.auth.click()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertIn("AI 연결·등록", dialog.guidance.text())
        self.assertIn("수동", dialog.guidance.text())
        self.assertTrue(dialog.registration.isEnabled())

    def test_live_confirmation_and_cancellation_preserve_safe_partial_aggregate(self):
        calls = []

        def runner(**options):
            calls.append((options["mode"], options["timeout"]))
            options["progress"]("text", 1, 20)
            options["cancel"].wait(2)
            return 130, {"mode": "live", "source_cases_attempted": 1,
                         "text": {"cases": 20, "valid_receipts": 0, "raw": "private body"},
                         "errors": {"cancelled": 1, "private@example.test": 1}}

        dialog = self.make_dialog(runner)
        dialog.advanced_toggle.click()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            dialog.live.click()
        self.assertEqual(calls, [])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog.live.click()
        self.wait_for(lambda: bool(calls), dialog)
        self.assertEqual(calls, [("live", 150.0)])
        dialog.stop.click()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertIn("중단", dialog.status.text())
        self.assertEqual(dialog._report["source_cases_attempted"], 1)
        self.assertNotIn("private", str(dialog._report))

    def test_close_during_verification_allows_reusing_dialog(self):
        def runner(**options):
            options["cancel"].wait(2)
            return 130, {"mode": "auth-only", "source_cases_attempted": 0}

        dialog = self.make_dialog(runner)
        dialog.auth.click()
        dialog.close_button.click()
        self.wait_for(lambda: not dialog.isVisible(), dialog)
        dialog.show()
        self.assertTrue(dialog.auth.isEnabled())
        self.assertIn("중단", dialog.status.text())
        self.assertFalse(dialog.stop.isVisible())

    def test_single_registration_requires_confirmation_and_reports_only_verification(self):
        calls = []

        def runner(**options):
            calls.append(options["mode"])
            return 0, {"mode": "registration-only", "subscription_check": "verified", "source_cases_attempted": 1,
                       "registration": {"status": "verified", "verified": True, "temporary_path": "private"}}

        dialog = self.make_dialog(runner)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            dialog.registration.click()
        self.assertEqual(calls, [])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as confirmation:
            dialog.registration.click()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertIn("최대 2회", confirmation.call_args.args[2])
        self.assertEqual(calls, ["registration-only"])
        self.assertIn("임시 DB", dialog.status.text())
        self.assertEqual(dialog._report["registration"], {"status": "verified", "verified": True})
