import json
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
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
        from schedule_helper.desktop_store import DesktopStore

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = DesktopStore(Path(folder.name) / "diagnostics.sqlite")
        self.addCleanup(store.close)
        store.set_setting("ai_engine", "claude-code")
        dialog = SubscriptionProbeDialog(store=store, runner=runner)
        dialog.show()
        self.addCleanup(self.delete_widget, dialog)
        return dialog

    @staticmethod
    def delete_widget(widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)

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
        report = {"mode": "auth-only", "subscription_check": "auth", "cli_version": "2.1.337",
                  "protocol_baseline": "2.1.332", "custom_config_ignored": True,
                  "configDirectory": "fixture-private-directory", "email": "fixture-user@example.invalid",
                  "accessToken": "fixture-token"}
        dialog = self.make_dialog(lambda **_: (3, report))
        dialog.auth.click()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertIn("설정의 ‘AI 연결’", dialog.guidance.text())
        self.assertIn("수동", dialog.guidance.text())
        self.assertIn("CLAUDE_CONFIG_DIR", dialog.guidance.text())
        self.assertIn("설치 확인 버전 · Claude Code 2.1.337", dialog.summary.toPlainText())
        self.assertIn("프로토콜 기준 버전 · Claude Code 2.1.332", dialog.summary.toPlainText())
        self.assertIs(dialog._report["custom_config_ignored"], True)
        self.assertNotIn("fixture-", json.dumps(dialog._report))
        self.assertTrue(dialog.registration.isEnabled())

        report["custom_config_ignored"] = "fixture-private-directory"
        dialog.auth.click()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertNotIn("custom_config_ignored", dialog._report)
        self.assertNotIn("fixture-", dialog.guidance.text())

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

    def test_direct_registration_runs_once_and_shows_cancellable_progress_from_connection(self):
        advance, finish = Event(), Event()
        calls = []

        def runner(**options):
            calls.append(options["mode"])
            advance.wait(2)
            options["progress"]("auth", 1, 1)
            options["progress"]("registration-preflight", 1, 1)
            finish.wait(2)
            return 0, {"subscription_check": "verified", "source_cases_attempted": 1,
                       "registration": {"status": "verified", "verified": True}}

        dialog = self.make_dialog(runner)
        self.addCleanup(finish.set)
        self.addCleanup(advance.set)

        def confirm_once(*_, **__):
            self.assertFalse(dialog.start_registration())
            return QMessageBox.StandardButton.Yes

        with patch.object(QMessageBox, "question", side_effect=confirm_once) as question:
            self.assertTrue(dialog.start_registration())
            self.assertFalse(dialog.start_registration())
            question.assert_called_once()
        self.assertTrue(dialog.busy_panel.isVisible())
        self.assertTrue(dialog.progress.isVisible())
        self.assertTrue(dialog.stop.isEnabled())
        self.assertFalse(dialog.copy_diagnostics.isEnabled())
        self.assertFalse(dialog.registration.isVisible())
        self.assertIn("구독 로그인", dialog.status.text())
        advance.set()
        self.wait_for(lambda: "실행 격리" in dialog.status.text(), dialog)
        finish.set()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertEqual(calls, ["registration-only"])
        self.assertFalse(dialog.busy_panel.isVisible())
        self.assertTrue(dialog.registration.isVisible())
        self.assertIn("임시 DB", dialog.status.text())

    def test_direct_registration_decline_stays_idle_and_failed_connection_clears_progress(self):
        from schedule_helper.ai_diagnostics import format_report

        calls = []

        def runner(**options):
            calls.append(options["mode"])
            return 3, {"subscription_check": "auth", "source_cases_attempted": 0}

        dialog = self.make_dialog(runner)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as question:
            self.assertIsNone(dialog.start_registration())
            question.assert_called_once()
        self.assertEqual(calls, [])
        self.assertFalse(dialog.busy_panel.isVisible())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as question:
            self.assertTrue(dialog.start_registration())
            question.assert_called_once()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertEqual(calls, ["registration-only"])
        self.assertFalse(dialog.busy_panel.isVisible())
        self.assertTrue(dialog.auth.isEnabled())
        self.assertIn("구독 로그인", dialog.guidance.text())
        self.assertEqual(dialog._report["source_cases_attempted"], 0)
        report = format_report(dialog._store)
        self.assertIn("합성 등록 시험 ·", report)
        self.assertIn("[auth]", report)
        self.assertIn("[connection]", report)
        self.assertIn("CLI 자료 전송 시도 · 없음", report)

    def test_stopping_direct_registration_during_login_does_not_send_fixture(self):
        checking_login = Event()

        def check_login(*, timeout, cancel):
            checking_login.set()
            cancel.wait(2)
            return "2.1.309"

        dialog = self.make_dialog()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as question, \
                patch("schedule_helper.subscription_probe.check_subscription", side_effect=check_login) as login, \
                patch("schedule_helper.registration_probe.analyze_receipt") as analyze:
            self.assertTrue(dialog.start_registration())
            self.wait_for(checking_login.is_set, dialog)
            dialog.stop.click()
            self.wait_for(dialog.save.isEnabled, dialog)
        question.assert_called_once()
        login.assert_called_once()
        analyze.assert_not_called()
        self.assertIn("중단", dialog.status.text())
        self.assertFalse(dialog.busy_panel.isVisible())
        self.assertEqual(dialog._report["source_cases_attempted"], 0)

    def test_registration_reports_isolation_contract_and_score_failures_separately(self):
        cases = (
            ("isolation", "preflight", 0, False, "실행 격리", "전송 전 안전 점검", "기관 실행 정책"),
            ("isolation", "response", 1, False, "실행 격리", "분석 응답 수신", "기관 실행 정책"),
            ("invalid_response", "validation", 1, True, "응답 형식", "응답과 정답 검사", "앱을 다시"),
            ("mismatch", "validation", 1, True, "정답 불일치", "응답과 정답 검사", "불일치 항목"),
            ("storage_failed", "storage", 1, True, "임시 DB", "임시 DB 등록 확인", "임시 저장 위치"),
        )
        for code, stage, attempted, received, headline, step, recovery in cases:
            with self.subTest(code=code, stage=stage):
                registration = {"status": code, "stage": stage, "verified": False,
                                "receipt_received": received, "raw": "fixture-private-response"}
                if code == "isolation":
                    registration["isolation_check"] = "tool_inventory" if attempted == 0 else "fixture-private-detail"
                if code == "mismatch":
                    registration["mismatch_fields"] = ["task_identity", "deadline_evidence", "unexpected_condition",
                                                       "fixture-private-field", {"fixture-private-key": "value"}]
                elif code == "invalid_response":
                    registration["mismatch_fields"] = ["task_count"]
                report = {"mode": "registration-only", "subscription_check": "verified", "source_cases_attempted": attempted,
                          "registration": registration}
                dialog = self.make_dialog(lambda **_: (1, report))
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    dialog.registration.click()
                self.wait_for(dialog.save.isEnabled, dialog)
                self.assertIn(headline, dialog.status.text())
                self.assertIn(recovery, dialog.guidance.text())
                self.assertIn("수동", dialog.guidance.text())
                if code == "isolation":
                    self.assertEqual("합성 공문을 보내지 않았습니다" in dialog.guidance.text(), attempted == 0)
                    self.assertEqual(dialog._report["registration"].get("isolation_check"),
                                     "tool_inventory" if attempted == 0 else None)
                summary = dialog.summary.toPlainText()
                self.assertIn("구독 로그인 · 확인", summary)
                self.assertIn(step, summary)
                self.assertIn(f"전송을 시도한 합성 자료 {attempted}건", summary)
                self.assertIn("분석 응답 · " + ("수신" if received else "수신 전 종료"), summary)
                self.assertEqual("격리 점검 · " in summary, code == "isolation" and attempted == 0)
                if code == "mismatch":
                    self.assertIn("업무 내용, 기한 근거, 예상 밖 조건", summary)
                    self.assertEqual(dialog._report["registration"]["mismatch_fields"],
                                     ["task_identity", "deadline_evidence", "unexpected_condition"])
                else:
                    self.assertNotIn("불일치 항목", summary)
                    self.assertNotIn("mismatch_fields", dialog._report["registration"])
                self.assertNotIn("fixture-private", summary)
                self.assertNotIn("fixture-private", json.dumps(dialog._report))

    def test_connection_isolation_check_shows_only_a_known_cause(self):
        report = {"subscription_check": "isolation", "isolation_check": "work_directory"}
        dialog = self.make_dialog(lambda **_: (3, report))
        dialog.auth.click()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertIn("실행 격리", dialog.status.text())
        self.assertIn("격리 점검 · ", dialog.summary.toPlainText())
        self.assertEqual(dialog._report.get("isolation_check"), "work_directory")

        report["isolation_check"] = "fixture-private-dir"
        dialog.auth.click()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertNotIn("isolation_check", dialog._report)
        self.assertNotIn("fixture-private-dir", dialog.summary.toPlainText())

    def test_preflight_engine_failure_survives_the_registration_report_boundary(self):
        from schedule_helper.claude import ClaudeError, ISOLATION_CHECKS

        failure = ClaudeError("isolation", "fixture-private-work-dir", isolation_check="work_directory")
        dialog = self.make_dialog()
        phases = []
        dialog._progressed.connect(lambda phase, *_: phases.append(phase))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                patch("schedule_helper.subscription_probe.check_subscription", return_value="2.1.309"), \
                patch("schedule_helper.registration_probe.analyze_receipt", side_effect=failure):
            dialog.registration.click()
            self.wait_for(dialog.save.isEnabled, dialog)
        summary = dialog.summary.toPlainText()
        self.assertIn("실행 격리", dialog.status.text())
        self.assertIn(ISOLATION_CHECKS["work_directory"], summary)
        self.assertIn("전송을 시도한 합성 자료 0건", summary)
        self.assertEqual(phases, ["auth", "auth", "registration-preflight"])
        self.assertNotIn("fixture-private-work-dir", json.dumps(dialog._report))
        self.assertFalse(dialog._store.tasks())

        clipboard = QApplication.clipboard()
        previous = clipboard.text()
        self.addCleanup(clipboard.setText, previous)
        self.assertTrue(dialog.copy_diagnostics.isEnabled())
        dialog.copy_diagnostics.click()
        report = clipboard.text()
        self.assertIn("2.1.309", report)
        self.assertIn("isolation", report)
        self.assertIn("preflight", report)
        self.assertIn("work_directory", report)
        self.assertNotIn("fixture-private-work-dir", report)

        from schedule_helper.qt_ai_settings import AiSettings

        dialog.close()
        settings = AiSettings(dialog._store, lambda: None)
        self.addCleanup(self.delete_widget, settings)
        clipboard.setText("pending-copy")
        settings.copy_diagnostics.click()
        self.assertEqual(clipboard.text(), report)

    def test_registration_diagnostics_keep_prior_result_on_cancel_and_skip_offline(self):
        reports = iter((
            (1, {"subscription_check": "verified", "registration": {"status": "mismatch", "stage": "validation",
                "mismatch_fields": ["unexpected_time", "fixture-private-label"], "response": "fixture-private-body"}}),
            (130, {"status": "cancelled", "registration": {"status": "cancelled", "stage": "response"}}),
            (0, {"mode": "offline-fixtures", "status": "complete"}),
        ))
        dialog = self.make_dialog(lambda **_: next(reports))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog.start_registration()
            self.wait_for(dialog.save.isEnabled, dialog)

            from schedule_helper.ai_diagnostics import format_report

            latest = format_report(dialog._store)
            self.assertIn("unexpected_time", latest)
            self.assertNotIn("fixture-private", latest)
            dialog.start_registration()
            self.wait_for(dialog.save.isEnabled, dialog)
        self.assertEqual(format_report(dialog._store), latest)
        dialog.advanced_toggle.click()
        dialog.offline.click()
        self.wait_for(dialog.save.isEnabled, dialog)
        self.assertEqual(format_report(dialog._store), latest)

    def test_settings_diagnostics_never_send_without_a_permitted_claude_selection(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_ai_settings import AiSettings
        from schedule_helper.transmission import set_policy

        blocked = ((None, "plain"), ("claude-code", "blocked"),
                   ("claude-code", "mask"), ("claude-code", "confirm"), ("claude-code", "mask_confirm"))
        with tempfile.TemporaryDirectory() as folder:
            with DesktopStore(Path(folder) / "diagnostics.sqlite") as store:
                for engine, policy in blocked:
                    with self.subTest(engine=engine, policy=policy):
                        store.set_setting("ai_engine", engine)
                        set_policy(store, policy)
                        panel = AiSettings(store, lambda: None)
                        panel.show()
                        dialog = panel.open_subscription_probe()
                        try:
                            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as question, \
                                    patch("schedule_helper.subscription_probe.check_subscription", return_value="2.1.332") as auth, \
                                    patch("schedule_helper.subscription_probe.analyze_receipt") as batch, \
                                    patch("schedule_helper.registration_probe.analyze_receipt") as single:
                                self.assertFalse(dialog.start_registration())
                                if dialog._event is not None:
                                    self.wait_for(lambda: dialog._event is None, dialog)
                                dialog.advanced_toggle.setChecked(True)
                                dialog.live.click()
                                if dialog._event is not None:
                                    self.wait_for(lambda: dialog._event is None, dialog)
                                batch.assert_not_called()
                                single.assert_not_called()
                                auth.assert_not_called()
                                question.assert_not_called()
                                dialog._start("registration-only")
                                self.assertIsNone(dialog._event)
                                self.assertTrue(dialog.auth.isEnabled())
                                self.assertTrue(dialog.offline.isEnabled())
                        finally:
                            self.delete_widget(dialog)
                            self.delete_widget(panel)

    def test_settings_live_probes_recheck_selection_and_policy_revision_before_each_send(self):
        from schedule_helper import claude
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_ai_settings import AiSettings
        from schedule_helper.transmission import set_policy

        for entry, transport, key in (
            ("registration", "schedule_helper.registration_probe.analyze_receipt", "selection"),
            ("live", "schedule_helper.subscription_probe.analyze_receipt", "policy"),
        ):
            with self.subTest(entry=entry), tempfile.TemporaryDirectory() as folder, \
                    DesktopStore(Path(folder) / "diagnostics.sqlite") as store:
                store.set_setting("ai_engine", "claude-code")
                entered, resume = Event(), Event()
                sent = []

                def synthetic_send(*args, transmission_guard=None, **_):
                    entered.set()
                    resume.wait(5)
                    if transmission_guard is not None:
                        transmission_guard()
                    sent.append(args)
                    raise claude.ClaudeError("limit")

                panel = AiSettings(store, lambda: None)
                dialog = panel.open_subscription_probe()
                dialog.advanced_toggle.setChecked(True)
                try:
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                            patch("schedule_helper.subscription_probe.check_subscription", return_value="2.1.332"), \
                            patch(transport, side_effect=synthetic_send):
                        getattr(dialog, entry).click()
                        try:
                            self.wait_for(entered.is_set, dialog)
                            if key == "selection":
                                store.set_setting("ai_engine", "codex")
                                store.set_setting("ai_engine", "claude-code")
                            else:
                                set_policy(store, "blocked")
                                set_policy(store, "plain")
                        finally:
                            resume.set()
                        self.wait_for(dialog.save.isEnabled, dialog)
                    self.assertEqual(sent, [])
                    self.assertIn("설정", dialog.status.text())
                    self.assertFalse(store.tasks())
                finally:
                    self.delete_widget(dialog)
                    self.delete_widget(panel)

    def test_blocked_session_leaves_authentication_and_offline_diagnostics_available(self):
        from schedule_helper import claude

        with patch.object(claude, "_SESSION", claude._SessionPolicy()), \
                patch("schedule_helper.subscription_probe.check_subscription", return_value="2.1.332") as auth, \
                patch("schedule_helper.registration_probe.analyze_receipt") as analyze:
            claude.disable_ai_for_session("invalid_response")
            dialog = self.make_dialog()
            self.assertFalse(dialog.registration.isEnabled())
            self.assertFalse(dialog.live.isEnabled())
            dialog.auth.click()
            self.wait_for(lambda: dialog._report is not None, dialog)
            self.assertEqual(dialog._report["subscription_check"], "verified")
            dialog.advanced_toggle.click()
            dialog.offline.click()
            self.wait_for(lambda: dialog._report is not None, dialog)
            self.assertEqual(dialog._report["text"]["valid_receipts"], 20)
            auth.assert_called_once()
            analyze.assert_not_called()

    def test_selecting_away_and_back_during_consent_never_starts_auth_or_material(self):
        dialog = self.make_dialog()

        def confirm(*_):
            dialog._store.set_setting("ai_engine", "codex")
            dialog._store.set_setting("ai_engine", "claude-code")
            return QMessageBox.StandardButton.Yes

        with patch.object(QMessageBox, "question", side_effect=confirm), \
                patch("schedule_helper.subscription_probe.check_subscription") as auth:
            dialog.registration.click()
        auth.assert_not_called()
        self.assertIsNone(dialog._event)
        self.assertIn("설정이 바뀌어", dialog.status.text())

    def test_permitted_registration_uses_one_fixture_and_keeps_workspace_empty(self):
        from schedule_helper import subscription_probe as probe

        case = probe.load_fixtures()[0][0]
        received = []

        def send(body, images, *, timeout, cancel, transmission_guard, on_source_attempt):
            transmission_guard()
            on_source_attempt()
            received.append((json.loads(body)["materials"], images))
            return json.dumps({"tasks": [{"title": "보존 상자 수량표 제출", "due_date": "2026-12-11",
                                          "date_status": "explicit", "date_evidence": "2026. 12. 11.까지"}]})

        dialog = self.make_dialog()
        phases = []
        dialog._progressed.connect(lambda phase, *_: phases.append(phase))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                patch("schedule_helper.subscription_probe.check_subscription", return_value="2.1.332"), \
                patch("schedule_helper.registration_probe.analyze_receipt", side_effect=send):
            dialog.registration.click()
            self.wait_for(dialog.save.isEnabled, dialog)
        self.assertEqual(received, [([case["document"]], ())])
        self.assertEqual(phases, ["auth", "auth", "registration-preflight", "registration-response",
                                  "registration-validation", "registration-storage"])
        self.assertEqual(dialog._report["registration"], {"verified": True, "status": "verified", "stage": "complete",
                                                          "receipt_received": True})
        self.assertFalse(dialog._store.tasks())
        self.assertFalse(dialog._store.sources())
