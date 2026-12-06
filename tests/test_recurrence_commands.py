from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.command_contract import parse_operations
from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore
from schedule_helper.recurrence_commands import intent, mutate, restore, snapshot
from schedule_helper.recurrence_schedule import RecurrenceRule


def envelope(action, payload, target=None, request="repeat-example"):
    operation = dict(id="first", action=action, payload=payload)
    if target is not None:
        operation["target"] = target
    return dict(schema_version=1, request_id=request, operations=[operation])


class RecurrenceCommandTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "rules.sqlite3")
        self.addCleanup(self.store.close)
        self.plan = PlanningStore(self.store)

    def test_parser_and_intent_require_the_correct_command_source_target_and_dates(self):
        raw = envelope("CREATE_REPEAT", {"title": "시설 확인", "rule": {"first": "2032-01-20", "frequency": "monthly"}})
        with self.assertRaises(ValueError):
            parse_operations(raw, request_key="repeat-example", zone="source_analysis")
        operation = parse_operations(raw, request_key="repeat-example")["operations"][0]
        self.assertTrue(intent("시설 확인을 2032-01-20부터 매월 반복 규칙으로 등록해 주세요.", operation, None))
        self.assertFalse(intent("시설 확인을 2032-01-21부터 매월 반복 규칙으로 등록해 주세요.", operation, None))
        self.assertFalse(intent("시설 확인을 2032-01-20부터 매월 반복 규칙으로 등록하지 마세요.", operation, None))
        with self.assertRaises(ValueError):
            parse_operations(envelope("STOP_REPEAT", {}, "t1"), request_key="repeat-example")
        with self.assertRaises(ValueError):
            parse_operations(envelope("SKIP_REPEAT", {"date": None}, "r1"), request_key="repeat-example")
        raw["operations"][0]["payload"]["rule"]["frequency"] = "arbitrary"
        with self.assertRaises(ValueError):
            parse_operations(raw, request_key="repeat-example")

    def test_individual_skip_and_rollback_follow_the_same_storage_writer(self):
        rule_id = self.plan.add_repeat("월별 사업 확인", RecurrenceRule(date(2032, 2, 10), "monthly"),
                                       through=date(2032, 1, 1))
        before = snapshot(self.store._connection, rule_id)
        operation = dict(action="SKIP_REPEAT", payload={"date": "2032-02-10"})
        self.assertTrue(intent("월별 사업 확인 반복의 2032-02-10 회차를 건너뛰어 주세요.", operation, before))
        with self.store._write() as db:
            self.assertEqual(mutate(self.store, db, rule_id, operation), rule_id)
        after = snapshot(self.store._connection, rule_id)
        preview = self.plan.preview_recurrences(date(2032, 2, 1), date(2032, 3, 25))
        self.assertEqual([item.due for item in preview], [date(2032, 3, 10)])
        with self.store._write() as db:
            restore(db, rule_id, before, after)
        preview = self.plan.preview_recurrences(date(2032, 2, 1), date(2032, 3, 25))
        self.assertEqual([item.due for item in preview], [date(2032, 2, 10), date(2032, 3, 10)])

    def test_conversation_routes_create_read_update_skip_and_stop_through_review(self):
        service = CommandService(self.store)
        self.store.set_setting("command_review_mode", "risk")  # P8: 자동 처리 now applies these at once (test_auto_mode)

        def propose(question, action, payload, rule_id=None):
            request = service.begin(question, repeat_ids=(rule_id,) if rule_id else ())
            token = "r1" if rule_id else None
            result = service.save(request["id"], envelope(action, payload, token, request=request["request_key"]))
            self.assertEqual((result["applied"], result["pending"]), (0, 1))
            review = service.review(request["id"])
            self.assertIsNotNone(review)
            return request["id"], review["fingerprint"]

        self.assertEqual(self.plan.recurrences(), [])
        create = propose("시설 확인을 2032-01-20부터 매월 반복 규칙으로 등록해 주세요.", "CREATE_REPEAT",
                         {"title": "시설 확인", "rule": {"first": "2032-01-20", "frequency": "monthly"}})
        self.assertEqual(self.plan.recurrences(), [])
        self.assertEqual(service.apply(*create), 1)
        rule_id = self.plan.recurrences()[0]["id"]
        self.assertIn("시설 확인 · 매월", service.local_read("반복 규칙 목록 보여 주세요."))
        write = propose("시설 확인 반복 규칙을 분기로 변경해 주세요.", "UPDATE_REPEAT",
                        {"rule": {"first": "2032-01-20", "frequency": "quarterly"}}, rule_id)
        self.assertEqual(service.apply(*write), 1)
        self.assertEqual(self.plan.recurrences()[0]["frequency"], "quarterly")
        skip = propose("시설 확인 반복의 2032-01-20 회차를 건너뛰어 주세요.", "SKIP_REPEAT",
                       {"date": "2032-01-20"}, rule_id)
        self.assertEqual(service.apply(*skip), 1)
        self.assertEqual(self.plan.preview_recurrences(date(2032, 1, 1), date(2032, 3, 30)), [])
        self.assertEqual(service.undo(skip[0]), 1)
        self.assertEqual(len(self.plan.preview_recurrences(date(2032, 1, 1), date(2032, 3, 30))), 1)
        stop = propose("시설 확인 반복을 중단해 주세요.", "STOP_REPEAT", {}, rule_id)
        self.assertEqual(service.apply(*stop), 1)
        self.assertFalse(self.plan.recurrences()[0]["is_active"])
        self.assertEqual(service.apply(*stop), 0)

    def test_conversation_rejects_a_stale_repeat_approval(self):
        rule = RecurrenceRule(date(2032, 1, 20), "monthly")
        rule_id = self.plan.add_repeat("시설 확인", rule, through=date(2032, 1, 1))
        service = CommandService(self.store)
        request = service.begin("시설 확인 반복을 중단해 주세요.", repeat_ids=(rule_id,))
        service.save(request["id"], envelope("STOP_REPEAT", {}, "r1", request=request["request_key"]))
        review = service.review(request["id"])
        self.assertTrue(self.plan.update_repeat(rule_id, 1, "시설 확인", rule, through=date(2032, 1, 1)))
        with self.assertRaises(ValueError):
            service.apply(request["id"], review["fingerprint"])
        self.assertTrue(self.plan.recurrences()[0]["is_active"])
