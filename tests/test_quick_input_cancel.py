import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
import unittest

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "Qt test requires PySide6")
class QuickInputCancelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["schedule-quick-input-test", "-platform", "offscreen"])

    def wait(self, predicate):
        finish = monotonic() + 5
        while not predicate() and monotonic() < finish:
            QTest.qWait(10)
        self.assertTrue(predicate(), "The worker result did not reach the dialog.")

    def test_late_success_cannot_register_after_cancel(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_input import QuickInput

        title = "보고서 제출"
        original = f"연간 보고서 원문\n{title} 마감: 2028-02-29"
        memo = "추가 확인 사항"
        response = json.dumps({"tasks": [{"title": title, "due_date": "2028-02-29",
                                         "date_status": "explicit", "date_evidence": "2028-02-29"}]})
        started, release = Event(), Event()
        attempts = []

        def engine(text, images, *, cancel):
            attempts.append((json.loads(text), cancel))
            if len(attempts) == 1:
                started.set()
                if not release.wait(5):
                    raise AssertionError("The test did not release the simulated response.")
            return response  # Delivery may race with cancellation after a real CLI has returned.

        with TemporaryDirectory() as directory:
            database = Path(directory) / "quick-cancel.sqlite3"
            with DesktopStore(database) as store:
                store.set_setting("ai_engine", "claude-code")
                store.set_setting("ai_review_mode", "1")
                source_id = store.create_source(original, memo=memo)
                dialog = QuickInput(store, source_id=source_id, analyze=engine)
                try:
                    dialog.show()
                    self.app.processEvents()
                    QTest.mouseClick(dialog.analyze_button, Qt.MouseButton.LeftButton)
                    self.wait(started.is_set)
                    self.assertTrue(dialog.cancel_button.isVisible())
                    self.assertTrue(dialog.typed.isReadOnly())
                    QTest.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
                    self.assertTrue(attempts[0][1].is_set())
                    self.assertFalse(dialog.cancel_button.isEnabled())
                    release.set()
                    self.wait(lambda: dialog.attempt is None)
                    pending = store.source(source_id)
                    self.assertEqual((pending["input"], pending["memo"], pending["state"]), (original, memo, "pending"))
                    self.assertFalse(pending["has_receipt"] or pending["failed"] or pending["proposals"])
                    self.assertEqual(store.tasks(), [])
                    self.assertIn("취소했습니다", dialog.message.text())
                    self.assertFalse(dialog.cancel_button.isVisible())
                    self.assertTrue(dialog.manual.isEnabled())

                    QTest.mouseClick(dialog.analyze_button, Qt.MouseButton.LeftButton)
                    self.wait(lambda: dialog.attempt is None)
                    self.assertEqual(len(attempts), 2)
                    self.assertEqual(attempts[0][0], attempts[1][0])
                    self.assertEqual([row["title"] for row in store.tasks()], [title])
                finally:
                    release.set()
                    dialog.close()
            with DesktopStore(database) as reopened:
                tasks = reopened.tasks()
                self.assertEqual([task["title"] for task in tasks], [title])
                self.assertEqual(reopened.linked_sources(tasks[0]["id"])[0]["id"], source_id)


if __name__ == "__main__":
    unittest.main()
