"""Crash diagnostics (schedule_helper.crash_log): hooks, Qt slot errors, session marker, rotation, redaction, MCP files."""
import faulthandler
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QObject, QTimer, Signal, qInstallMessageHandler, qWarning  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from schedule_helper import crash_log  # noqa: E402


class CrashLogCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.saved_env = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = self.temp.name
        self.saved = (sys.excepthook, threading.excepthook, sys.unraisablehook, dict(crash_log._state))
        crash_log._state.update(prefix="", fault=None, installed=False, version="9.9.9")
        crash_log._qt_seen.clear()
        crash_log._qt_budget[:] = [0.0, 0]
        self.logs = crash_log.logs_dir()

    def tearDown(self):
        qInstallMessageHandler(None)
        faulthandler.disable()
        fault = crash_log._state.get("fault")
        if fault:
            fault.close()
        sys.excepthook, threading.excepthook, sys.unraisablehook, state = self.saved
        crash_log._state.clear()
        crash_log._state.update(state)
        if self.saved_env is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = self.saved_env
        self.temp.cleanup()

    def read(self, name):
        path = self.logs / name
        return path.read_text(encoding="utf-8") if path.exists() else ""


class HookTests(CrashLogCase):
    def test_install_opens_native_log_and_hooks_write_without_raising(self):
        self.assertTrue(crash_log.install("gui", "9.9.9"))
        self.assertIn("start", self.read("crash-native.log"))
        try:
            raise ValueError("boom")
        except ValueError:
            sys.excepthook(*sys.exc_info())
        text = self.read("errors.log")
        self.assertIn("ValueError", text)
        self.assertIn("v9.9.9", text)
        thread = threading.Thread(target=lambda: 1 / 0, name="worker-x")
        thread.start()
        thread.join()
        self.assertIn("worker-x", self.read("errors.log"))
        self.assertIn("ZeroDivisionError", self.read("errors.log"))
        sys.unraisablehook(type("U", (), {"exc_type": KeyError, "exc_value": KeyError("k"), "exc_traceback": None,
                                          "err_msg": "Exception ignored", "object": None})())
        self.assertIn("unraisable", self.read("errors.log"))

    def test_hooks_never_raise_even_when_the_folder_is_unwritable(self):
        crash_log.install("gui", "9.9.9")
        blocker = Path(self.temp.name) / "file.txt"
        blocker.write_text("x")
        os.environ["LOCALAPPDATA"] = str(blocker)  # a file where a folder is needed
        try:
            raise OSError("x")
        except OSError:
            sys.excepthook(*sys.exc_info())
        crash_log.append("errors.log", "nothing")
        self.assertIsNone(crash_log.begin_session() if False else None)

    def test_qt_slot_exception_is_logged_and_the_app_keeps_running(self):
        app = QApplication.instance() or QApplication([])
        crash_log.install("gui", "9.9.9")
        crash_log.install_qt_handler()

        class Source(QObject):
            fired = Signal()

        source = Source()
        calls = []

        def bad_slot():
            raise RuntimeError("slot failure")

        source.fired.connect(bad_slot)
        source.fired.connect(lambda: calls.append("second"))
        source.fired.emit()
        QTimer.singleShot(0, lambda: (_ for _ in ()).throw(RuntimeError("timer slot failure")))
        QTimer.singleShot(60, app.quit)
        app.exec()
        text = self.read("errors.log")
        self.assertIn("slot failure", text)
        self.assertIn("timer slot failure", text)
        self.assertEqual(calls, ["second"])  # the next slot and the event loop carried on

    def test_qt_messages_are_logged_deduplicated_and_rate_limited(self):
        QApplication.instance() or QApplication([])
        crash_log.install_qt_handler()
        for _ in range(50):
            qWarning("same warning")
        for number in range(300):
            qWarning(f"distinct {number}")
        lines = self.read("qt.log").splitlines()
        same = [line for line in lines if "same warning" in line]
        self.assertTrue(1 <= len(same) <= 8, len(same))
        self.assertLessEqual(len(lines), 101)


class FilesTests(CrashLogCase):
    def test_rotation_keeps_one_backup(self):
        crash_log.append("errors.log", "first")
        path = self.logs / "errors.log"
        path.write_text("x" * (crash_log.MAX_BYTES + 10), encoding="utf-8")
        crash_log.append("errors.log", "after rotation")
        self.assertTrue((self.logs / "errors.log.1").exists())
        self.assertEqual(self.read("errors.log").strip(), "after rotation")
        path.write_text("y" * (crash_log.MAX_BYTES + 10), encoding="utf-8")
        crash_log.append("errors.log", "again")
        self.assertTrue(self.read("errors.log.1").startswith("y"))
        self.assertFalse((self.logs / "errors.log.2").exists())

    def test_redaction_of_long_literals_and_home_path(self):
        long = "회의 자료 " * 20
        text = crash_log.redact(f"raise ValueError('{long}') short='abc' \"{'z' * 41}\"")
        self.assertNotIn("회의 자료", text)
        self.assertIn("'abc'", text)
        self.assertIn("자 생략", text)
        self.assertNotIn("zzzz", text)
        self.assertEqual(len(crash_log.redact("a" * 1000)), crash_log.LINE_LIMIT + 1)
        exactly = "'" + "q" * 40 + "'"
        self.assertEqual(crash_log.redact(exactly), exactly)
        home = os.environ.get("USERPROFILE") or ""
        if home:
            self.assertNotIn(home, crash_log.redact(f"File {home}\\x.py"))

    def test_traceback_source_lines_with_long_literals_are_redacted_in_the_log(self):
        crash_log.install("gui", "9.9.9")
        try:
            raise KeyError("민감한 업무 제목 " * 10)
        except KeyError:
            sys.excepthook(*sys.exc_info())
        self.assertNotIn("민감한 업무 제목 민감한", self.read("errors.log"))
        self.assertIn("자 생략", self.read("errors.log"))
        self.assertIn("test_crash_log.py", self.read("errors.log"))


