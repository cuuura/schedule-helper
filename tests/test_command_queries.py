from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipUnless

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

from schedule_helper.command_store import CommandService, can_begin_without_task, command_requested
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import today


class LocalCommandQueryTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "queries.db")
        self.addCleanup(self.store.close)
        self.service = CommandService(self.store)

    def test_today_and_tomorrow_find_due_tasks_instead_of_title_words(self):
        current = today()
        self.store.add_manual("성적표 제출", current.isoformat())
        self.store.add_manual("회의록 검토", (current + timedelta(days=1)).isoformat())
        self.store.add_manual("오늘 할 일 제목만 비슷한 업무")
        self.assertTrue(command_requested("오늘 일정 알려줘"))
        actual = self.service.local_read("오늘 일정 알려줘")
        self.assertIn("성적표 제출", actual)
        self.assertNotIn("회의록 검토", actual)
        self.assertNotIn("제목만 비슷한", actual)
        self.assertIn("회의록 검토", self.service.local_read("내일 일정 뭐가 있어?"))

    def test_completed_and_active_filters_remain_read_only(self):
        done = self.store.add_manual("서류 제출")
        self.store.add_manual("회의록 검토")
        self.store.set_status(done, "끝남")
        complete = self.service.local_read("완료한 업무 목록 보여줘")
        self.assertIn("서류 제출", complete)
        self.assertNotIn("회의록 검토", complete)
        pending = self.service.local_read("미완료 업무 알려줘")
        self.assertIn("회의록 검토", pending)
        self.assertNotIn("서류 제출", pending)
        self.assertIsNone(self.service.local_read("서류 제출을 완료 처리하고 업무 목록 보여줘"))

    def test_offline_korean_source_contains_query_without_provider(self):
        source = self.store.create_source("교무처 공유 · 강의실 냉방 점검")
        result = self.service.local_read("냉방 원문 찾아줘")
        self.assertIn(f"자료 #{source}", result)
        self.assertIn("냉방 점검", result)

    def test_explicit_tomorrow_creation_keeps_grounded_date(self):
        tomorrow = (today() + timedelta(days=1)).isoformat()
        self.store.set_setting("command_review_mode", "confirm")
        question = "내일 성적표 제출 등록해줘"
        self.assertTrue(command_requested(question))
        self.assertTrue(can_begin_without_task(question))
        self.assertIsNone(self.service.local_read(question))
        for incorrect in (None, (today() + timedelta(days=2)).isoformat()):
            blocked = self.service.begin(question)
            result = self.service.save(blocked["id"], {"schema_version": 1, "request_id": blocked["request_key"], "operations": [
                {"id": "create", "action": "CREATE_TASK", "payload": {"title": "성적표 제출", "date": incorrect}}
            ]})
            self.assertEqual((result["applied"], result["pending"]), (0, 0))
        request = self.service.begin(question)
        result = self.service.save(request["id"], {"schema_version": 1, "request_id": request["request_key"], "operations": [
            {"id": "create", "action": "CREATE_TASK", "payload": {"title": "성적표 제출", "date": tomorrow}}
        ]})
        self.assertEqual(result["pending"], 1)
        self.service.apply(request["id"], self.service.review(request["id"])["fingerprint"])
        self.assertEqual(self.store.tasks()[0]["due"], tomorrow)

    def test_query_text_cannot_authorize_a_write_even_if_sent_to_a_model(self):
        ident = self.store.add_manual("사업 결산")
        request = self.service.begin("사업 결산 완료한 업무 목록 보여줘", [ident])
        receipt = {"schema_version": 1, "request_id": request["request_key"], "operations": [
            {"id": "finish", "action": "SET_STATUS", "target": "t1", "payload": {"status": "DONE"}}
        ]}
        result = self.service.save(request["id"], receipt)
        self.assertEqual((result["applied"], result["pending"]), (0, 0))
        self.assertEqual(self.store.tasks()[0]["status"], "할 일")

    @skipUnless(QApplication, "Qt desktop is unavailable")
    def test_workspace_today_query_runs_while_provider_is_unavailable(self):
        from schedule_helper.desktop import Workspace

        app = QApplication.instance() or QApplication(["command-query", "-platform", "offscreen"])
        self.store.add_manual("시설 점검", today().isoformat())
        window = Workspace(self.store)
        window.clock.stop()
        try:
            window.toggle_chat()
            with mock.patch("schedule_helper.qt_chat.session_block_reason", return_value="AI 연결이 끊겼습니다."), \
                    mock.patch("schedule_helper.qt_chat.propose_task_commands") as provider, \
                    mock.patch("schedule_helper.transmission.authorize") as authorize:
                window.chat.question.setText("오늘 일정 알려줘")
                self.assertTrue(window.chat.send_button.isEnabled())
                window.chat.send_button.click()
                provider.assert_not_called()
                authorize.assert_not_called()
            self.assertIn("시설 점검", window.chat.history.toPlainText())
            self.assertIn("오늘 일정 알려줘", window.chat.history.toPlainText())
            self.assertEqual(self.store.tasks()[0]["status"], "할 일")
        finally:
            window.close()
            app.processEvents()
