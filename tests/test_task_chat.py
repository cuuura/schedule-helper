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

    def test_short_deadline_requires_an_unambiguous_existing_month(self):
        from schedule_helper.task_chat import requested_deadlines
        self.assertEqual(requested_deadlines("보고서 마감 18일로 바꿔줘", "2028-05-11"), ("2028-05-18",))
        for request, due in (("마감 18일로 바꿔줘", None), ("마감 30일로 바꿔줘", "2028-02-15"),
                             ("다음 달 마감 18일로 바꿔줘", "2028-05-11")):
            self.assertFalse(requested_deadlines(request, due))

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

    def test_context_is_bounded_and_new_chat_resets_only_selected_task(self):
        draft = dict(action="NONE", date=None, answer="대답" * 240)
        for turn in range(12):
            row = self.store.start_task_chat(self.first, f"질문 {turn} " + "업무" * 300)
            self.store.save_task_chat(row["id"], draft)
        for task_id in (self.first, self.other):
            row = self.store.start_task_chat(task_id, "다음 질문")
            self.assertLessEqual(len(row["context"]), 6)
            self.assertLessEqual(sum(len(i["question"]) + len(i["answer"]) for i in row["context"]), 2400)
            self.assertEqual(bool(row["context"]), task_id == self.first)
        self.store.new_task_chat(self.first)
        reset = self.store.start_task_chat(self.first, "새로운 질문")
        self.assertEqual(reset["context"], [])
        self.assertEqual(len(self.store.current_task_chat_rows(self.first)), 1)
        self.assertGreater(len(self.store.task_chat_rows(self.first)), 1)

    def test_undo_checks_identity_and_intervening_work(self):
        row = self.date_proposal()
        self.store.review_task_chat(row, approve=True, expected_action="DEADLINE", expected_date="2028-05-12")
        self.assertTrue(self.store.undo_task_chat(row, expected_action="DEADLINE", expected_date="2028-05-12"))
        self.assertFalse(self.store.undo_task_chat(row, expected_action="DEADLINE", expected_date="2028-05-12"))
        self.assertEqual(self.task(self.first)["due"], "2028-05-11")
        row = self.date_proposal()
        self.store.review_task_chat(row, approve=True, expected_action="DEADLINE", expected_date="2028-05-12")
        self.store.set_status(self.first, "하는 중")
        with self.assertRaises(ValueError):
            self.store.undo_task_chat(row, expected_action="DEADLINE", expected_date="2028-05-12")
        self.assertEqual(self.task(self.first)["due"], "2028-05-12")


if __name__ == "__main__":
    unittest.main()
