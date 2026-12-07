from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog, QPushButton
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class AiEnginePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from schedule_helper.desktop_store import DesktopStore

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "settings.sqlite3")
        self.addCleanup(self.store.close)

    def make_panel(self, engine):
        from schedule_helper.qt_ai_settings import AiSettings

        self.store.set_setting("ai_engine", engine)
        panel = AiSettings(self.store, lambda: None)
        self.addCleanup(self.delete, panel)
        panel.show()
        self.app.processEvents()
        return panel

    def delete(self, widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def wait(self, predicate):
        if predicate():
            return
        loop = QEventLoop()
        ticker = QTimer(interval=10)
        deadline = QTimer(interval=5000, singleShot=True)

        def observe():
            if predicate():
                loop.quit()

        ticker.timeout.connect(observe)
        deadline.timeout.connect(loop.quit)
        ticker.start()
        deadline.start()
        loop.exec()
        ticker.stop()
        deadline.stop()
        self.assertTrue(predicate())

    def test_codex_busy_mask_is_immediate_and_clears_on_failure(self):
        from schedule_helper import codex

        panel = self.make_panel("codex")
        finish = Event()

        def fail(*, cancel):
            finish.wait(5)
            raise OSError("synthetic CLI failure")

        with patch.object(codex, "check_subscription", side_effect=fail) as check:
            try:
                panel.codex_check.click()
                mask = panel.findChild(QProgressDialog, "agentConnectionBusy")
                self.assertIsNotNone(mask)
                self.assertTrue(mask.isVisible())
                self.assertTrue(mask.isModal())
                self.assertIn("Codex", mask.labelText())
                panel.diagnose("codex")
            finally:
                finish.set()
                self.wait(panel.codex_check.isEnabled)
            check.assert_called_once()
            self.assertEqual(check.call_args.args, ())
            self.assertIsInstance(check.call_args.kwargs["cancel"], Event)
        self.assertIsNone(panel._connection_mask)
        self.assertIn("연결을 확인하지 못했습니다", panel.codex_status.text())

    def test_codex_cancel_reaches_the_active_probe_and_waits_for_cleanup(self):
        from schedule_helper import codex

        panel = self.make_panel("codex")
        entered, cancelled, release = Event(), Event(), Event()

        def probe(*, cancel):
            entered.set()
            if cancel.wait(3):
                cancelled.set()
            release.wait(3)
            return codex.CodexStatus(True, True, "0.174.0", "stale successful login")

        with patch.object(codex, "check_subscription", side_effect=probe) as run:
            panel.codex_check.click()
            try:
                self.wait(entered.is_set)
                stop = panel._connection_mask.findChild(QPushButton, "agentConnectionCancel")
                self.assertIsNotNone(stop)
                QTest.mouseClick(stop, Qt.MouseButton.LeftButton)
                self.wait(cancelled.is_set)
                panel.diagnose("codex")
                run.assert_called_once()
                self.assertFalse(panel.codex_check.isEnabled())
            finally:
                release.set()
                self.wait(panel.codex_check.isEnabled)
        self.assertIsNone(panel._connection_mask)
        self.assertIn("취소", panel.codex_status.text())
        self.assertIsNone(self.store.get_setting("codex_login_verified_utc"))

    def test_cancelled_codex_ignores_a_success_already_queued_for_gui_delivery(self):
        from schedule_helper import codex

        panel = self.make_panel("codex")
        report = codex.CodexStatus(True, True, "0.174.0", "stale successful login")
        with (patch.object(codex, "check_subscription", return_value=report) as run,
              patch("schedule_helper.qt_ai_settings.Thread",
                    side_effect=lambda *, target, daemon: SimpleNamespace(start=target))):
            panel.codex_check.click()
            run.assert_called_once()
            self.assertIsNone(self.store.get_setting("codex_login_verified_utc"))
            stop = panel._connection_mask.findChild(QPushButton, "agentConnectionCancel")
            self.assertIsNotNone(stop)
            QTest.keyClick(panel._connection_mask, Qt.Key.Key_Escape)
            self.wait(panel.codex_check.isEnabled)
        self.assertIn("취소", panel.codex_status.text())
        self.assertIsNone(self.store.get_setting("codex_login_verified_utc"))

    def test_native_claude_login_keeps_its_own_user_controlled_login_window(self):
        from schedule_helper import claude

        panel = self.make_panel("claude-code")
        finish = Event()

        def login():
            finish.wait(3)
            return "2.1.337"

        with patch.object(claude, "login_subscription", side_effect=login) as run:
            panel.claude_login.click()
            try:
                mask = panel._connection_mask
                self.assertIsNone(mask.findChild(QPushButton, "agentConnectionCancel"))
                self.assertIn("로그인 창", mask.labelText())
                QTest.keyClick(mask, Qt.Key.Key_Escape)
                self.assertTrue(mask.isVisible())
            finally:
                finish.set()
                self.wait(panel.claude_login.isEnabled)
            run.assert_called_once_with()
        self.assertIn("로그인 확인", panel.claude_status.text())

    def test_selected_claude_primary_connection_stays_source_free(self):
        from schedule_helper import claude

        panel = self.make_panel("claude-code")
        with (patch.object(QMessageBox, "question") as consent,
              patch.object(claude, "check_connection", return_value="2.1.309") as check,
              patch("schedule_helper.qt_subscription_probe._run_probe") as runner):
            panel.claude_check.click()
            panel.claude_check.click()
            self.wait(panel.claude_check.isEnabled)
            check.assert_called_once()
            self.assertIsInstance(check.call_args.kwargs["cancel"], Event)
            consent.assert_not_called()
            runner.assert_not_called()
        self.assertIn("세션 사전 설정 확인", panel.claude_status.text())
        self.assertTrue(panel.claude_registration.isVisible())
        self.assertIn("등록 검증 전", panel.claude_registration.text())
        self.assertIsNone(self.store.get_setting("claude_test_verified_utc"))
        self.assertFalse(panel.registration_check.isVisible())
        self.assertFalse(self.store.tasks())

    def test_claude_preserves_verified_login_when_later_session_check_fails(self):
        from schedule_helper import claude

        panel = self.make_panel("claude-code")
        with patch.object(claude, "check_connection", side_effect=claude.ClaudeError(
                "isolation", isolation_check="mcp_inventory", cli_version="2.1.309", subscription_verified=True)):
            panel.claude_check.click()
            self.wait(panel.claude_check.isEnabled)
        self.assertIn("구독 로그인 확인", panel.claude_status.text())
        self.assertIn("MCP", panel.claude_status.text())
        self.assertIn("분석 점검 실패", panel.status_summary())
        self.assertIsNotNone(self.store.get_setting("claude_login_verified_utc"))
        self.assertIsNone(self.store.get_setting("claude_test_verified_utc"))
        self.assertIn("등록 검증 전", panel.claude_registration.text())

        with patch.object(claude, "check_connection", side_effect=claude.ClaudeError("isolation", isolation_check="policy")):
            panel.claude_check.click()
            self.wait(panel.claude_check.isEnabled)
        self.assertNotIn("구독 로그인 확인", panel.claude_status.text())
        self.assertNotIn("로그인 확인", panel.status_summary())

    def test_optional_claude_trial_is_opened_from_advanced_settings(self):
        panel = self.make_panel("claude-code")
        self.assertFalse(panel.registration_check.isVisible())
        panel.advanced_toggle.click()
        self.assertTrue(panel.registration_check.isVisible())
        panel.registration_check.click()
        dialog = panel._subscription_probe
        self.addCleanup(self.delete, dialog)
        with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as consent,
              patch("schedule_helper.qt_subscription_probe._run_probe") as runner):
            dialog.registration.click()
            consent.assert_called_once()
            runner.assert_not_called()

    def test_connection_reason_stays_readable_when_window_narrows(self):
        panel = self.make_panel("claude-code")
        reason = "세션에서 MCP 서버가 비활성화됐는지 확인하지 못했습니다. " * 4
        panel.claude_status.setText(reason)
        for width in (790, 610, 820):
            panel.resize(width, 650)
            self.app.processEvents()
            status = panel.claude_status
            self.assertGreaterEqual(status.height(), status.heightForWidth(status.width()))

    def test_selected_codex_has_only_its_source_free_diagnostic(self):
        from schedule_helper import claude, codex

        self.store.set_setting("claude_test_verified_utc", "2026-12-06T00:00:00+00:00")
        panel = self.make_panel("codex")
        self.assertFalse(panel.diagnostic_tools.isVisible())
        self.assertFalse(panel.registration_check.isVisible())
        self.assertFalse(panel.claude_check.isVisible())
        self.assertNotIn("Claude", panel.previous_checks.text())
        self.assertTrue(panel.use_claude_button.isVisible())
        self.assertTrue(panel.codex_check.isVisible())
        self.assertTrue(panel.codex_details.isVisible())
        self.assertIn("Codex", panel.analysis_engine.text())

        report = codex.CodexStatus(True, True, "0.174.0", "ChatGPT 로그인을 확인했습니다. 전체 도구 목록 조회를 지원하지 않습니다.",
                                   metadata_status="unsupported")
        with (patch.object(codex, "check_subscription", return_value=report) as check,
              patch.object(claude, "check_subscription") as claude_check,
              patch.object(claude, "analyze_receipt") as analyze):
            self.assertIsNone(panel.open_subscription_probe())
            panel.claude_check.click()
            QTest.mouseClick(panel.codex_check, Qt.MouseButton.LeftButton)
            self.wait(panel.codex_check.isEnabled)
            check.assert_called_once()
            self.assertIsInstance(check.call_args.kwargs["cancel"], Event)
            claude_check.assert_not_called()
            analyze.assert_not_called()
        self.assertIn("ChatGPT 구독 로그인 확인", panel.codex_status.text())
        self.assertNotIn("전체 도구 목록", panel.codex_status.text())
        self.assertNotIn("전체 도구 목록", panel.codex_runtime.text())
        self.assertIn("접근 제한", panel.codex_runtime.text())
        self.assertIn("빠른 입력 등록 보류", panel.codex_runtime.text())
        self.assertIn("전용 구독 로그인", panel.codex_runtime.text())
        self.assertIn("빠른 입력 등록 보류", panel.analysis_engine.text())
        self.assertEqual(self.store.get_setting("ai_engine"), "codex")

    def test_connection_history_and_login_only_are_reported_precisely(self):
        self.store.set_setting("claude_login_verified_utc", "malformed")
        panel = self.make_panel("claude-code")
        self.assertEqual(panel.status_summary(), "Claude Code · 연결 확인 전")
        self.assertEqual(panel.previous_checks.text(), "")
        panel.show_registration_status({"mode": "auth-only", "subscription_check": "verified", "cli_version": "2.1.309"})
        self.assertEqual(panel.status_summary(), "Claude Code · 로그인 확인")
        self.assertIsNone(self.store.get_setting("claude_test_verified_utc"))

    def test_codex_profile_login_is_only_an_explicit_action(self):
        from schedule_helper import codex, codex_login

        panel = self.make_panel("codex")
        release = Event()

        def login(*, cancel):
            release.wait(3)
            return codex.CodexStatus(True, True, "0.174.0", "fixture result", metadata_status="unverified",
                                     integration_subscription=True)

        signed_out = codex.CodexStatus(True, False, "0.174.0", "기본 Codex CLI는 로그아웃 상태입니다.", status_code="auth")
        with (patch.object(codex, "check_subscription", return_value=signed_out) as check,
              patch.object(codex_login, "login_subscription", side_effect=login) as run,
              patch("schedule_helper.qt_subscription_probe._run_probe") as runner):
            panel.codex_check.click()
            self.wait(panel.codex_check.isEnabled)
            check.assert_called_once()
            run.assert_not_called()
            self.assertIn("로그아웃", panel.codex_status.text())
            self.assertTrue(panel.codex_login.isEnabled())
            panel.codex_login.click()
            try:
                self.wait(lambda: run.call_count == 1)
                self.assertIn("로그인 창", panel._connection_mask.labelText())
                panel.codex_login.click()
            finally:
                release.set()
                self.wait(panel.codex_login.isEnabled)
            run.assert_called_once()
            self.assertIsInstance(run.call_args.kwargs["cancel"], Event)
            runner.assert_not_called()
        self.assertIn("구독 로그인 확인", panel.codex_status.text())
        self.assertIn("전용 프로필", panel.codex_status.text())
        self.assertIn("요청마다 확인", panel.codex_runtime.text())
        self.assertNotIn("보류", panel.status_summary())
        self.assertEqual(self.store.get_setting("ai_engine"), "codex")

    def test_cancel_profile_login_does_not_mark_the_account_signed_in(self):
        from schedule_helper import codex, codex_login

        panel = self.make_panel("codex")
        entered, stopped = Event(), Event()

        def login(*, cancel):
            entered.set()
            if cancel.wait(2):
                stopped.set()
            return codex.CodexStatus(True, True, "0.174.0", "late success", integration_subscription=True)

        with patch.object(codex_login, "login_subscription", side_effect=login):
            panel.codex_login.click()
            self.wait(entered.is_set)
            stop = panel._connection_mask.findChild(QPushButton, "agentConnectionCancel")
            self.assertEqual(stop.text(), "로그인 중단")
            stop.click()
            self.wait(stopped.is_set)
            self.wait(panel.codex_login.isEnabled)
        self.assertIn("취소", panel.codex_status.text())
        self.assertIsNone(self.store.get_setting("codex_login_verified_utc"))
        self.assertIsNone(panel._stop_login_on_quit)

    def test_restricted_codex_connection_allows_quick_input_without_starting_analysis(self):
        from schedule_helper import codex, codex_registration
        from schedule_helper.desktop import Workspace

        self.store.set_setting("ai_engine", "codex")
        with patch.object(codex, "registration_transport_available", return_value=True):
            workspace = Workspace(self.store)
            workspace.clock.stop()
            self.addCleanup(self.delete, workspace)
            panel = workspace.ai_settings
            self.assertIn("확인 전", panel.analysis_engine.text())
            report = codex.CodexStatus(True, True, "0.176.0-alpha.25", "fixture", analysis_available=True,
                                       metadata_status="restricted", integration_subscription=True)
            with (patch.object(codex, "check_subscription", return_value=report) as check,
                  patch.object(codex_registration, "analyze_receipt") as analyze):
                panel.codex_check.click()
                self.wait(panel.codex_check.isEnabled)
                source = self.store.create_source("공개 시험 자료입니다. 2027년 4월 9일까지 회신하세요.")
                workspace.open_input(source)
                self.addCleanup(self.delete, workspace.dialog)
                workspace.dialog.refresh_analysis_engine()
                self.assertTrue(workspace.dialog.analyze_button.isEnabled())
                self.assertIn("사전 점검 확인", panel.analysis_engine.text())
                self.assertIn("사전 점검 확인", panel.status_summary())
                self.assertIn("실제 등록 미시험", panel.codex_runtime.text())
                self.assertNotIn("보류", panel.status_summary())
                from schedule_helper.ai_diagnostics import format_report

                report_text = format_report(self.store, "codex")
                self.assertIn("[preflight]", report_text)
                self.assertIn("CLI 자료 전송 시도 · 없음", report_text)
                self.assertIn("응답 수신 · 없음", report_text)
                self.assertIn("자료 분석 · 미관찰", report_text)
                check.assert_called_once()
                analyze.assert_not_called()

    def test_codex_basic_login_with_dry_checks_does_not_claim_registration_preflight(self):
        from schedule_helper import codex
        from schedule_helper.ai_diagnostics import format_report

        panel = self.make_panel("codex")
        report = codex.CodexStatus(True, True, "0.174.0", "fixture", metadata_status="restricted")
        with patch.object(codex, "check_subscription", return_value=report):
            panel.codex_check.click()
            self.wait(panel.codex_check.isEnabled)
        self.assertIn("로그인 확인", panel.status_summary())
        self.assertIn("자료 전송 없음", panel.codex_status.text())
        self.assertNotIn("사전 점검 확인", panel.analysis_engine.text())
        saved = format_report(self.store, "codex")
        self.assertIn("[login_verified]", saved)
        self.assertIn("[dry_restricted]", saved)
        self.assertNotIn("[preflight]", saved)
        self.assertIn("자료 분석 · 미관찰", saved)

    def test_codex_unsupported_runtime_does_not_look_like_a_login_failure(self):
        from schedule_helper import codex

        panel = self.make_panel("codex")
        report = codex.CodexStatus(False, False, None, "이 연결 확인은 Windows 공식 Codex CLI를 지원합니다.",
                                   status_code="unsupported_platform")
        with patch.object(codex, "check_subscription", return_value=report):
            panel.codex_check.click()
            self.wait(panel.codex_check.isEnabled)
        self.assertIn("지원 환경 아님", panel.status_summary())
        self.assertIn("Windows", panel.codex_runtime.text())
        self.assertFalse(panel.codex_setup.isVisible())
        self.assertIsNone(self.store.get_setting("codex_login_verified_utc"))

    def test_provider_switch_closes_open_claude_trial_until_selected_again(self):
        panel = self.make_panel("claude-code")
        self.assertEqual(panel.claude_check.text(), "연결 확인")
        self.assertTrue(panel.claude_login.isVisible())
        dialog = panel.open_subscription_probe()
        self.addCleanup(self.delete, dialog)
        self.assertTrue(dialog.isVisible())

        panel.use_codex_button.click()
        self.assertFalse(dialog.isVisible())
        self.assertIsNone(panel.open_subscription_probe())

        panel.use_claude_button.click()
        self.assertIs(panel.open_subscription_probe(), dialog)
        self.assertTrue(dialog.isVisible())

    def test_copy_diagnostics_includes_both_saved_engines_and_omits_raw_labels(self):
        from schedule_helper import claude, codex

        panel = self.make_panel("codex")
        report = codex.CodexStatus(True, True, "0.174.0", "raw-codex-private-path", metadata_status="unsupported")
        with patch.object(codex, "check_subscription", return_value=report):
            panel.codex_check.click()
            self.wait(panel.codex_check.isEnabled)
        panel.use_claude_button.click()
        error = claude.ClaudeError("isolation", "private-claude-detail", cli_version="2.1.309")
        with patch.object(claude, "check_connection", side_effect=error):
            panel.claude_check.click()
            self.wait(panel.claude_check.isEnabled)

        reopened = self.make_panel(None)
        self.assertTrue(reopened.copy_diagnostics.isVisible())
        reopened.copy_diagnostics.click()
        copied = QApplication.clipboard().text()
        self.assertIn("0.174.0", copied)
        self.assertIn("2.1.309", copied)
        self.assertNotIn("raw-codex-private-path", copied)
        self.assertNotIn("private-claude-detail", copied)
        self.assertIn("복사했습니다", reopened.diagnostic_feedback.text())

        unsigned = codex.CodexStatus(True, False, None, "other-private-raw-data", status_code="unsigned_cli")
        with patch.object(codex, "check_subscription", return_value=unsigned):
            reopened.codex_check.click()
            self.wait(reopened.codex_check.isEnabled)
        reopened.copy_diagnostics.click()
        copied = QApplication.clipboard().text()
        self.assertIn("[unsigned_cli]", copied)
        self.assertIn("2.1.309", copied)
        self.assertNotIn("other-private-raw-data", copied)

    def test_codex_preflight_protocol_stage_is_visible_in_the_copied_diagnostics(self):
        from schedule_helper import codex
        from schedule_helper.codex_capabilities import CAPABILITY_CHECKS

        panel = self.make_panel("codex")
        reason = CAPABILITY_CHECKS["protocol_account"]
        result = codex.CodexStatus(True, False, codex.SUPPORTED_VERSION, reason,
                                   metadata_status="policy", status_code="isolation", isolation_check="protocol_account")
        with patch.object(codex, "check_subscription", return_value=result):
            panel.codex_check.click()
            self.wait(panel.codex_check.isEnabled)
        self.assertIn(reason, panel.codex_status.text())
        panel.copy_diagnostics.click()
        copied = QApplication.clipboard().text()
        self.assertIn(f"{reason} [protocol_account]", copied)
        self.assertIn("CLI 자료 전송 시도 · 없음", copied)
