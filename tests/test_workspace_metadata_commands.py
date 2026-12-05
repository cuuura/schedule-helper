"""Approved chat operations use the same category and habit records as settings."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore


class MetadataCommandsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "commands.sqlite")
        self.addCleanup(self.store.close)
        self.store.set_setting("command_review_mode", "confirm")
        self.service = CommandService(self.store)

    def offer(self, question, action, payload, *, task=None):
        request = self.service.begin(question, (task,) if task else ())
        operation = dict(id="one", action=action, payload=payload)
        if task:
            operation["target"] = "t1"
        submitted = self.service.save(request["id"], {
            "schema_version": 1, "request_id": request["request_key"], "operations": [operation],
        })
        self.assertEqual((submitted["applied"], submitted["pending"]), (0, 1), submitted)
        review = self.service.review(request["id"])
        return request["id"], review["fingerprint"]

    def test_approved_chat_category_creation_and_rename_use_stable_identity(self):
        create = self.offer("업무 구분 대외협력을 추가해 줘", "CREATE_CATEGORY", {"name": "대외협력"})
        self.assertNotIn("대외협력", self.store.ai_categories())
        self.assertEqual(self.service.apply(*create), 1)
        category = next(row for row in self.store.categories() if row["name"] == "대외협력")
        task = self.store.add_manual("협력 자료 검토")
        self.store.assign_category(task, category["id"])
        rename = self.offer("업무 구분 대외협력을 기관협력으로 이름 변경해 줘", "RENAME_CATEGORY",
                            {"category_id": category["id"], "name": "기관협력"})
        self.assertEqual(self.service.apply(*rename), 1)
        current = self.store.tasks()[0]
        self.assertEqual((current["category_id"], current["category"]), (category["id"], "기관협력"))
        self.assertEqual(self.service.undo(rename[0]), 1)
        self.assertEqual(self.store.tasks()[0]["category"], "대외협력")

    def test_approved_category_assignment_is_task_specific_and_undoable(self):
        target = self.store.add_manual("결산 표 확인")
        self.store.add_manual("독립 업무")
        category = self.store.categories()[1]["id"]
        offered = self.offer("결산 표 확인 업무 구분을 사업/예산으로 변경해 줘", "SET_CATEGORY",
                             {"category_id": category}, task=target)
        self.assertEqual([task["category"] for task in self.store.tasks()], ["", ""])
        self.assertEqual(self.service.apply(*offered), 1)
        self.assertEqual([task["category"] for task in self.store.tasks()], ["사업/예산", ""])
        self.assertEqual(self.service.undo(offered[0]), 1)
        self.assertEqual([task["category"] for task in self.store.tasks()], ["", ""])

    def test_habit_change_after_preview_rejects_old_approval(self):
        ident = self.store.save_habit("default_clock", "회의록", "09:30")
        old = self.offer("회의록 습관 알림을 중단해 줘", "DISABLE_HABIT", {"habit_id": ident})
        self.store.save_habit("default_clock", "회의록", "10:30", habit_id=ident, expected_revision=1)
        with self.assertRaises(ValueError):
            self.service.apply(*old)
        self.assertTrue(self.store.work_habits()[0]["enabled"])
        reviewed = self.offer("회의록 습관 알림을 중단해 줘", "DISABLE_HABIT", {"habit_id": ident})
        self.assertEqual(self.service.apply(*reviewed), 1)
        self.assertFalse(self.store.work_habits()[0]["enabled"])
        self.assertEqual(self.service.undo(reviewed[0]), 1)
        self.assertEqual((self.store.work_habits()[0]["enabled"], self.store.work_habits()[0]["effect"]), (1, "10:30"))
