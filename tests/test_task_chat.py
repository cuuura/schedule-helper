from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from schedule_helper.claude import ClaudeError, parse_task_update
from schedule_helper.desktop_store import DesktopStore


class TaskChatTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "tasks.sqlite3")
        self.addCleanup(self.store.close)
        self.first = self.store.add_manual("시설 점검", "2028-05-11")
        self.other = self.store.add_manual("다른 업무", "2028-05-11")

    def task(self, identity):
        return next(task for task in self.store.tasks() if task["id"] == identity)

    def date_proposal(self):
        entry = self.store.start_task_chat(self.first, "마감일을 2028년 5월 12일로 바꿔 주세요.")
        self.assertTrue(self.store.save_task_chat(entry["id"], dict(action="DEADLINE", date="2028-05-12", answer="확인해 주세요.")))
        return entry["id"]

    def test_exact_user_confirmation_only_changes_selected_task(self):
        identity = self.date_proposal()
        self.assertEqual(self.task(self.first)["due"], "2028-05-11")
        with self.assertRaises(ValueError):
            self.store.review_task_chat(identity, approve=True, expected_action="DEADLINE", expected_date="2028-05-13")
        self.assertEqual(self.task(self.first)["due"], "2028-05-11")
        self.assertTrue(self.store.review_task_chat(identity, approve=True, expected_action="DEADLINE", expected_date="2028-05-12"))
        self.assertFalse(self.store.review_task_chat(identity, approve=True, expected_action="DEADLINE", expected_date="2028-05-12"))
        self.assertEqual(self.task(self.first)["due"], "2028-05-12")
        self.assertEqual(self.task(self.other)["due"], "2028-05-11")

    def test_reject_unmentioned_date_and_unknown_mutation(self):
        entry = self.store.start_task_chat(self.first, "기한을 변경하고 싶습니다.")
        with self.assertRaises(ClaudeError):
            parse_task_update({"action": "DELETE", "date": None, "answer": "test"})
        with self.assertRaises(ClaudeError):
            self.store.save_task_chat(entry["id"], dict(action="COMPLETE", date=None, answer="test", task_id=self.other))
        self.store.save_task_chat(entry["id"], dict(action="DEADLINE", date="2028-05-12", answer="test"))
        self.assertEqual(self.store.task_chat_rows()[0]["state"], "answered")
        self.assertFalse(self.store.review_task_chat(entry["id"], approve=True, expected_action="DEADLINE", expected_date="2028-05-12"))

    def test_declined_and_stale_changes(self):
        identity = self.date_proposal()
        self.assertTrue(self.store.review_task_chat(identity, approve=False))
        self.assertEqual(self.task(self.first)["due"], "2028-05-11")
        stale = self.date_proposal()
        self.store._connection.execute("UPDATE task_deadlines SET due_date='2028-05-13' WHERE task_id=?", (self.first,))
        with self.assertRaises(ValueError):
            self.store.review_task_chat(stale, approve=True, expected_action="DEADLINE", expected_date="2028-05-12")
        self.assertEqual(self.task(self.first)["due"], "2028-05-13")

    def test_completion_and_instance_replacement(self):
        invalid = self.store.start_task_chat(self.first, "시설 점검을 마쳤습니다.")
        draft = dict(action="COMPLETE", date=None, answer="완료 여부를 확인하세요.")
        self.store.save_task_chat(invalid["id"], draft)
        # Even a maliciously restored, same-looking target cannot reuse its prior confirmation.
        self.store._connection.execute("UPDATE task_instances SET instance=hex(randomblob(16)) WHERE task_id=?", (self.first,))
        with self.assertRaises(ValueError):
            self.store.review_task_chat(invalid["id"], approve=True, expected_action="COMPLETE")
        self.assertIsNone(self.task(self.first)["completed_utc"])
        current = self.store.start_task_chat(self.first, "시설 점검을 마쳤습니다.")
        self.store.save_task_chat(current["id"], draft)
        self.assertTrue(self.store.review_task_chat(current["id"], approve=True, expected_action="COMPLETE"))
        self.assertIsNotNone(self.task(self.first)["completed_utc"])
        self.assertIsNone(self.task(self.other)["completed_utc"])


if __name__ == "__main__":
    unittest.main()
