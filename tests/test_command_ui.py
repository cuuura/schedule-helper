import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
    from schedule_helper.desktop import Workspace
except ImportError:
    QApplication = None

from schedule_helper import claude
from schedule_helper.desktop_store import DesktopStore


@skipIf(QApplication is None, "Qt desktop is unavailable")
class CommandWindowTests(TestCase):
    def test_ambiguous_submission_keeps_draft_and_exact_target_approval(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as temp, DesktopStore(Path(temp) / "operations.db") as store, \
                mock.patch.object(claude, "_SESSION", claude._SessionPolicy()):
            first = store.add_manual("성적표 제출", "2028-03-01")
            second = store.add_manual("성적표 제출", "2028-04-01")
            window = Workspace(store)
            window.clock.stop()
            window.show()
            window.toggle_chat()
            try:
                chat = window.chat
                user_text = "성적표 제출 마감 2028-04-17로 변경해 줘"
                chat.question.setText(user_text)
                with mock.patch.object(QInputDialog, "getItem", return_value=("", False)), \
                        mock.patch("schedule_helper.qt_chat.propose_task_commands") as provider:
                    chat.send()
                    provider.assert_not_called()
                self.assertEqual(chat.question.text(), user_text)
                self.assertIsNone(chat.job)
                def choose(_self, _title, _label, choices, *_):
                    self.assertEqual(len(choices), 2)
                    return choices[1], True
                def fixture(request, *, cancel, transmission_guard=None):
                    self.assertEqual(request["targets"][0]["due_date"], "2028-04-01")
                    return {"schema_version": 1, "request_id": request["request_key"], "operations": [
                        {"id": "move", "action": "RESCHEDULE_TASK", "target": "t1", "payload": {"date": "2028-04-17"}}
                    ]}
                with mock.patch.object(QInputDialog, "getItem", side_effect=choose), \
                        mock.patch("schedule_helper.qt_chat.propose_task_commands", side_effect=fixture):
                    chat.send()
                    limit = monotonic() + 4
                    while chat.job and monotonic() < limit:
                        QTest.qWait(10)
                self.assertIsNone(chat.job)
                self.assertIn("2028-04-01", chat.change.text())
                self.assertIn("2028-04-17", chat.change.text())
                self.assertEqual([(row["id"], row["due"]) for row in store.tasks()],
                                 [(first, "2028-03-01"), (second, "2028-04-01")])
                window.navigate("확인함")
                window.open_row(window.entries.item(0))
                with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes):
                    chat.confirm()
                self.assertEqual([(row["id"], row["due"]) for row in store.tasks()],
                                 [(first, "2028-03-01"), (second, "2028-04-17")])
            finally:
                window.close()
                app.processEvents()
