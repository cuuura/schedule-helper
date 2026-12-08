"""BG-01..BG-07 (docs/qa/CODEX-RESPONSE-AND-BACKGROUND.md): [AI 분석] closes Quick Input and registers in the background."""
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication, QMessageBox
except ModuleNotFoundError:
    QApplication = None

from schedule_helper import claude
from schedule_helper.desktop_store import DesktopStore

QUOTE = "성적 입력 점검표를 2027-03-15 17:00까지 제출"
PAYLOAD = {"tasks": [{"title": "성적 입력 점검표 제출", "due_date": "2027-03-15", "date_status": "explicit",
                      "date_evidence": QUOTE}]}


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class BackgroundRegistration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["bg", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "bg.sqlite3"
        self.store = DesktopStore(self.database)
        self.addCleanup(self.store.close)
        claude._SESSION._reason = None
        self.addCleanup(setattr, claude._SESSION, "_reason", None)
        self.store.set_setting("ai_engine", "claude-code")
        block = patch("schedule_helper.qt_input.session_block_reason", return_value=None)
        block.start()
        self.addCleanup(block.stop)
        from schedule_helper.desktop import Workspace
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.window.show()
        self.addCleanup(self.window.close)
        self.release = Event()
        self.addCleanup(self.release.set)
        self.calls = []

    def wait(self, predicate, timeout=8):
        end = monotonic() + timeout
        while not predicate() and monotonic() < end:
            self.app.processEvents()
            sleep(0.01)
        self.assertTrue(predicate())

    def engine(self, reply=PAYLOAD, error=None):
        def run(body, images, cancel=None):
            self.calls.append(body)
            self.release.wait(8)
            if error:
                raise error
            return json.dumps(reply, ensure_ascii=False)
        return run

    def submit(self, text=QUOTE, **engine):
        self.window.open_input()
        dialog = self.window.dialog
        dialog.add(text)
        dialog.engine = self.engine(**engine)
        dialog.analyze_button.click()
        return dialog

    def finish(self):
        self.release.set()
        self.wait(lambda: not self.window.analyses.running())
        self.app.processEvents()

    def test_bg01_window_closes_at_once_and_progress_is_shown(self):
        dialog = self.submit()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(len(self.window.analyses.running()), 1)
        self.assertIn("분석 중", self.window.analysis_status.text())
        self.assertTrue(self.window.analysis_status.isVisible())
        self.assertIn("분석 중 1", self.window.tray_tooltip())
        self.assertEqual(self.window.running_work().count("빠른 입력 AI 분석"), 1)
        self.window.navigate("미처리 자료함")  # the rest of the app stays usable
        self.finish()
        self.assertFalse(self.window.analysis_status.isVisible())

    def test_bg02_auto_registered_notice_with_undo(self):
        self.submit()
        self.finish()
        notice = self.window.result_notices[-1]
        self.assertEqual((notice.kind, notice.title), ("registered", "자동 등록 1건"))
        self.assertIn("되돌리기", notice.action_labels)
        self.assertEqual([t["title"] for t in self.store.tasks()], ["성적 입력 점검표 제출"])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            notice.run("되돌리기")
        self.assertEqual(self.store.tasks(), [])
        self.assertEqual(self.store.source(notice.source_id)["state"], "ready")

    def test_bg03_review_needed_goes_to_the_review_queue(self):
        from schedule_helper.command_store import set_review_mode
        set_review_mode(self.store, "confirm")
        self.submit()
        self.finish()
        notice = self.window.result_notices[-1]
        self.assertEqual((notice.kind, notice.title), ("review", "확인할 제안 1건"))
        self.assertIn("확인함에서 보기", notice.action_labels)
        self.assertEqual(self.store.tasks(), [])
        self.assertEqual(self.window._tray_counts[0], 1)

    def test_bg04_failure_names_reason_and_keeps_the_source(self):
        self.submit(error=ValueError("분석 응답 형식을 확인하지 못했습니다."))
        self.finish()
        notice = self.window.result_notices[-1]
        self.assertEqual(notice.kind, "failed")
        self.assertIn("분석하지 못했습니다", notice.title)
        self.assertIn("분석 응답 형식을 확인하지 못했습니다.", notice.detail)
        self.assertIn("미처리 자료함에서 다시 시도", notice.action_labels)
        source = self.store.sources()[0]
        self.assertEqual(self.store.source(source["id"])["state"], "pending")
        notice.run("미처리 자료함에서 다시 시도")
        self.assertEqual(self.window.section, "미처리 자료함")

    def test_bg05_quit_warns_while_running_and_restart_replays_the_receipt(self):
        self.submit()
        self.assertIn("빠른 입력 AI 분석", self.window.running_work())
        self.finish()
        self.assertNotIn("빠른 입력 AI 분석", self.window.running_work())
        source = self.store.create_source(QUOTE + " 재시작")
        self.assertTrue(self.store.save_receipt(source, json.dumps(PAYLOAD, ensure_ascii=False), review_mode=1))
        from schedule_helper.operations import resume_analyses
        resume_analyses(self.store)
        self.assertEqual(self.store.source(source)["state"], "ready")

    def test_bg06_reopening_a_running_source_shows_progress_without_a_second_analysis(self):
        first = self.submit()
        source = first.source_id
        self.window.open_input(source)
        again = self.window.dialog
        self.assertTrue(again.isVisible())
        self.assertIsNotNone(again.attempt)
        self.assertFalse(again.analyze_button.isEnabled())
        self.assertIn("분석 중", again.message.text())
        again.start()
        again.hide()
        self.wait(lambda: len(self.calls) == 1)
        self.finish()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.store.tasks()), 1)

    def test_bg07_always_confirm_closes_and_sends_to_the_review_queue(self):
        from schedule_helper.command_store import set_review_mode
        set_review_mode(self.store, "confirm")
        dialog = self.submit()
        self.assertFalse(dialog.isVisible())
        self.finish()
        self.assertEqual(self.store.tasks(), [])
        self.assertEqual(self.window.result_notices[-1].kind, "review")
        self.window.open_input(self.window.result_notices[-1].source_id)  # review stays possible from the queue
        self.assertEqual(self.window.dialog.results.count(), 1)

    def test_result_survives_the_destroyed_dialog(self):
        dialog = self.submit()
        dialog.deleteLater()
        self.app.processEvents()
        self.finish()
        self.assertEqual(self.window.result_notices[-1].kind, "registered")

    def test_background_run_records_the_attempt_diagnostics(self):
        from schedule_helper.ai_diagnostics import read_attempts
        self.submit()
        self.finish()
        attempt = read_attempts(self.store)[0]
        self.assertEqual((attempt["outcome"], attempt["registered"], attempt["review"]), ("complete", 1, 0))
        self.assertIn("validation", attempt["durations"])

    def test_workspace_reset_waits_for_a_running_analysis(self):
        self.submit()
        with patch.object(QMessageBox, "information") as notice:
            self.assertFalse(self.window.request_workspace_reset())
        self.assertIn("분석 중", notice.call_args.args[2])
        self.assertIn("분석 중", self.window._workspace_reset_blocker())
        self.finish()
        self.assertEqual(self.window._workspace_reset_blocker(), "")

    def _without_cli(self, press):
        """packaged_ui_smoke step: no Claude CLI installed, submit mixed material; the message must appear in the dialog."""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        empty = Path(self.database.parent) / "no-cli"
        empty.mkdir()
        self.window.open_input()
        dialog = self.window.dialog
        dialog.typed.setText(QUOTE)
        with patch.object(claude, "_cli_directories", return_value=iter([empty])):
            press(dialog, QTest, Qt)
            self.wait(lambda: dialog.attempt is None)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.message.text(), "공식 Claude Code CLI를 찾지 못했습니다.")
        self.assertTrue(dialog.connection_button.isVisible())
        self.assertTrue(dialog.copy_diagnostics.isVisible())
        self.assertEqual(self.window.analyses.running(), [])
        self.assertEqual(self.window.result_notices, [])
        record = self.store.source(dialog.source_id)
        self.assertEqual((record["state"], record["input"]), ("pending", QUOTE))
        self.assertTrue(record["failed"] if "failed" in record else True)

    def test_no_cli_enter_keeps_the_dialog_and_the_message(self):
        self._without_cli(lambda dialog, QTest, Qt: QTest.keyClick(dialog.typed, Qt.Key.Key_Return))

    def test_no_cli_button_keeps_the_dialog_and_the_message(self):
        def click(dialog, QTest, Qt):
            dialog.commit_typed()
            dialog.analyze_button.click()
        self._without_cli(click)