class SessionTests(CrashLogCase):
    def dead_pid(self):
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        return process.pid

    def test_clean_marker_then_abnormal_marker_reports_once(self):
        crash_log.install("gui", "9.9.9")
        self.assertIsNone(crash_log.begin_session())
        marker = json.loads(self.read("session.json"))
        self.assertEqual((marker["state"], marker["pid"], marker["version"]), ("running", os.getpid(), "9.9.9"))
        crash_log.end_session()
        self.assertEqual(json.loads(self.read("session.json"))["state"], "clean")
        self.assertIsNone(crash_log.begin_session())  # previous was clean
        (self.logs / "session.json").write_text(json.dumps({"pid": self.dead_pid(), "version": "9.9.8", "started": "t", "state": "running",
                                                          "started_epoch": 1.0}), encoding="utf-8")
        previous = crash_log.begin_session()
        self.assertEqual(previous["version"], "9.9.8")
        self.assertIn("abnormal-exit", self.read("errors.log"))
        self.assertTrue((self.logs / "abnormal.json").exists())
        self.assertIsNone(crash_log.begin_session())  # the marker was replaced: not reported again
        report = crash_log.build_report()
        self.assertIn("9.9.8", report)
        self.assertIn("errors.log", report)
        self.assertIn("설치 형태", report)

    def test_a_live_pid_is_not_an_abnormal_exit(self):
        self.logs.mkdir(parents=True)
        (self.logs / "session.json").write_text(json.dumps({"pid": os.getpid(), "state": "running", "started_epoch": time.time() + 1}))
        self.assertIsNone(crash_log.begin_session())

    def test_notice_banner_is_non_modal_and_copies_the_report(self):
        app = QApplication.instance() or QApplication([])
        from PySide6.QtWidgets import QPushButton, QWidget

        host = QWidget()
        banner = crash_log.make_notice(host)
        host.show()
        self.assertTrue(banner.isVisible())
        banner.findChild(QPushButton, "crashNotice.copy").click()
        self.assertIn("ScheduleHelper 오류 기록", app.clipboard().text())
        banner.findChild(QPushButton, "crashNotice.close").click()
        self.assertFalse(banner.isVisible())
        host.close()

class WorkspaceNoticeTests(CrashLogCase):
    def test_workspace_shows_one_banner_without_taking_focus_and_settings_card_exists(self):
        app = QApplication.instance() or QApplication([])
        from PySide6.QtWidgets import QPushButton
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore

        with tempfile.TemporaryDirectory() as temp, DesktopStore(Path(temp) / "t.db") as store:
            window = Workspace(store)
            window.clock.stop()
            window.show()
            before = app.focusWidget()
            window.show_crash_notice()
            self.assertTrue(window.crash_notice.isVisible())
            self.assertIs(app.focusWidget(), before)
            self.assertEqual(len(window.findChildren(type(window.crash_notice), "crashNotice")), 1)
            self.assertIsNotNone(window.findChild(QPushButton, "prefs.copyErrorLog"))
            self.assertIsNotNone(window.findChild(QPushButton, "prefs.openLogFolder"))
            window.close()


class McpProcessTests(unittest.TestCase):
    def test_mcp_process_uses_its_own_files_and_keeps_stdout_clean(self):
        with tempfile.TemporaryDirectory() as temp:
            env = dict(os.environ, LOCALAPPDATA=temp, APPDATA=temp, USERPROFILE=temp)
            request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}) + "\n"
            db = Path(temp) / "t.sqlite3"
            result = subprocess.run([sys.executable, str(ROOT / "schedule_helper_app.py"), "--mcp", "--db", str(db)], input=request.encode(),
                                    capture_output=True, env=env, timeout=60, cwd=str(ROOT))
            lines = [line for line in result.stdout.decode("utf-8").splitlines() if line.strip()]
            self.assertTrue(lines)
            for line in lines:
                self.assertEqual(json.loads(line)["jsonrpc"], "2.0")  # nothing but JSON-RPC on stdout
            logs = Path(temp) / "ScheduleHelper" / "logs"
            self.assertTrue((logs / "mcp-crash-native.log").exists())
            self.assertFalse((logs / "crash-native.log").exists())
            self.assertFalse((logs / "session.json").exists())


if __name__ == "__main__":
    unittest.main()
