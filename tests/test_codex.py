import json
import os
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import ANY, patch

from schedule_helper import codex
from schedule_helper._claude_process import Deadline, ProcessInterrupted

try:
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


class CodexStatusTests(unittest.TestCase):
    def ready_session(self, env, working_dir, inventory, *, system_config=None):
        requests = []

        class Session:
            response = None

            def send(self, data):
                if data is None:
                    return
                request = json.loads(data)
                requests.append(request)
                method = request["method"]
                if method == "initialized":
                    self.response = None
                    return
                results = {
                    "initialize": {"codexHome": env["CODEX_HOME"]},
                    "account/read": {"account": None},
                    "configRequirements/read": {"requirements": None},
                    "config/read": {"layers": [
                        {"name": {"type": "user", "file": str(Path(env["CODEX_HOME"]) / "config.toml")},
                         "config": {"features": {"shell_tool": False, "apps": False, "plugins": False, "hooks": False}}},
                        {"name": {"type": "system"}, "config": system_config or {}},
                    ]},
                    "thread/start": {"thread": {"id": "marker"}, "instructionSources": [],
                                     "approvalPolicy": "never", "cwd": str(working_dir), "modelProvider": "openai"},
                }
                response = inventory if method == "tools/list" else {"result": results[method]}
                self.response = json.dumps({"id": request["id"], **response}).encode()

            def read(self):
                result, self.response = self.response, None
                return result

            def wait(self):
                return 0

        return Session(), requests

    def test_known_signed_in_report_checks_empty_profile_without_model_turn(self):
        unknown = {"error": {"code": -32600, "message": "Invalid request: unknown variant `tools/list`, expected ..."}}
        for inventory, expected in ((unknown, "unsupported"), ({"result": {"tools": []}}, "unverified"),
                                    ({"error": {"code": -32600, "message": "invalid thread ID"}}, "failed")):
            with self.subTest(expect=expected), TemporaryDirectory() as folder:
                root = Path(folder)
                binary = root / "codex.exe"
                requests = []

                def process(command, executable, working_dir, env, deadline):
                    self.assertEqual((command[0], executable), (str(binary), str(binary)))
                    self.assertEqual(command[1:4], ["app-server", "--listen", "stdio://"])
                    self.assertTrue(Path(env["CODEX_HOME"]).is_relative_to(root))
                    self.assertTrue(Path(env["USERPROFILE"]).is_relative_to(root))
                    self.assertNotIn("CODEX_API_KEY", env)
                    session, sent = self.ready_session(env, working_dir, inventory)
                    requests.append(sent)
                    return nullcontext(session)

                with (
                    patch.object(codex, "_run", side_effect=[
                        (0, ["codex-cli 0.174.0"]), (0, ["Logged in using ChatGPT"]),
                    ]),
                    patch.object(codex, "CliProcess", side_effect=process),
                    patch.dict(os.environ, {"CODEX_API_KEY": "synthetic", "CODEX_HOME": "regular-profile"}),
                ):
                    result = codex._read_status(binary, str(root), Deadline(2, None))
                self.assertTrue(result.subscription)
                self.assertFalse(result.analysis_available)
                self.assertEqual(result.metadata_status, expected)
                self.assertEqual([item["method"] for item in requests[0]], [
                    "initialize", "initialized", "account/read", "configRequirements/read", "config/read",
                    "thread/start", "tools/list",
                ])
                self.assertEqual(requests[0][-1]["params"], {"threadId": "marker"})

    def test_connection_diagnostic_codes_distinguish_login_and_version_failures(self):
        for replies, expected in (
            ([(1, [])], "version_unreadable"),
            ([(0, ["codex-cli 0.174.0"]), (1, ["Not logged in"])], "auth"),
            ([(0, ["codex-cli 0.174.0"]), (2, ["untrusted provider text"])], "login_unverified"),
        ):
            with self.subTest(expected=expected), TemporaryDirectory() as work:
                with patch.object(codex, "_run", side_effect=replies):
                    status = codex._read_status(Path("codex.exe"), work, Deadline(2, None))
                self.assertEqual(status.status_code, expected)
                self.assertFalse(status.subscription)

    def test_metadata_process_timeout_does_not_erase_the_verified_login(self):
        with (
            TemporaryDirectory() as work,
            patch.object(codex, "_run", side_effect=[
                (0, ["codex-cli 0.176.0-alpha.24"]), (0, ["Logged in using ChatGPT"]),
            ]),
            patch.object(codex, "CliProcess", side_effect=ProcessInterrupted("timeout")),
        ):
            result = codex._read_status(Path("codex.exe"), work, Deadline(2, None))
        self.assertTrue(result.subscription)
        self.assertFalse(result.analysis_available)
        self.assertEqual(result.metadata_status, "failed")
        self.assertIn("다시", result.message)

    def test_managed_configuration_stops_the_dry_probe_before_starting_a_thread(self):
        with TemporaryDirectory() as work:
            requests = []

            def process(_command, _executable, working_dir, env, _deadline):
                session, sent = self.ready_session(env, working_dir, None, system_config={"marker": True})
                requests.append(sent)
                return nullcontext(session)

            with (
                patch.object(codex, "_run", side_effect=[
                    (0, ["codex-cli 0.174.0"]), (0, ["Logged in using ChatGPT"]),
                ]),
                patch.object(codex, "CliProcess", side_effect=process),
            ):
                result = codex._read_status(Path("codex.exe"), work, Deadline(2, None))
        self.assertTrue(result.subscription)
        self.assertEqual(result.metadata_status, "policy")
        self.assertEqual(requests[0][-1]["method"], "config/read")

    def test_windows_npm_global_install_discovers_the_native_binary(self):
        with TemporaryDirectory() as folder:
            prefix = Path(folder)
            (prefix / "codex.cmd").write_text("fixture", encoding="utf-8")
            modules = prefix / "node_modules" / "@openai"
            vendors = [modules, modules / "codex" / "node_modules" / "@openai"]
            with patch.dict(os.environ, {"PATH": str(prefix)}):
                for vendor in vendors:
                    native = (vendor / "codex-win32-x64" / "vendor" /
                              "x86_64-pc-windows-msvc" / "bin" / "codex.exe")
                    native.parent.mkdir(parents=True)
                    native.touch()
                    with self.subTest(vendor=vendor):
                        self.assertIn(native, list(codex._candidates()))
                bundled = modules / "codex" / "vendor" / "x86_64-pc-windows-msvc" / "bin" / "codex.exe"
                bundled.parent.mkdir(parents=True)
                bundled.touch()
                self.assertIn(bundled, list(codex._candidates()))
                self.assertNotIn(prefix / "codex.cmd", list(codex._candidates()))

    def test_subscription_probe_uses_only_fixed_metadata_commands(self):
        binary = Path("codex.exe")
        with (
            patch.object(codex, "_run", side_effect=[
                (0, ["codex-cli 0.172.0"]),
                (0, ["Logged in using ChatGPT"]),
            ]) as proc,
            patch.object(codex, "CliProcess") as metadata,
        ):
            result = codex._read_status(binary, "sample", Deadline(2, None))
        metadata.assert_not_called()
        self.assertTrue(result.subscription)
        self.assertFalse(result.analysis_available)
        self.assertEqual(result.version, "0.172.0")
        self.assertEqual(result.metadata_status, "unverified")
        self.assertEqual([call.args[1] for call in proc.call_args_list], [["--version"], ["login", "status"]])

    def test_key_based_authorization_does_not_count_as_subscription(self):
        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic", "CODEX_API_KEY": "synthetic"}),
            patch.object(codex, "_run", side_effect=[
                (0, ["codex-cli 0.172.0"]),
                (0, ["Logged in using an API key: synthetic"]),
            ]) as proc,
        ):
            result = codex._read_status(Path("codex.exe"), "sample", Deadline(2, None))
        self.assertFalse(result.subscription)
        self.assertFalse(result.analysis_available)
        self.assertNotIn("synthetic", result.message)
        self.assertNotIn("OPENAI_API_KEY", proc.call_args.args[3])
        self.assertNotIn("CODEX_API_KEY", proc.call_args.args[3])


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class CodexFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["schedule-codex-fallback", "-platform", "offscreen"])

    def wait(self, predicate):
        finish = monotonic() + 5
        while not predicate() and monotonic() < finish:
            QTest.qWait(10)
        self.assertTrue(predicate())

    def test_diagnostics_are_available_independently_of_the_saved_engine(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_ai_settings import AiSettings

        report = codex.CodexStatus(True, True, "0.172.0", codex.ISOLATION_MESSAGE)
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "settings.sqlite3") as store:
            settings = AiSettings(store, lambda: None)
            try:
                settings.show()
                self.app.processEvents()
                self.assertIn("선택 안 함", settings.analysis_engine.text())
                check = settings.codex_check
                self.assertTrue(check.isVisible())
                self.assertTrue(check.isEnabled())
                with patch.object(codex, "check_subscription", return_value=report) as probe:
                    QTest.mouseClick(check, Qt.MouseButton.LeftButton)
                    self.wait(check.isEnabled)
                    probe.assert_called_once_with(cancel=ANY)
                self.assertIn("0.172.0", settings.codex_status.text())
                self.assertEqual(settings.claude_status.text(), "연결 확인 전")
                self.assertIsNone(store.get_setting("ai_engine"))
                settings.use_codex_button.click()
                self.assertTrue(settings.use_claude_button.isVisible())
                self.assertIn("Codex", settings.analysis_engine.text())
                self.assertEqual(store.get_setting("ai_engine"), "codex")
                QTest.mouseClick(settings.use_claude_button, Qt.MouseButton.LeftButton)
                self.assertEqual(store.get_setting("ai_engine"), "claude-code")
                self.assertIn("0.172.0", settings.codex_status.text())
                settings.clear_selection.click()
                self.assertIn("선택 안 함", settings.analysis_engine.text())
            finally:
                settings.close()
                settings.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_claude_login_and_synthetic_registration_report_different_results(self):
        from schedule_helper import claude
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_ai_settings import AiSettings

        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "settings.sqlite3") as store:
            settings = AiSettings(store, lambda: None)
            settings.show()
            try:
                failure = claude.ClaudeError("auth", cli_version="2.1.337", custom_config_ignored=True)
                with (patch.object(claude, "check_connection", side_effect=failure),
                      patch.object(claude, "login_subscription", return_value="2.1.337") as login):
                    settings.claude_check.click()
                    self.wait(settings.claude_check.isEnabled)
                    self.assertIn("구독 로그인이 필요", settings.claude_status.text())
                    self.assertIn("2.1.337", settings.claude_status.text())
                    self.assertIn("CLAUDE_CONFIG_DIR", settings.claude_status.text())
                    self.assertTrue(settings.claude_login.property("primary"))
                    self.assertIsNone(store.get_setting("claude_login_verified_utc"))
                    login.assert_not_called()
                    settings.claude_login.click()
                    self.wait(settings.claude_check.isEnabled)
                    login.assert_called_once_with()
                self.assertIn("2.1.337", settings.claude_status.text())
                self.assertTrue(settings.claude_check.property("primary"))
                self.assertIsNotNone(store.get_setting("claude_login_verified_utc"))
                self.assertEqual(settings.claude_registration.text(), "합성 자료 등록 검증 전")
                dialog = settings.open_subscription_probe()
                dialog.report_completed.emit({"mode": "offline-fixtures", "status": "complete"})
                self.assertEqual(settings.claude_registration.text(), "합성 자료 등록 검증 전")
                dialog.report_completed.emit({"mode": "registration-only", "subscription_check": "verified",
                                              "registration": {"verified": False}})
                self.assertIn("검증 미완료", settings.claude_registration.text())
                dialog.report_completed.emit({"mode": "registration-only", "subscription_check": "verified",
                                              "registration": {"verified": True}})
                self.assertIn("검증 성공", settings.claude_registration.text())
                self.assertIsNotNone(store.get_setting("claude_test_verified_utc"))
                dialog.report_completed.emit({"mode": "registration-only", "subscription_check": "verified",
                                              "cli_version": "2.1.309", "status": "partial",
                                              "registration": {"verified": False, "status": "isolation"}})
                self.assertIn("2.1.309", settings.claude_status.text())
                self.assertIn("격리", settings.claude_registration.text())
                dialog.report_completed.emit({"mode": "auth-only", "subscription_check": "auth",
                                              "cli_version": "2.1.309", "status": "partial"})
                self.assertIn("구독 로그인이 필요", settings.claude_status.text())
                dialog.close()
                self.assertFalse(settings.registration_check.isVisible())
                with patch.object(claude, "check_connection", return_value="2.1.337"):
                    settings.claude_check.click()
                    self.wait(settings.claude_check.isEnabled)
                self.assertIn("격리", settings.claude_registration.text())
                reopened = AiSettings(store, lambda: None)
                self.assertIn("구독 확인", reopened.previous_checks.text())
                self.assertIn("합성 등록", reopened.previous_checks.text())
                self.assertEqual(reopened.claude_status.text(), "연결 확인 전")
                reopened.deleteLater()
            finally:
                settings.close()
                settings.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_legacy_codex_blocks_submission_until_an_explicit_switch_and_retry(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.desktop import Workspace

        original = "이 문서를 읽고 2028-02-29까지 회신하세요."
        memo = "빠른 입력 메모"
        response = json.dumps({"tasks": [{"title": "공문 회신", "due_date": "2028-02-29",
                                         "date_status": "explicit", "date_evidence": "2028-02-29"}]})
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "retry.sqlite3") as store:
            store.set_setting("ai_engine", "codex")
            source_id = store.create_source(original, memo=memo)
            calls = []

            def engine(body, images, *, cancel):
                calls.append(body)
                return response

            window = Workspace(store)
            window.show()
            window.open_input(source_id)
            dialog = window.dialog
            dialog.engine = engine
            try:
                self.app.processEvents()
                self.assertFalse(dialog.analyze_button.isEnabled())
                self.assertTrue(dialog.manual.isEnabled())
                dialog.start()
                self.assertIsNone(dialog.attempt)
                self.assertEqual(store.get_setting("ai_engine"), "codex")
                self.assertIn(codex.ISOLATION_MESSAGE, dialog.message.text())
                with patch.object(window.ai_settings, "diagnose") as diagnose:
                    QTest.mouseClick(dialog.connection_button, Qt.MouseButton.LeftButton)
                    diagnose.assert_called_once_with("codex")
                self.assertEqual(store.get_setting("ai_engine"), "codex")
                self.assertEqual(calls, [])
                QTest.mouseClick(window.ai_settings.use_claude_button, Qt.MouseButton.LeftButton)
                self.assertEqual(store.get_setting("ai_engine"), "claude-code")
                self.assertEqual(calls, [])
                QTest.mouseClick(window.input_return, Qt.MouseButton.LeftButton)
                dialog = window.dialog
                dialog.engine = engine
                self.assertTrue(dialog.analyze_button.isEnabled())
                self.assertFalse(dialog.connection_button.isVisible())
                source = store.source(source_id)
                self.assertEqual((source["input"], source["memo"], source["state"]), (original, memo, "pending"))
                self.assertFalse(source["has_receipt"] or source["failed"])
                QTest.mouseClick(dialog.analyze_button, Qt.MouseButton.LeftButton)
                self.wait(lambda: store.source(source_id)["state"] == "ready")
                self.assertEqual(len(calls), 1)
                self.assertIn(original, calls[0])
                self.assertIn(memo, calls[0])
            finally:
                window.close()
                window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
