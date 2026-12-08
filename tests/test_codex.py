import json
import os
from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import ANY, patch

from schedule_helper import codex
from schedule_helper._claude_process import ProcessInterrupted

try:
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


class CodexStatusTests(unittest.TestCase):
    def test_codex_registration_and_general_features_have_distinct_availability_messages(self):
        from schedule_helper.ai_selection import CODEX, engine_problem

        with patch.object(codex, "registration_transport_available", return_value=True):
            self.assertIsNone(engine_problem(CODEX, source_registration=True))
            self.assertEqual(engine_problem(CODEX), "현재 Codex는 빠른 입력 등록만 지원합니다.")
        with patch.object(codex, "registration_transport_available", return_value=False):
            self.assertIn("Windows용 공식 CLI", engine_problem(CODEX, source_registration=True))
            self.assertIn("Windows용 공식 CLI", engine_problem(CODEX))

    def check(self, *, version="0.165.0", login=(0, ["Logged in using ChatGPT"])):
        @contextmanager
        def installation(_work, _deadline):
            yield Path("codex.exe")

        with (patch.object(codex, "_signed_installation", installation),
              patch.object(codex, "registration_transport_available", return_value=True),
              patch.object(codex, "_installed_version", return_value=version) as read_version,
              patch.object(codex, "_run", return_value=login) as run):
            return codex.check_subscription(timeout=5), run, read_version

    def test_sa06_install_and_default_login_are_the_only_two_checks_and_send_nothing(self):
        status, run, version = self.check()
        self.assertEqual((status.installed, status.subscription, status.version, status.status_code),
                         (True, True, "0.165.0", None))
        self.assertTrue(status.analysis_available)
        self.assertEqual([call.args[1] for call in run.call_args_list], [["login", "status"]])
        env = run.call_args.args[3]
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("CODEX_API_KEY", env)

    def test_sa05_any_installed_version_is_accepted_without_a_version_policy(self):
        for version in ("0.100.0", "0.174.0", "0.999.1-alpha.3"):
            with self.subTest(version=version):
                status, _run, _version = self.check(version=version)
                self.assertTrue(status.subscription)
                self.assertEqual(status.version, version)
        self.assertFalse(hasattr(codex, "version_problem"))

    def test_logged_out_and_unreadable_login_states_name_the_next_action(self):
        status, _run, _ = self.check(login=(1, ["Not logged in"]))
        self.assertEqual((status.installed, status.subscription, status.status_code), (True, False, "auth"))
        status, _run, _ = self.check(login=(0, ["Logged in using an API key: synthetic"]))
        self.assertEqual((status.subscription, status.status_code), (False, "login_unverified"))
        self.assertNotIn("synthetic", status.message)

    def test_missing_unsigned_and_unsupported_platform_installations_are_reported_without_a_model_call(self):
        @contextmanager
        def missing(_work, _deadline):
            raise ProcessInterrupted("unavailable")
            yield

        with patch.object(codex, "registration_transport_available", return_value=True), \
                patch.object(codex, "_signed_installation", missing):
            status = codex.check_subscription(timeout=5)
        self.assertEqual((status.installed, status.subscription, status.status_code), (False, False, "unavailable"))
        with patch.object(codex, "registration_transport_available", return_value=False):
            self.assertEqual(codex.check_subscription().status_code, "unsupported_platform")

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


if __name__ == "__main__":
    unittest.main()
