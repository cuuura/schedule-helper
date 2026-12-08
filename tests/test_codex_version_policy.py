"""Codex CLI version policy CV-01..CV-07 (docs/qa/CODEX-VERSION-POLICY.md): 0.174.0 or newer may run, every isolation check stays."""
from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, skipIf
from unittest.mock import Mock, patch

from schedule_helper import ai_diagnostics, claude, codex, codex_capabilities as capability, codex_registration as registration
from schedule_helper._claude_process import Deadline, ProcessInterrupted
from schedule_helper.desktop_store import DesktopStore

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None

ALLOWED = ("0.174.0", "0.174.1", "0.180.0", "1.0.0", "0.176.0-alpha.25")
OLDER = ("0.173.9", "0.165.0", "0.163.0", "0.9.99")
UNREADABLE = ("0.174.0-alpha", "0.174.0-rc.1", "", None, "abc", "0.174", "x.y.z", "0.174.0.1x")


def pump(seconds=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)


class VersionRuleTests(TestCase):
    def test_cv01_this_release_and_newer_pass_the_version_check(self):
        for version in ALLOWED:
            with self.subTest(version=version):
                self.assertIsNone(codex.version_problem(version))

    def test_cv02_older_versions_name_installed_required_and_the_update(self):
        for version in OLDER:
            with self.subTest(version=version):
                text = codex.version_problem(version)
                self.assertIn(f"설치됨 {version}", text)
                self.assertIn("0.174.0 이상 필요", text)
                self.assertIn("처음 설치한 방법으로 Codex를 업데이트한 뒤 [연결 확인]을 누르세요. "
                              "방법은 ‘Codex 설치·로그인 안내…’에 있습니다.", text)
                self.assertNotIn("npm", text)
                self.assertNotIn("정확히", text)

    def test_cv04_odd_or_unreadable_versions_block_and_prerelease_sorts_below_its_release(self):
        for version in UNREADABLE:
            with self.subTest(version=version):
                self.assertTrue(codex.version_problem(version))
        self.assertTrue(codex.version_problem("0.174.0-alpha"))
        self.assertIsNone(codex.version_problem("0.174.1-alpha"))
        self.assertIn("읽지 못함", codex.version_problem(""))
        self.assertLess(codex.parse_version("0.174.0-rc.1"), codex.parse_version("0.174.0"))
        self.assertLess(codex.parse_version("0.174.0-alpha"), codex.parse_version("0.174.0-beta"))
        self.assertLess(codex.parse_version("0.173.9"), codex.parse_version("0.174.0-alpha"))

    def test_cv03_the_unverified_version_note_only_appears_above_the_verified_release(self):
        self.assertEqual(codex.unverified_version_note("0.174.0", "protocol_features"), "")
        self.assertEqual(codex.unverified_version_note("0.173.0", "protocol_features"), "")
        self.assertEqual(codex.unverified_version_note(None, "protocol_features"), "")
        note = codex.unverified_version_note("0.180.0", "protocol_features")
        self.assertIn("설치된 Codex 0.180.0은 아직 앱이 검증하지 않은 방식으로 응답했습니다", note)
        self.assertIn("0.174.0", note)
        self.assertTrue(note.endswith("protocol_features"), note)


class IntegrationStatusTests(TestCase):
    def status(self, version, error=None):
        with (TemporaryDirectory() as folder, patch.object(codex, "_installed_version", return_value=version),
              patch.object(codex, "inspect_restricted_session", side_effect=error) as inspect):
            root = Path(folder)
            result = codex._integration_status(Path("codex.exe"), root, root, Deadline(2, None))
        return result, inspect

    def test_cv01_newer_versions_still_run_every_isolation_check(self):
        for version in ALLOWED:
            with self.subTest(version=version):
                result, inspect = self.status(version)
                inspect.assert_called_once()
                self.assertTrue(result.analysis_available)

    def test_cv02_older_version_blocks_before_any_session_starts(self):
        result, inspect = self.status("0.163.0")
        inspect.assert_not_called()
        self.assertFalse(result.analysis_available)
        self.assertEqual(result.isolation_check, "version")
        self.assertIn("설치됨 0.163.0", result.message)
        self.assertIn("0.174.0 이상 필요", result.message)

    def test_cv03_failed_check_on_a_newer_version_is_explained_and_blocks(self):
        result, _ = self.status("0.180.0", capability.CodexCapabilityError("protocol_features"))
        self.assertFalse(result.analysis_available)
        self.assertEqual(result.isolation_check, "protocol_features")
        self.assertIn(capability.CAPABILITY_CHECKS["protocol_features"], result.message)
        self.assertIn("아직 앱이 검증하지 않은", result.message)
        self.assertIn("0.174.0", result.message)
        verified, _ = self.status("0.174.0", capability.CodexCapabilityError("protocol_features"))
        self.assertNotIn("아직 앱이 검증하지 않은", verified.message)

    def test_cv04_unreadable_installed_version_text_blocks(self):
        for version in ("0.174.0-alpha", "9x"):
            with self.subTest(version=version):
                result, inspect = self.status(version)
                inspect.assert_not_called()
                self.assertFalse(result.analysis_available)

    def test_cv02_default_profile_check_reports_old_version_without_calling_it_verified(self):
        with TemporaryDirectory() as work, patch.object(codex, "_run", side_effect=[
                (0, ["codex-cli 0.163.0"]), (0, ["Logged in using ChatGPT"])]):
            with patch.object(codex, "inspect_restricted_session") as inspect:
                result = codex._read_status(Path("codex.exe"), work, Deadline(2, None))
        inspect.assert_not_called()
        self.assertEqual(result.status_code, "unsupported_cli")
        self.assertFalse(result.analysis_available)
        self.assertIn("설치됨 0.163.0", result.message)
        self.assertIn("0.174.0 이상 필요", result.message)
        self.assertNotIn("정확히", result.message)

    def test_cv03_default_profile_check_on_a_newer_version_runs_the_isolation_check(self):
        with TemporaryDirectory() as work, patch.object(codex, "_run", side_effect=[
                (0, ["codex-cli 0.180.0"]), (0, ["Logged in using ChatGPT"])]):
            with patch.object(codex, "inspect_restricted_session",
                              side_effect=capability.CodexCapabilityError("protocol_config")) as inspect:
                result = codex._read_status(Path("codex.exe"), work, Deadline(2, None))
        inspect.assert_called_once()
        self.assertEqual(result.isolation_check, "protocol_config")
        self.assertIn("아직 앱이 검증하지 않은", result.message)


