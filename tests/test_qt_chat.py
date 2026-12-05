from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest

try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "Qt test requires PySide6")
class NativeTaskChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["schedule-helper-native-test", "-platform", "offscreen"])

    def setUp(self):
        from schedule_helper.desktop_store import DesktopStore

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "tasks.sqlite3")
        self.addCleanup(self.store.close)
        self.task = self.store.add_manual("시설 안전 점검", "2028-05-11")

    def _pane(self, engine):
        from schedule_helper.qt_chat import TaskChat

        pane = TaskChat(self.store, engine=engine)
        self.addCleanup(pane.close)
        pane.show()
        return pane

    def _until(self, condition):
        until = monotonic() + 5
        while not condition() and monotonic() < until:
            QTest.qWait(10)
        self.assertTrue(condition(), "Expected state was never delivered to Qt")

    def _answer_confirmation(self, pane, approve):
        def respond():
            dialog = QApplication.activeModalWidget()
            if isinstance(dialog, QMessageBox):
                button = QMessageBox.StandardButton.Yes if approve else QMessageBox.StandardButton.No
                dialog.button(button).click()

        QTimer.singleShot(50, respond)
        QTest.mouseClick(pane.apply, Qt.MouseButton.LeftButton)

    def test_review_can_be_cancelled_then_confirmed(self):
        engine_calls = []

        def engine(title, question, prior_date, *, context, cancel):
            engine_calls.append((title, question, prior_date, context, cancel.is_set()))
            return dict(action="DEADLINE", date="2028-05-12", answer="마감일을 확인하세요.")

        pane = self._pane(engine)
        self.assertFalse(pane.question.isEnabled())
        pane.set_task(self.task)
        pane.question.setText("마감을 2028-05-12로 변경해 주세요.")
        QTest.mouseClick(pane.send_button, Qt.MouseButton.LeftButton)
        self._until(lambda: pane.pending is not None)
        self.assertEqual(engine_calls, [("시설 안전 점검", "마감을 2028-05-12로 변경해 주세요.", "2028-05-11", [], False)])
        self.assertIn("2028-05-11 → 2028-05-12", pane.change.text())
        self.assertEqual(self.store.tasks()[0]["due"], "2028-05-11")
        self._answer_confirmation(pane, False)
        self.assertEqual(self.store.tasks()[0]["due"], "2028-05-11")
        self._answer_confirmation(pane, True)
        self.assertEqual(self.store.tasks()[0]["due"], "2028-05-12")
        self.assertFalse(pane.review.isVisible())
        self.assertTrue(pane.undo_button.isVisible())
        QTimer.singleShot(50, lambda: QApplication.activeModalWidget().button(QMessageBox.StandardButton.Yes).click())
        QTest.mouseClick(pane.undo_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.store.tasks()[0]["due"], "2028-05-11")
        QTest.mouseClick(pane.new_button, Qt.MouseButton.LeftButton)
        self.assertEqual(pane.history.toPlainText(), "")

    def test_offline_failure_is_visible_and_no_action_runs(self):
        from schedule_helper.claude import ClaudeError

        def unavailable(*_, **__):
            raise ClaudeError("auth")

        pane = self._pane(unavailable)
        pane.set_task(self.task)
        pane.question.setText("완료했습니다.")
        QTest.mouseClick(pane.send_button, Qt.MouseButton.LeftButton)
        self._until(lambda: pane.job is None)
        self.assertIn("구독으로 로그인", pane.notice.text())
        self.assertIn("구독으로 로그인", pane.history.toPlainText())
        self.assertFalse(pane.review.isVisible())
        self.assertIsNone(self.store.tasks()[0]["completed_utc"])


if __name__ == "__main__":
    unittest.main()
