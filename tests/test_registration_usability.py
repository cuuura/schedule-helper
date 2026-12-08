"""Exercise the real Workspace chat-to-registration flow with isolated local fixtures."""

from contextlib import contextmanager
import csv
from datetime import date
import json
import os
from pathlib import Path
from runpy import run_path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf


AI_TITLE = "안전 점검표 제출"
AI_DUE = "2028-05-12"
AI_SOURCE = f"{AI_TITLE} 기한 {AI_DUE}"


def _succeed_as_local_cli(marker, args):
    fixture = run_path(str(Path(__file__).with_name("claude_cli_fixture.py")))
    send, reply, read = (fixture[key] for key in ("emit", "result", "receive"))
    if "--version" in args:
        print("2.1.332 (Claude Code)")
        return
    if "auth" in args:
        send(dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty",
                  subscriptionType="pro", apiKeySource="none"))
        return
    for command, answer in (
        ("initialize", dict(commands=[], account=dict(apiProvider="firstParty"))),
        ("mcp_status", dict(mcpServers=[])),
        ("get_context_usage", dict(memoryFiles=[], mcpTools=[])),
    ):
        request = read()
        assert request["type"] == "control_request" and request["request_id"] == command
        send(dict(type="control_response", response=dict(subtype="success", request_id=command,
                  pending_permission_requests=[], pending_user_dialog_requests=[], response=answer)))
    preflight = read()["message"]["content"]
    assert len(preflight) == 1 and preflight[0]["text"].startswith("Isolation preflight.")
    send(dict(type="system", subtype="init", tools=[], plugins=[], mcp_servers=[], skills=[], apiKeySource="none",
              permissionMode="dontAsk", cwd=os.getcwd()))
    reply('{"tasks":[]}')
    content = read()["message"]["content"]
    assert len(content) == 1 and json.loads(content[0]["text"])["materials"] == [AI_SOURCE]
    with Path(marker).open("a", encoding="ascii") as log:
        log.write("analyzed\n")
    reply(json.dumps({"tasks": [dict(title=AI_TITLE, due_date=AI_DUE, date_status="explicit",
                                   date_evidence=AI_SOURCE)]}, ensure_ascii=False))


if __name__ == "__main__" and sys.argv[1:2] == ["--local-fixture"]:
    _succeed_as_local_cli(sys.argv[2], sys.argv[3:])
    raise SystemExit(0)


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QDate, QEventLoop, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QApplication, QCalendarWidget, QDialog, QDialogButtonBox, QFileDialog, QLineEdit, QMessageBox,
    )
    from schedule_helper.desktop import Workspace
    from schedule_helper.qt_board import CalendarDay
except ImportError:
    QApplication = None

