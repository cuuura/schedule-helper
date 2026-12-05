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

    def test_habit_create_edit_delete_are_reviewed_and_restore_history(self):
        create = self.offer("회의록 습관을 기본 시각 09:30으로 추가해 줘", "CREATE_HABIT",
                            {"kind": "default_clock", "match_text": "회의록", "effect": "09:30"})
        self.assertEqual(self.store.work_habits(), [])
        self.assertEqual(self.service.apply(*create), 1)
        ident = self.store.work_habits()[0]["id"]
        edit = self.offer("회의록 습관 기본 시각을 10:30으로 수정해 줘", "EDIT_HABIT",
                          {"habit_id": ident, "kind": "default_clock", "match_text": "회의록", "effect": "10:30"})
        self.assertEqual(self.service.apply(*edit), 1)
        self.assertEqual(self.store.work_habits()[0]["effect"], "10:30")
        delete = self.offer("회의록 습관을 삭제해 줘", "DELETE_HABIT", {"habit_id": ident})
        self.assertEqual(self.service.apply(*delete), 1)
        self.assertFalse(self.store.work_habits()[0]["enabled"])
        self.assertEqual(self.service.undo(delete[0]), 1)
        self.assertEqual(self.store.work_habits()[0]["effect"], "10:30")
        self.assertTrue(self.store.work_habits()[0]["enabled"])

    def test_rule_command_cannot_invent_scope_or_effect(self):
        from schedule_helper.workspace_habit_commands import habit_command_explicit

        data = {"kind": "default_clock", "match_text": "회의록", "effect": "09:30"}
        for question in ("회의록 습관으로 09:30 가능할까요?", "회의록 습관을 08:30으로 추가해 줘",
                         "보고서 습관을 09:30으로 추가해 줘", "회의록 습관을 09:30으로 추가하지 마"):
            with self.subTest(question=question):
                self.assertFalse(habit_command_explicit(question, "CREATE_HABIT", data))

    def test_command_payload_only_discloses_enabled_habits_named_in_the_request(self):
        match = self.store.save_habit("default_clock", "회의록", "09:30")
        self.store.save_habit("reminder_start", "별도 내부 점검", "4")
        disabled = self.store.save_habit("split", "회의록", "separate")
        self.store.save_habit("split", "회의록", "separate", habit_id=disabled, expected_revision=1, enabled=False)

        routine = self.service.begin("회의록 업무의 기한을 알려 줘")
        self.assertEqual(routine["habits"], [])
        request = self.service.begin("회의록 습관 기본 시각을 10:00으로 수정해 줘")
        self.assertEqual(request["habits"], [{"id": match, "kind": "default_clock", "match_text": "회의록", "revision": 1}])
        self.assertEqual(request["categories"], [])