class RegistrationGateTests(TestCase):
    @contextmanager
    def gateway(self, version, session=None, session_error=None):
        with TemporaryDirectory() as directory:
            restricted = Mock(side_effect=session_error) if session_error else Mock(return_value=nullcontext(session))
            with (patch.object(codex, "_signed_installation", return_value=nullcontext(Path(directory) / "codex.exe")),
                  patch.object(codex, "_installed_version", return_value=version),
                  patch.object(codex, "registration_transport_available", return_value=True),
                  patch("schedule_helper.codex_login.integration_profile", return_value=Path(directory)),
                  patch.object(codex, "restricted_session", restricted)):
                yield restricted

    def run_analysis(self, **options):
        sent = Mock()
        with self.assertRaises(registration.CodexRegistrationError) as failure:
            registration.analyze_receipt("합성 일정", transmission_guard=lambda: None, on_source_attempt=sent, **options)
        return failure.exception, sent

    def test_cv01_newer_version_reaches_the_restricted_session(self):
        from test_codex_registration import ScriptedPipe

        for version in ("0.174.1", "0.180.0", "1.0.0"):
            with self.subTest(version=version):
                pipe = ScriptedPipe({"method": "unrecognized", "params": {}}, thread_already_open=True)
                with self.gateway(version, (pipe, "synthetic-thread", 3)) as restricted:
                    failure, _ = self.run_analysis()
                restricted.assert_called_once()
                self.assertEqual(failure.cli_version, version)

    def test_cv02_older_version_never_opens_a_session_or_sends_the_source(self):
        for version in ("0.173.9", "0.163.0"):
            with self.subTest(version=version), self.gateway(version) as restricted:
                failure, sent = self.run_analysis()
                restricted.assert_not_called()
                sent.assert_not_called()
                text = str(failure)
                self.assertIn(f"설치됨 {version}", text)
                self.assertIn("0.174.0 이상 필요", text)
                self.assertEqual(failure.isolation_check, "version")
                self.assertEqual(failure.cli_version, version)

    def test_cv04_unreadable_version_blocks_without_a_session(self):
        for version in ("0.174.0-alpha", "9x"):
            with self.subTest(version=version), self.gateway(version) as restricted:
                failure, sent = self.run_analysis()
                restricted.assert_not_called()
                sent.assert_not_called()
                self.assertEqual(failure.isolation_check, "version")

    def test_cv03_isolation_failure_on_a_newer_version_names_the_check_and_sends_nothing(self):
        with self.gateway("0.180.0", session_error=capability.CodexCapabilityError("protocol_features")):
            failure, sent = self.run_analysis()
        sent.assert_not_called()
        text = str(failure)
        self.assertIn(capability.CAPABILITY_CHECKS["protocol_features"], text)
        self.assertIn("설치된 Codex 0.180.0은 아직 앱이 검증하지 않은 방식으로 응답했습니다", text)
        self.assertTrue(text.endswith("protocol_features"), text)
        self.assertEqual((failure.cli_version, failure.isolation_check), ("0.180.0", "protocol_features"))
        with self.gateway("0.174.0", session_error=capability.CodexCapabilityError("protocol_features")):
            failure, _ = self.run_analysis()
        self.assertNotIn("아직 앱이 검증하지 않은", str(failure))

    def test_cv05_version_change_between_session_check_and_send_still_blocks(self):
        with self.gateway("0.180.0") as restricted:
            failure, sent = self.run_analysis(required_version="0.175.0")
        restricted.assert_not_called()
        sent.assert_not_called()
        self.assertEqual(failure.code, "version_changed")


class DiagnosticCopyTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "schedule.db", product_profile=True)
        self.addCleanup(self.store.close)

    def test_cv06_old_version_copy_names_versions_update_and_never_says_verified(self):
        ai_diagnostics.record(self.store, "codex", "connection", status="unsupported_cli", phase="connection",
                              cli_version="0.163.0", metadata_status="unverified", source_attempted=False,
                              receipt_received=False)
        text = ai_diagnostics.format_report(self.store)
        self.assertIn("0.163.0", text)
        self.assertIn("설치됨 0.163.0", text)
        self.assertIn("0.174.0 이상 필요", text)
        self.assertIn("처음 설치한 방법으로 Codex를 업데이트한 뒤 [연결 확인]을 누르세요", text)
        self.assertNotIn("npm", text)
        self.assertNotIn("정확히", text)
        self.assertNotIn("[verified]", text)
        self.assertNotIn("격리 미검증", text)

    def test_cv06_newer_version_failure_copy_marks_the_version_as_not_yet_verified(self):
        ai_diagnostics.record(self.store, "codex", "analysis", status="isolation_unverified", phase="preflight",
                              cli_version="0.180.0", isolation_check="protocol_features", source_attempted=False,
                              receipt_received=False)
        text = ai_diagnostics.format_report(self.store)
        self.assertIn("protocol_features", text)
        self.assertIn("0.180.0", text)
        self.assertIn("앱이 검증하지 않은 버전", text)


@skipIf(QApplication is None, "Qt requires PySide6")
class SettingsAndQuickInputTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["codex-version", "-platform", "offscreen"])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "schedule.db", product_profile=True)
        self.addCleanup(self.store.close)

    def check(self, report):
        from schedule_helper.qt_ai_settings import AiSettings
        from schedule_helper.settings_changes import SettingsChangeLog

        settings = AiSettings(self.store, lambda: None, log=SettingsChangeLog())
        self.addCleanup(settings.close)
        settings.show()
        with patch("schedule_helper.codex.check_subscription", return_value=report):
            settings.choose_engine("codex")
            settings.diagnose("codex")
            end = time.monotonic() + 10
            while settings._connection_mask is not None and time.monotonic() < end:
                pump(0.05)
        return settings

    def test_cv02_cv06_settings_explain_the_reported_0_163_case(self):
        report = codex.CodexStatus(True, True, "0.163.0", "…", metadata_status="unverified",
                                   status_code="unsupported_cli", isolation_check="version")
        settings = self.check(report)
        text = settings.codex_status.text()
        self.assertIn("설치됨 0.163.0", text)
        self.assertIn("0.174.0 이상 필요", text)
        self.assertIn("업데이트", text)
        self.assertNotIn("정확히", text)
        self.assertNotIn("자료 전송 없음", text)
        self.assertNotIn("확인됨", text)
        self.assertNotIn("npm", text)
        self.assertTrue(settings.codex_setup.isVisibleTo(settings))
        self.assertIn("bold", settings.codex_setup.styleSheet())
        self.assertEqual(settings.status_summary().split(" · ")[-1], "버전 불일치")
        self.assertIn("0.174.0 이상", settings.codex_runtime.text())
        copied = ai_diagnostics.format_report(self.store)
        self.assertIn("설치됨 0.163.0", copied)
        self.assertNotIn("[verified]", copied)

    def test_cv06_settings_name_the_failed_check_on_a_newer_version(self):
        report = codex.CodexStatus(True, True, "0.180.0", "x", metadata_status="policy", status_code="isolation",
                                   isolation_check="protocol_features", integration_subscription=True)
        settings = self.check(report)
        runtime = settings.codex_runtime.text()
        self.assertIn(capability.CAPABILITY_CHECKS["protocol_features"], runtime)
        self.assertIn("아직 앱이 검증하지 않은", runtime)
        self.assertNotIn("확인됨", settings.codex_status.text().split("·")[1] if "·" in settings.codex_status.text() else "")

    def test_cv06_isolation_failure_names_the_unverified_version_and_the_check_without_blocking_the_session(self):
        session = patch.object(claude, "_SESSION", claude._SessionPolicy())
        session.start()
        self.addCleanup(session.stop)
        claude.disable_ai_for_session("isolation", isolation_check="response_command", engine="codex", cli_version="0.180.0")
        self.assertIsNone(claude.session_block_reason())
        from schedule_helper.codex_registration import CodexRegistrationError

        message = str(CodexRegistrationError("isolation", isolation_check="response_command", cli_version="0.180.0"))
        self.assertIn("아직 앱이 검증하지 않은", message)