from schedule_helper import claude
from schedule_helper.desktop_store import DesktopStore, MAX_SOURCE_TEXT
from schedule_helper.operations import resume_analyses


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class RegistrationUsabilityTests(TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "schedule.db"
        self.marker = self.path.with_name("recorded.txt")
        session = mock.patch.object(claude, "_SESSION", claude._SessionPolicy())
        session.start()
        self.addCleanup(session.stop)

    @contextmanager
    def window(self):
        with DesktopStore(self.path) as store:
            resume_analyses(store)
            window = Workspace(store)
            window.clock.stop()
            window.show()
            self.app.processEvents()
            try:
                yield window, store
            finally:
                if window.dialog and window.dialog.isVisible():
                    window.dialog.reject()
                window.close()
                self.app.processEvents()

    @contextmanager
    def executable_fixture(self, available, *, failure_mode="auth"):
        test_file = Path(__file__).resolve()
        if available:
            command = [str(test_file), "--local-fixture", str(self.marker)]
        else:
            command = [str(test_file.with_name("claude_cli_fixture.py")), failure_mode, str(self.marker)]

        @contextmanager
        def fixture(_deadline):
            yield [sys.executable, "-I", "-S", *command], sys.executable, None

        with mock.patch.object(claude, "_verified_binary", fixture), mock.patch.object(claude, "_check_policy"):
            yield

    def paste_new_notice(self, window, source):
        window.store.set_setting("ai_engine", "claude-code")
        window.toggle_chat()
        chat = window.chat
        self.assertIsNone(chat.task_id)
        self.assertTrue(chat.question.isEnabled())
        self.app.clipboard().setText(source)
        QTest.keyClick(chat.question, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(chat.question.text(), source)
        QTest.keyClick(chat.question, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(chat.question.text(), "")
        self.assertTrue(window.dialog.isVisible())
        return window.dialog

    def analyze(self, dialog):
        self.assertTrue(dialog.analyze_button.isEnabled())
        dialog.analyze_button.click()
        self.assertIsNotNone(dialog.attempt)
        # Run the same Qt event loop as the desktop so its CLI and pipe-reader
        # threads can acquire the interpreter while waiting for the queued result.
        loop = QEventLoop()
        timer = QTimer(singleShot=True)
        timer.timeout.connect(loop.quit)
        dialog.analysis_changed.connect(loop.quit)
        timer.start(30000)
        if dialog.attempt is not None:
            loop.exec()
        dialog.analysis_changed.disconnect(loop.quit)
        timer.stop()
        self.assertIsNone(dialog.attempt, dialog.message.text())

    def assert_reopened(self, source_id, title, due, input_text):
        with self.window() as (window, store):
            tasks = store.tasks()
            self.assertEqual([(task["title"], task["due"]) for task in tasks], [(title, due)])
            task_id = tasks[0]["id"]
            self.assertEqual([record["id"] for record in store.linked_sources(task_id)], [source_id])
            self.assertEqual(store.source(source_id)["input"], input_text)
            self.assertEqual(store.source(source_id)["state"], "approved")
            self.assertFalse(store.sources())
            window.view_month = date.fromisoformat(due).replace(day=1)
            window.navigate("달력")
            cell = next(window.grid.itemAt(index).widget() for index in range(window.grid.count())
                        if isinstance(window.grid.itemAt(index).widget(), CalendarDay)
                        and window.grid.itemAt(index).widget().day.isoformat() == due)
            self.assertIn(title, cell.accessibleDescription())
            destination = self.path.with_name("출력.csv")
            with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(destination), "CSV UTF-8 (*.csv)")):
                window.plan_panel._export()
            with destination.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([(row["번호"], row["업무명"], row["마감일"]) for row in rows], [(str(task_id), title, due)])

    def test_blocked_subscription_keeps_pasted_source_and_manual_deadline_after_restart(self):
        original = "참여 확인서 제출 안내"
        title, due = "참여 확인서 제출", "2028-02-29"
        with self.window() as (window, store):
            dialog = self.paste_new_notice(window, original)
            source_id = dialog.source_id
            self.assertEqual(store.source(source_id)["input"], original)
            with self.executable_fixture(available=False):
                self.analyze(dialog)
            self.assertFalse(self.marker.exists())  # Authentication stopped before source input.
            self.assertEqual(store.source(source_id)["state"], "pending")
            self.assertTrue(store.source(source_id)["failed"])
            self.assertTrue(dialog.manual.isEnabled())
            self.assertFalse(store.tasks())
            dialog.reject()
            window.navigate("미처리 자료함")
            window.process_inbox_source(source_id)
            dialog = window.dialog
            self.assertEqual(dialog.source_id, source_id)
            self.assertFalse(self.marker.exists())
            entered = []

            def submit_manual(form):
                name, deadline = form.findChildren(QLineEdit, options=Qt.FindChildOption.FindDirectChildrenOnly)
                entered.append((name.text(), deadline.text()))
                picker = form.findChild(QCalendarWidget)
                picker.clicked.emit(QDate.fromString(due, "yyyy-MM-dd"))
                buttons = form.findChild(QDialogButtonBox)
                save = buttons.button(QDialogButtonBox.StandardButton.Save)
                name.setText("참여\t확인서")
                save.click()
                entered.append((form.result(), deadline.text()))
                name.setText(title)
                save.click()
                return form.result()

            with mock.patch.object(QDialog, "exec", submit_manual):
                dialog.manual.click()
            self.assertEqual(entered, [(original, ""), (QDialog.DialogCode.Rejected, due)])
            self.assertFalse(dialog.isVisible())
        self.assert_reopened(source_id, title, due, original)

    def test_isolation_failure_keeps_source_and_explains_the_stopped_request(self):
        notice = "합성 일정 안내\n예비 수강 신청은 2027년 1월 28일부터 29일까지입니다."
        with self.window() as (window, store):
            dialog = self.paste_new_notice(window, notice)
            with self.executable_fixture(available=False, failure_mode="tool_inventory"):
                self.analyze(dialog)
            self.assertFalse(self.marker.exists())
            self.assertEqual(store.source(dialog.source_id)["input"], notice)
            dialog.show()  # reopened after the background failure
            self.assertTrue(dialog.analyze_button.isEnabled())
            self.assertTrue(dialog.manual.isEnabled())
            self.assertIn("도구", dialog.message.text())
            self.assertTrue(dialog.copy_diagnostics.isVisible())
            dialog.copy_diagnostics.click()
            report = self.app.clipboard().text()
            self.assertIn("tool_inventory", report)
            self.assertIn("Codex", report)
            self.assertNotIn(notice, report)
            self.assertNotIn(str(self.path), report)

    def test_fixture_executable_submits_real_ui_task_once_with_visible_date_and_csv(self):
        with self.window() as (window, store):
            store.set_setting("command_review_mode", "confirm")
            dialog = self.paste_new_notice(window, AI_SOURCE)
            source_id = dialog.source_id
            with self.executable_fixture(available=True):
                self.analyze(dialog)
            self.assertEqual(self.marker.read_text(encoding="ascii").splitlines(), ["analyzed"])
            self.assertEqual(store.source(source_id)["state"], "ready", dialog.message.text())
            self.assertFalse(store.tasks())
            candidate = dialog.results.item(0)
            self.assertIn(AI_DUE, candidate.text())
            candidate.setCheckState(Qt.CheckState.Checked)
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                dialog.approve_button.click()
                self.assertFalse(dialog.isVisible())
                dialog.approve()
            self.assertEqual(len(store.tasks()), 1)
            self.assertEqual(store.approve(source_id, [0]), 0)
        self.assert_reopened(source_id, AI_TITLE, AI_DUE, AI_SOURCE)
        self.assertEqual(self.marker.read_text(encoding="ascii").splitlines(), ["analyzed"])

    def test_chat_clipboard_preserves_multiline_source_and_unsaved_oversize_text(self):
        notice = "합성 공문 안내\n" + "가" * 4_200 + "\n심화반\t마감 2028-02-29"
        oversized = notice + "나" * (MAX_SOURCE_TEXT + 1 - len(notice))
        with self.window() as (window, store):
            window.toggle_chat()
            chat = window.chat
            self.assertIsNone(chat.task_id)
            self.app.clipboard().setText(oversized)
            QTest.keyClick(chat.question, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(chat.question.text(), oversized)
            QTest.keyClick(chat.question, Qt.Key.Key_Return)
            self.assertFalse(store.sources())
            self.assertIsNone(window.dialog)
            self.assertEqual(chat.question.text(), oversized)
            self.assertIn(f"{MAX_SOURCE_TEXT:,}", chat.notice.text())
            QTest.keyClick(chat.question, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(chat.question.text(), oversized + "\n")
            self.assertFalse(store.sources())

            chat.question.selectAll()
            self.app.clipboard().setText(notice)
            QTest.keyClick(chat.question, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(chat.question.text(), notice)
            QTest.keyClick(chat.question, Qt.Key.Key_Return)
            self.app.processEvents()
            ident = window.dialog.source_id
            self.assertEqual(store.source(ident)["input"], notice)
            self.assertEqual(chat.question.text(), "")
        with self.window() as (_, store):
            self.assertEqual(store.source(ident)["input"], notice)
            self.assertEqual(store.source(ident)["state"], "pending")
            self.assertEqual(len(store.sources()), 1)
