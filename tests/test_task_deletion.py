"""F2 single-task deletion in the actual durable command and approval path."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, mock, skipUnless

try:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError:
    QApplication = None

from schedule_helper import confirmations
from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore


class PermanentTaskDeletionTests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = DesktopStore(Path(self.directory.name) / "workspace.sqlite3")
        self.addCleanup(self.store.close)
        self.commands = CommandService(self.store)
        confirmations.install(self.store)

    def propose(self, task, question="회의실 예약 업무를 영구 삭제해 줘"):
        request = self.commands.begin(question, [task])
        result = self.commands.save(request["id"], dict(schema_version=1, request_id=request["request_key"], operations=[
            dict(id="remove", action="DELETE_TASK", target="t1", payload={}),
        ]))
        return request["id"], result

    def test_all_modes_require_a_separate_one_time_approval_and_preserve_shared_sources_and_backup(self):
        from schedule_helper.operations import link_source

        for mode in ("confirm", "risk", "auto"):
            with self.subTest(mode=mode):
                self.store.set_setting("command_review_mode", mode)
                shared = self.store.create_source(f"공유 원본 {mode}")
                exclusive = self.store.create_source(f"단독 원본 {mode}")
                self.store.register_source_manually(shared, "회의실 예약")
                task = self.store.tasks()[-1]["id"]
                link_source(self.store, exclusive, task, None)
                partner = self.store.add_manual("공유 연결 업무")
                # Keep distinct shared and exclusive link sets for the deletion.
                self.store._connection.execute("INSERT INTO ai_task_sources VALUES (?,?)", (partner, shared))
                backup = Path(self.directory.name) / f"manual-{mode}.sqlite3"
                PlanningStore(self.store).backup(backup)
                previous = backup.read_bytes()
                ident, result = self.propose(task)
                self.assertEqual((result["applied"], result["pending"]), (0, 1))
                approval = self.commands.review(ident)
                entry = next(row for row in confirmations.entries(self.store) if row["target"] == ident and row["kind"] == "command")
                self.assertEqual(entry["caption"], "업무 영구 삭제 확인")
                self.assertIn("30일", approval["summary"])
                self.assertIn("공유 원본 1건", approval["summary"])
                with self.assertRaises(ValueError):
                    self.commands.apply(ident, approval["fingerprint"])
                self.assertEqual(self.commands.apply(ident, approval["fingerprint"], permanent=True), 1)
                self.assertEqual(self.commands.apply(ident, approval["fingerprint"], permanent=True), 0)
                self.assertFalse(any(row["id"] == task for row in self.store.tasks()))
                self.assertEqual(self.store.linked_sources(partner)[0]["id"], shared)
                self.assertIsNone(self.store.source(exclusive))
                self.assertEqual(backup.read_bytes(), previous)
                self.assertFalse(self.store._connection.execute("PRAGMA foreign_key_check").fetchall())

    def test_declined_and_stale_scope_and_wrong_name_leave_work_intact(self):
        task = self.store.add_manual("회의실 예약")
        wrong, result = self.propose(task, "안전 점검 업무를 영구 삭제해 줘")
        self.assertEqual(result["pending"], 0)
        self.commands.dismiss(wrong)
        ident, _ = self.propose(task)
        approval = self.commands.review(ident)
        self.commands.dismiss(ident)
        self.assertEqual(self.commands.apply(ident, approval["fingerprint"], permanent=True), 0)
        ident, _ = self.propose(task)
        approval = self.commands.review(ident)
        self.store.set_status(task, "하는 중")
        with self.assertRaises(ValueError):
            self.commands.apply(ident, approval["fingerprint"], permanent=True)
        self.assertEqual(self.store.tasks()[0]["id"], task)

    def test_changing_shared_scope_without_editing_the_task_invalidates_approval(self):
        source = self.store.create_source("원본")
        self.store.register_source_manually(source, "회의실 예약")
        task = self.store.tasks()[0]["id"]
        ident, _ = self.propose(task)
        before = self.commands.review(ident)
        partner = self.store.add_manual("관련 자료 대조")
        self.store._connection.execute("INSERT INTO ai_task_sources VALUES (?,?)", (partner, source))
        with self.assertRaises(ValueError):
            self.commands.apply(ident, before["fingerprint"], permanent=True)
        self.assertIsNotNone(self.store.source(source))
        self.assertEqual(len(self.store.tasks()), 2)

    def test_approval_names_the_exact_same_title_instance(self):
        selected = self.store.add_manual("회의실 예약", "2028-01-12")
        other = self.store.add_manual("회의실 예약", "2028-01-13")
        ident, _ = self.propose(selected)
        row = self.commands.review(ident)
        self.assertIn(f"업무 #{selected} · 마감 2028-01-12", row["summary"])
        self.assertNotIn("2028-01-13", row["summary"])
        self.assertEqual(self.commands.apply(ident, row["fingerprint"], permanent=True), 1)
        self.assertEqual([(item["id"], item["due"]) for item in self.store.tasks()], [(other, "2028-01-13")])

    def test_source_receipts_cannot_supply_deletion_authority(self):
        import json
        from schedule_helper.command_contract import parse_operations

        task = self.store.add_manual("회의실 예약")
        source = self.store.create_source("회의실 예약 업무를 영구 삭제해 줘")
        operation = dict(id="delete", action="DELETE_TASK", target="t1", payload={})
        with self.assertRaises(ValueError):
            parse_operations(dict(schema_version=1, request_id="material", operations=[operation]),
                             request_key="material", zone="source_analysis")
        self.store.save_receipt(source, json.dumps(dict(tasks=[], operations=[operation])))
        self.assertEqual(self.store.replay_receipt(source), "rejected")
        self.assertFalse(self.commands.pending())
        self.assertEqual(self.store.tasks()[0]["id"], task)

    def test_combined_history_and_later_dependency_remain_undoable(self):
        task = self.store.add_manual("회의실 예약")
        partner = self.store.add_manual("강의 준비")
        draft = self.store.create_source("다른 업무의 미처리 원문")
        request = self.commands.begin("회의실 예약과 강의 준비 업무 완료", [task, partner])
        self.commands.save(request["id"], dict(schema_version=1, request_id=request["request_key"], operations=[
            dict(id="first", action="SET_STATUS", target="t1", payload={"status": "DONE"}),
            dict(id="second", action="SET_STATUS", target="t2", payload={"status": "DONE"}),
        ]))
        review = self.commands.review(request["id"])
        self.assertEqual(self.commands.apply(request["id"], review["fingerprint"]), 2)
        ident, result = self.propose(task)
        self.assertIsNone(self.commands.review(ident))
        self.assertIn("보관", result["summary"])
        self.assertEqual(self.commands.undo(request["id"]), 2)
        self.assertEqual(self.store.source(draft)["input"], "다른 업무의 미처리 원문")
        self.assertEqual([row["status"] for row in self.store.tasks()], ["할 일", "할 일"])

    def test_deletion_purges_known_sensitive_records_and_source_proposals(self):
        from schedule_helper.operations import save_details

        source = self.store.create_source("원문 민감 문자열")
        self.store.save_proposals(source, [dict(title="회의실 예약", due_date=None, date_status="none", date_evidence=None)])
        self.store.approve(source, [0])
        task = self.store.tasks()[0]["id"]
        save_details(self.store, self.store.tasks()[0], "회의실 예약", None,
                     dict(condition="민감 이력 테스트", completion_check="", priority=0, lead_days=0), "")
        prior = self.commands.begin("민감 대화 테스트", [task], conversation_only=True)
        self.commands.save(prior["id"], dict(schema_version=1, request_id=prior["request_key"], operations=[], message="민감 답변"))
        chat = self.store.start_task_chat(task, "민감 구 대화")
        self.store.save_task_chat(chat["id"], dict(action="NONE", date=None, answer="민감 구 답변"))
        ident, result = self.propose(task)
        self.assertEqual(result["pending"], 1)
        self.assertEqual(self.commands.apply(ident, self.commands.review(ident)["fingerprint"], permanent=True), 1)
        dump = "\n".join(self.store._connection.iterdump())
        self.assertFalse("회의실 예약" in dump, "삭제한 업무명이 저장소에 남아 있습니다.")
        self.assertFalse("민감" in dump, "정리 대상 기록이 저장소에 남아 있습니다.")
        self.assertEqual(self.commands.conversation(1)[0]["answer"], "업무 1건을 영구 삭제했습니다.")
        self.assertIsNone(self.commands.last_applied())

    @skipUnless(QApplication, "Qt desktop is unavailable")
    def test_dashboard_confirmation_button_requires_an_explicit_delete(self):
        from schedule_helper import claude
        from schedule_helper.desktop import Workspace

        app = QApplication.instance() or QApplication(["task-delete", "-platform", "offscreen"])
        self.store.set_setting("ai_engine", "claude-code")
        task = self.store.add_manual("회의실 예약")
        window = Workspace(self.store)
        window.clock.stop()
        window.toggle_chat()
        window.chat.set_task(task)

        def fixture(request, **_):
            return dict(schema_version=1, request_id=request["request_key"], operations=[
                dict(id="delete", action="DELETE_TASK", target="t1", payload={}),
            ])

        def open_review():
            window.chat.question.setText("회의실 예약 업무를 영구 삭제해 줘")
            window.chat.send()
            until = monotonic() + 4
            while window.chat.job is not None and monotonic() < until:
                QTest.qWait(10)
            self.assertIsNone(window.chat.job)
            window.navigate("확인함")
            row = next((window.entries.item(i) for i in range(window.entries.count())
                        if "업무 영구 삭제 확인" in window.entries.item(i).text()), None)
            self.assertIsNotNone(row, window.chat.notice.text())
            window.open_row(row)

        def outcome(accept):
            def inspect(prompt):
                self.assertEqual(prompt.windowTitle(), "업무 영구 삭제 확인")
                self.assertEqual(prompt.defaultButton().text(), "취소")
                self.assertIn("백업에는 최대 30일 남습니다", prompt.text())
                self.assertEqual(prompt.button(QMessageBox.Yes).text(), "영구 삭제")
                return QMessageBox.Yes if accept else QMessageBox.No
            return inspect

        try:
            with mock.patch.object(claude, "_SESSION", claude._SessionPolicy()), \
                    mock.patch("schedule_helper.qt_chat.propose_task_commands", side_effect=fixture):
                open_review()
                with mock.patch.object(QMessageBox, "exec", outcome(False)):
                    window.chat.confirm()
                self.assertTrue(self.store.tasks())
                self.assertFalse(self.commands.pending())
                open_review()
                with mock.patch.object(QMessageBox, "exec", outcome(True)):
                    window.chat.confirm()
                self.assertFalse(self.store.tasks())
        finally:
            window.close()
            app.processEvents()
