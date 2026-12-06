from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import json

from schedule_helper.claude import propose_task_commands
from schedule_helper.command_store import CommandReceiptError, CommandService
from schedule_helper.command_contract import parse_operations
from schedule_helper.desktop_store import DesktopStore


class ChatContextTests(unittest.TestCase):
    def test_conversation_answer_replays_and_carries_only_the_same_exact_scope(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "assistant.db"
            with DesktopStore(path) as store:
                commands = CommandService(store)
                a = store.add_manual("예산 정산")
                b = store.add_manual("시설 점검")
                selected = commands.begin("어떤 순서가 좋아?", [a], conversation_only=True)
                commands.record_receipt(selected["id"], dict(schema_version=1, request_id=selected["request_key"],
                                        operations=[], message="정산 자료부터 확인하세요."))
                commands.record_local_read("오늘 업무", "무관한 원문 요약")
            with DesktopStore(path) as store:
                commands = CommandService(store)
                commands.resume()
                self.assertEqual(commands.conversation(2)[1]["answer"], "정산 자료부터 확인하세요.")
                same = commands.begin("그다음에는?", [a], conversation_only=True)
                self.assertEqual(same["prior_turns"], [dict(question="어떤 순서가 좋아?", reply="정산 자료부터 확인하세요.")])
                self.assertEqual(commands.begin("그다음에는?", [b], conversation_only=True)["prior_turns"], [])
                self.assertEqual(commands.begin("그다음에는?", conversation_only=True)["prior_turns"], [])
                self.assertEqual(commands.begin("완료 처리해 줘", [a])["prior_turns"], [])
                with patch("schedule_helper.claude._run_request", return_value="{}") as run:
                    propose_task_commands(same)
                payload = json.loads(run.call_args.args[0])
                self.assertIs(payload["conversation_only"], True)
                self.assertNotIn("무관한 원문", run.call_args.args[0])
                self.assertIn("operations must be empty", run.call_args.args[4])

    def test_conversation_only_does_not_apply_even_explicit_mutation_or_workspace_read(self):
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "assistant.db") as store:
            commands = CommandService(store)
            task = store.add_manual("시설 점검")
            for op in (dict(id="done", action="SET_STATUS", target="t1", payload=dict(status="DONE")),
                       dict(id="read", action="QUERY_TASKS", payload={})):
                request = commands.begin("시설 점검 완료해 줘", [task], conversation_only=True)
                with self.assertRaises(CommandReceiptError):
                    commands.save(request["id"], dict(schema_version=1, request_id=request["request_key"], operations=[op]))
                commands.resume()
            self.assertFalse(commands.pending())
            self.assertEqual(store.tasks()[0]["status"], "할 일")
            with self.assertRaises(ValueError):
                commands.begin("어떻게 생각해?", [task, store.add_manual("다른 업무")], conversation_only=True)

    def test_version_one_message_must_be_bounded_and_reply_only(self):
        base = dict(schema_version=1, request_id="one", operations=[])
        self.assertEqual(parse_operations({**base, "message": "짧은 한국어 답변"}, request_key="one")["message"], "짧은 한국어 답변")
        for message in ("", "가" * 1001, "첫줄\0다음줄", 1):
            with self.subTest(message=str(message)[:12]), self.assertRaises(ValueError):
                parse_operations({**base, "message": message}, request_key="one")
        with self.assertRaises(ValueError):
            parse_operations({**base, "message": "응답", "operations": [dict(id="one", action="GET_BRIEFING", payload={})]},
                             request_key="one")

    def test_read_only_followup_gets_fresh_clarification_in_its_chat_session(self):
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "assistant.db") as store:
            commands = CommandService(store)
            task = store.add_manual("시설 점검")
            prior = commands.begin("기한을 옮기고 싶어", [task])
            commands.save(prior["id"], dict(schema_version=1, request_id=prior["request_key"], operations=[],
                                            clarifications=["어느 날짜로 옮길까요?"]))
            followup = commands.begin("다음 주야", [task], conversation_only=True, include_clarification=True)
            self.assertEqual(followup["prior_turns"], [dict(question="기한을 옮기고 싶어", reply="어느 날짜로 옮길까요?")])
            commands.save(followup["id"], dict(schema_version=1, request_id=followup["request_key"], operations=[],
                                               message="다음 주 중 정확한 날짜가 필요합니다."))
            store.set_setting("chat_session", "next-session")
            self.assertEqual(commands.begin("다음 주야", [task], conversation_only=True, include_clarification=True)["prior_turns"], [])

    def test_followup_contains_only_same_task_clarifications_and_current_question(self):
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "assistant.db") as store:
            commands = CommandService(store)
            a = store.add_manual("예산 정산")
            b = store.add_manual("시설 점검")
            for task, phrase in [(a, "어느 날짜로 옮길까요?"), (b, "점검 장소는 어디인가요?")]:
                prior = commands.begin("기한을 옮기고 싶어", [task])
                commands.save(prior["id"], dict(schema_version=1, request_id=prior["request_key"],
                              operations=[], clarifications=[phrase]))
            self.assertEqual(commands.clarification_target()["id"], b)
            commands.record_local_read("오늘 할 일", "목록")
            self.assertIsNone(commands.clarification_target())
            current = commands.begin("다음 주야", [a])
            with patch("schedule_helper.claude._run_request", return_value="{}") as run:
                propose_task_commands(current)
            payload = json.loads(run.call_args.args[0])
            self.assertEqual(payload["user_question"], "다음 주야")
            self.assertEqual(payload["prior_turns"], [
                {"question": "기한을 옮기고 싶어", "reply": "어느 날짜로 옮길까요?"}])
            self.assertNotIn("점검 장소", run.call_args.args[0])
            self.assertFalse(commands.begin("새 업무 만들기")["prior_turns"])
