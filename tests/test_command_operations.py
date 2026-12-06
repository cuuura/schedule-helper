from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.command_contract import parse_operations
from schedule_helper.command_store import CommandService


def response(request, *operations):
    return dict(schema_version=1, request_id=request["request_key"], operations=list(operations))


class CommandOperationTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "workspace.db"
        self.store = DesktopStore(self.path)
        self.addCleanup(self.store.close)
        self.commands = CommandService(self.store)
        self.store.set_setting("command_review_mode", "confirm")

    def test_document_cannot_request_live_changes_and_dependents_must_be_acyclic(self):
        completion = dict(id="op1", action="SET_STATUS", target="t1", payload={"status": "DONE"})
        with self.assertRaises(ValueError):
            parse_operations(dict(schema_version=1, request_id="req", operations=[completion]),
                             request_key="req", zone="source_analysis")
        operations = [dict(completion, depends_on=["op2"]), dict(completion, id="op2", depends_on=["op1"])]
        with self.assertRaises(ValueError):
            parse_operations(dict(schema_version=1, request_id="req", operations=operations), request_key="req")

    def test_ambiguous_local_match_does_not_create_a_command(self):
        first = self.store.add_manual("성적표 제출", "2028-03-01")
        second = self.store.add_manual("성적표 제출", "2028-04-01")
        self.assertEqual([row["id"] for row in self.commands.candidates("성적표 제출 완료해 줘")], [first, second])
        self.assertFalse(self.commands.pending())

    def test_exact_deadline_review_and_idempotent_atomic_multiple_changes(self):
        task = self.store.add_manual("성적표 제출", "2028-03-01")
        request = self.commands.begin("2028-03-17로 성적표 제출 마감 변경 후 완료", [task])
        self.commands.save(request["id"], response(request,
            dict(id="date", action="RESCHEDULE_TASK", target="t1", payload={"date": "2028-03-17"}),
            dict(id="finish", action="SET_STATUS", target="t1", payload={"status": "DONE"}, depends_on=["date"])))
        review = self.commands.review(request["id"])
        self.assertIn("2028-03-01", review["summary"])
        self.assertIn("2028-03-17", review["summary"])
        self.assertEqual(self.store.tasks()[0]["due"], "2028-03-01")
        with self.assertRaises(ValueError):
            self.commands.apply(request["id"], "incorrect")
        self.assertEqual(self.commands.apply(request["id"], review["fingerprint"]), 2)
        self.assertEqual((self.store.tasks()[0]["due"], self.store.tasks()[0]["status"]), ("2028-03-17", "끝남"))
        self.assertEqual(self.commands.apply(request["id"], review["fingerprint"]), 0)
        self.assertEqual(self.commands.undo(request["id"]), 2)
        self.assertEqual((self.store.tasks()[0]["due"], self.store.tasks()[0]["status"]), ("2028-03-01", "할 일"))

    def test_change_then_revert_invalidates_pending_review(self):
        task = self.store.add_manual("안전표 제출", "2028-03-01")
        request = self.commands.begin("안전표 제출 완료", [task])
        self.commands.save(request["id"], response(request,
            dict(id="done", action="SET_STATUS", target="t1", payload={"status": "DONE"})))
        fingerprint = self.commands.review(request["id"])["fingerprint"]
        self.store.set_status(task, "하는 중")
        self.store.set_status(task, "할 일")
        with self.assertRaises(ValueError):
            self.commands.apply(request["id"], fingerprint)
        self.assertEqual(self.store.tasks()[0]["status"], "할 일")

    def test_risk_default_only_auto_applies_clear_user_instruction(self):
        self.store.set_setting("command_review_mode", None)
        task = self.store.add_manual("안전표 제출", "2028-03-01")
        request = self.commands.begin("안전표 제출 완료하지 마세요", [task])
        self.commands.save(request["id"], response(request,
            dict(id="done", action="SET_STATUS", target="t1", payload={"status": "DONE"})))
        self.assertEqual(self.store.tasks()[0]["status"], "할 일")
        with self.assertRaises(ValueError):
            self.commands.apply(request["id"], self.commands.review(request["id"])["fingerprint"])
        request = self.commands.begin("안전표 제출 완료", [task])
        result = self.commands.save(request["id"], response(request,
            dict(id="done", action="SET_STATUS", target="t1", payload={"status": "DONE"})))
        self.assertEqual(result["applied"], 1)
        self.assertEqual(self.store.tasks()[0]["status"], "끝남")

    def test_questions_conditions_and_quotes_can_never_complete_even_on_approval(self):
        task = self.store.add_manual("안전표 제출")
        self.store.set_setting("command_review_mode", None)
        for statement in ("안전표 제출 완료했나요?", "안전표 제출을 완료하면 알려줘",
                          "안전표 제출은 완료할 예정이야", "공문에 ‘안전표 제출 완료해 주세요’라고 적혀 있어",
                          "안전표 제출 완료로 처리하지 말아 주세요", "안전표 제출 완료했는지 확인해 줘"):
            with self.subTest(statement=statement):
                request = self.commands.begin(statement, [task])
                result = self.commands.save(request["id"], response(request,
                    dict(id="done", action="SET_STATUS", target="t1", payload={"status": "DONE"})))
                self.assertEqual(result["applied"], 0)
                with self.assertRaises(ValueError):
                    self.commands.apply(request["id"], self.commands.review(request["id"])["fingerprint"])
                self.assertEqual(self.store.tasks()[0]["status"], "할 일")

    def test_annual_cancellation_enters_recheck_and_can_undo_before_answer(self):
        from schedule_helper.planning import PlanningStore

        planning = PlanningStore(self.store)
        planning.import_annual("장학 추천\t2025-03-14\t학사\t")
        task = planning.decide_annual(planning.annual_candidates(2026)[0], "올해도 진행")
        request = self.commands.begin("장학 추천 업무 취소해 줘", [task])
        self.commands.save(request["id"], response(request,
            dict(id="cancel", action="SET_STATUS", target="t1", payload={"status": "CANCELLED"})))
        self.assertEqual(self.commands.apply(request["id"], self.commands.review(request["id"])["fingerprint"]), 1)
        self.assertEqual([row["id"] for row in planning.annual_cancellations()], [task])
        self.assertEqual(self.commands.undo(request["id"]), 1)
        self.assertEqual(self.store.tasks()[0]["id"], task)
        self.assertFalse(planning.annual_cancellations())

    def test_raw_receipt_survives_restart_before_review_without_provider(self):
        from schedule_helper.operations import resume_analyses

        task = self.store.add_manual("성적표 제출", "2028-03-01")
        request = self.commands.begin("2028-03-15로 성적표 제출 마감 변경", [task])
        self.assertTrue(self.commands.record_receipt(request["id"], response(request,
            dict(id="change", action="RESCHEDULE_TASK", target="t1", payload={"date": "2028-03-15"}))))
        self.assertFalse(self.commands.pending())
        with DesktopStore(self.path) as reopened:
            resume_analyses(reopened)
            commands = CommandService(reopened)
            pending = commands.review(request["id"])
            self.assertIn("2028-03-15", pending["summary"])
            self.assertEqual(reopened.tasks()[0]["due"], "2028-03-01")
            self.assertEqual(commands.apply(request["id"], pending["fingerprint"]), 1)
            resume_analyses(reopened)
            self.assertEqual(commands.apply(request["id"], pending["fingerprint"]), 0)

    def test_estimated_and_actual_deadlines_survive_restart_as_distinct_fields(self):
        source = self.store.create_source("회의 결과를 다음 주까지 준비하세요.")
        self.assertTrue(self.store.save_proposals(source, [dict(title="회의 결과 준비", due_date="2028-04-07",
                         date_status="inferred", date_evidence="다음 주까지")]))
        self.assertEqual(self.store.approve(source, [0], {0: None}), 1)
        manual = self.store.add_manual("회의 준비 확인", "2028-04-08")
        with DesktopStore(self.path) as restored:
            first, second = restored.tasks()
            self.assertIsNone(first["due"])
            self.assertEqual(first["estimated_due"], "2028-04-07")
            self.assertEqual(first["deadline_raw"], "다음 주까지")
            self.assertEqual(second["id"], manual)
            self.assertEqual((second["due"], second["deadline_source"], second["deadline_precision"]),
                             ("2028-04-08", "user", "date"))

    def test_low_importance_is_distinct_from_actual_deadline_and_survives_restart(self):
        from schedule_helper.operations import save_details

        task = self.store.add_manual("시설 제출", "2028-04-07")
        original = self.store.tasks()[0]
        self.assertEqual(original["importance"], 0)
        save_details(self.store, original, original["title"], original["due"],
                     dict(condition="", completion_check="", priority=0, importance=3, lead_days=0), "")
        with DesktopStore(self.path) as restored:
            row = restored.tasks()[0]
            self.assertEqual((row["id"], row["importance"], row["due"]), (task, 3, "2028-04-07"))

    def test_chat_deadline_change_and_undo_update_document_provenance(self):
        source = self.store.create_source("성적표 제출 기한은 2028-03-01입니다.")
        self.store.save_proposals(source, [dict(title="성적표 제출", due_date="2028-03-01",
                                  date_status="explicit", date_evidence="2028-03-01")])
        self.store.approve(source, [0])
        task = self.store.tasks()[0]
        self.assertEqual(task["deadline_source"], "document")
        request = self.commands.begin("성적표 제출 마감을 2028-03-17로 변경해 줘", [task["id"]])
        self.commands.save(request["id"], response(request,
            dict(id="date", action="RESCHEDULE_TASK", target="t1", payload={"date": "2028-03-17"})))
        self.commands.apply(request["id"], self.commands.review(request["id"])["fingerprint"])
        row = self.store.tasks()[0]
        self.assertEqual((row["due"], row["deadline_source"], row["deadline_raw"]), ("2028-03-17", "user", None))
        self.commands.undo(request["id"])
        row = self.store.tasks()[0]
        self.assertEqual((row["due"], row["deadline_source"], row["deadline_raw"]), ("2028-03-01", "document", "2028-03-01"))

    def test_default_policy_holds_same_task_sequence_together(self):
        self.store.set_setting("command_review_mode", None)
        task = self.store.add_manual("성적표 제출")
        request = self.commands.begin("성적표 제출 이름을 성적표 정리로 변경 후 완료", [task])
        result = self.commands.save(request["id"], response(request,
            dict(id="title", action="UPDATE_TASK", target="t1", payload={"title": "성적표 정리"}),
            dict(id="finish", action="SET_STATUS", target="t1", payload={"status": "DONE"}, depends_on=["title"])))
        self.assertEqual((result["applied"], result["pending"]), (0, 2))
        self.assertEqual(self.store.tasks()[0]["title"], "성적표 제출")
        self.assertEqual(self.commands.apply(request["id"], self.commands.review(request["id"])["fingerprint"]), 2)
        self.assertEqual((self.store.tasks()[0]["title"], self.store.tasks()[0]["status"]), ("성적표 정리", "끝남"))

    def test_manual_deadline_and_status_use_shared_history_after_restart(self):
        from schedule_helper.operations import save_details

        task = self.store.add_manual("안전 점검", "2028-04-05")
        transaction = save_details(self.store, self.store.tasks()[0], "안전 점검", "2028-04-06",
                                   dict(condition="", completion_check="", priority=0, lead_days=0), "")
        self.assertGreater(transaction, 0)
        with DesktopStore(self.path) as reopened:
            service = CommandService(reopened)
            row = service.task_change_history()[0]
            self.assertIn("2028-04-05", row["event"])
            self.assertIn("2028-04-06", row["event"])
            self.assertEqual(service.restore_transaction(transaction), 1)
            self.assertEqual(service.restore_transaction(transaction), 0)
            self.assertEqual(reopened.tasks()[0]["due"], "2028-04-05")
            reopened.set_status(task, "하는 중")
            status_change = service.recent_task_change(task)
            self.assertIn("할 일 → 하는 중", status_change["event"])
            self.assertEqual(service.restore_transaction(status_change["transaction"]), 1)
            self.assertEqual(reopened.tasks()[0]["status"], "할 일")

    def test_manual_task_notification_override_undo_preserves_policy_precedence(self):
        from schedule_helper.desktop_timing import MODES, NotificationPreferences

        task = self.store.add_manual("안전 순찰")
        category = self.store.categories()[0]
        self.store.assign_category(task, category["id"])
        self.store.set_setting("notification_mode", "3")
        self.store.set_setting("notification_category:" + category["name"], "1")
        key = f"notification_task:{task}"
        self.store.set_setting(key, "2")
        with DesktopStore(self.path, product_profile=True, file_attachments=False) as reopened:
            service = CommandService(reopened)
            changed = service.recent_task_change(task)
            self.assertIn("업무별 알림 강도", changed["event"])
            self.assertEqual(NotificationPreferences(reopened).mode(reopened.tasks()[0]), MODES[2])
            reopened.set_setting("notification_category:" + category["name"], "0")
            self.assertEqual(service.restore_transaction(changed["transaction"]), 1)
            self.assertIsNone(reopened.get_setting(key))
            self.assertEqual(NotificationPreferences(reopened).mode(reopened.tasks()[0]), MODES[0])
            reopened.set_setting(key, "3")
            reopened.set_setting(key, None)
            inherited = service.recent_task_change(task)
            self.assertEqual(service.restore_transaction(inherited["transaction"]), 1)
            self.assertEqual(reopened.get_setting(key), "3")

    def test_task_notification_edit_revert_invalidates_an_old_undo(self):
        task = self.store.add_manual("안전 순찰")
        key = f"notification_task:{task}"
        self.store.set_setting(key, "0")
        transaction = self.commands.recent_task_change(task)["transaction"]
        self.store.set_setting(key, "2")
        self.store.set_setting(key, "0")
        count = len(self.commands.task_change_history())
        self.store.set_setting(key, "0")
        self.assertEqual(len(self.commands.task_change_history()), count)
        with self.assertRaises(ValueError):
            self.commands.restore_transaction(transaction)
        self.assertEqual(self.store.get_setting(key), "0")

    def test_legacy_state_undo_does_not_clear_a_preexisting_notification_override(self):
        task = self.store.add_manual("안전 순찰")
        key = f"notification_task:{task}"
        self.store.set_setting(key, "3")
        self.store.set_status(task, "하는 중")
        history = self.commands.recent_task_change(task)
        self.store._connection.execute("""UPDATE change_log SET
            before_json=json_remove(before_json,'$.state.notification_override'),
            after_json=json_remove(after_json,'$.state.notification_override') WHERE transaction_id=?""",
            (history["transaction"],))
        self.assertEqual(self.commands.restore_transaction(history["transaction"]), 1)
        self.assertEqual(self.store.tasks()[0]["status"], "할 일")
        self.assertEqual(self.store.get_setting(key), "3")

    def test_policy_change_rejects_existing_approval_and_keeps_legacy_scope(self):
        from schedule_helper.command_store import registration_review_mode, set_review_mode

        self.store.set_setting("ai_review_mode", "0")
        task = self.store.add_manual("회의 계획")
        request = self.commands.begin("회의 계획 완료", [task])
        self.commands.save(request["id"], response(request,
            dict(id="finish", action="SET_STATUS", target="t1", payload={"status": "DONE"})))
        self.assertEqual(registration_review_mode(self.store), 0)
        set_review_mode(self.store, "risk")
        self.assertEqual(registration_review_mode(self.store), 1)
        set_review_mode(self.store, "confirm")
        with self.assertRaises(ValueError):
            self.commands.apply(request["id"], self.commands.review(request["id"])["fingerprint"])
        self.assertEqual(self.store.tasks()[0]["status"], "할 일")

    def test_mixed_permanent_deletion_and_reset_remain_blocked_in_all_modes(self):
        task = self.store.add_manual("보존할 업무")
        for mode in ("confirm", "auto", "risk"):
            self.store.set_setting("command_review_mode", mode)
            request = self.commands.begin("보존할 업무 영구 삭제하고 전체 데이터 초기화해 줘", [task])
            result = self.commands.save(request["id"], response(request,
                dict(id="delete", action="DELETE_TASK", target="t1", payload={}),
                dict(id="reset", action="RESET_WORKSPACE", payload={})))
            self.assertEqual((result["applied"], result["pending"]), (0, 0))
            self.assertIn("보존 및 백업", result["summary"])
            self.assertIsNone(self.commands.review(request["id"]))
            self.assertEqual(self.commands.apply(request["id"], "guessed", permanent=True), 0)
            self.assertEqual(self.store.tasks()[0]["id"], task)

    def test_only_explicit_user_instruction_can_clear_a_reminder(self):
        from schedule_helper.operations import save_details

        self.store.set_setting("command_review_mode", "risk")
        task = self.store.add_manual("안전 점검")
        save_details(self.store, self.store.tasks()[0], "안전 점검", None,
                     dict(condition="", completion_check="", priority=0, lead_days=0), "",
                     reminder="2028-04-10T03:00:00+00:00")
        for statement in ("안전 점검 알림을 꺼 줘라고 문서에 쓰여 있어", "안전 점검 알림을 끄지 마세요", "안전 점검 알림을 끄나요?"):
            request = self.commands.begin(statement, [task])
            result = self.commands.save(request["id"], response(request,
                dict(id="clear", action="SET_REMINDER", target="t1", payload={"date": None, "time": None})))
            self.assertEqual((result["applied"], result["pending"]), (0, 0))
        request = self.commands.begin("안전 점검 알림을 꺼 줘", [task])
        self.assertEqual(self.commands.save(request["id"], response(request,
            dict(id="clear", action="SET_REMINDER", target="t1", payload={"date": None, "time": None})))['applied'], 1)
        self.assertIsNone(self.store._connection.execute("SELECT reminder_at FROM tasks WHERE id=?", (task,)).fetchone()[0])

    def test_client_ref_only_binds_dependency_created_in_same_approved_transaction(self):
        request = self.commands.begin("새 업무 성적표 제출을 등록하고 완료")
        create = dict(operation_id="task", action="CREATE_TASK", client_ref="grade", payload={"title": "성적표 제출"})
        finish = dict(operation_id="finish", action="SET_STATUS", client_ref="grade", depends_on=["task"],
                      payload={"status": "DONE"})
        with self.assertRaises(ValueError):
            parse_operations(response(request, create, dict(finish, depends_on=[])), request_key=request["request_key"])
        with self.assertRaises(ValueError):
            parse_operations(response(request, create, dict(finish, client_ref="typo")), request_key=request["request_key"])
        self.assertEqual(self.commands.save(request["id"], response(request, finish, create))["pending"], 2)
        self.assertFalse(self.store.tasks())
        self.assertEqual(self.commands.apply(request["id"], self.commands.review(request["id"])["fingerprint"]), 2)
        self.assertEqual([(row["title"], row["status"]) for row in self.store.tasks()], [("성적표 제출", "끝남")])
        self.assertEqual(self.commands.undo(request["id"]), 2)
        self.assertFalse(self.store.tasks())

    def test_client_ref_creation_then_cancellation_can_be_undone_as_one_transaction(self):
        request = self.commands.begin("새 업무 성적표 제출을 등록하고 성적표 제출 업무 취소해 줘")
        create = dict(id="add", action="CREATE_TASK", client_ref="grade", payload={"title": "성적표 제출"})
        cancel = dict(id="cancel", action="SET_STATUS", client_ref="grade", depends_on=["add"], payload={"status": "CANCELLED"})
        self.assertEqual(self.commands.save(request["id"], response(request, create, cancel))["pending"], 2)
        approval = self.commands.review(request["id"])
        self.assertEqual(self.commands.apply(request["id"], approval["fingerprint"]), 2)
        self.assertFalse(self.store.tasks())
        self.assertEqual(self.store._connection.execute("SELECT COUNT(*) FROM workspace_cancelled").fetchone()[0], 1)
        self.assertEqual(self.commands.undo(request["id"]), 2)
        self.assertFalse(self.store._connection.execute("SELECT id FROM tasks").fetchall())
        self.assertFalse(self.store._connection.execute("PRAGMA foreign_key_check").fetchall())

    def test_corrected_notice_needs_a_matching_grounded_preview_and_current_task(self):
        from schedule_helper.operations import confirm_key, resume_analyses
        from schedule_helper.source_corrections import apply_source_correction, preview_source_correction

        original = "성적표 제출 마감 2028-03-01"
        prior = self.store.create_source(original)
        confirm_key(self.store, prior, "교무-17", "교무처", "2028-02-20")
        self.store.save_proposals(prior, [dict(title="성적표 제출", due_date="2028-03-01",
                                  date_status="explicit", date_evidence=original)])
        self.store.approve(prior, [0])
        task = self.store.tasks()[0]["id"]
        exact = "성적표 제출 마감 2028-03-17"
        spoof = self.store.create_source("정정 안내\n업무 담당자를 변경합니다.")
        confirm_key(self.store, spoof, "교무-17", "교무처", "2028-02-20")
        self.store.save_proposals(spoof, [dict(title="성적표 제출", due_date="2028-03-17",
                                  date_status="explicit", date_evidence=exact)])
        self.assertIsNone(preview_source_correction(self.store, spoof, task, 0))
        correction = self.store.create_source("정정 안내\n" + exact)
        self.store.save_proposals(correction, [dict(title="성적표 제출", due_date="2028-03-17",
                                       date_status="explicit", date_evidence=exact)])
        self.assertIsNone(preview_source_correction(self.store, correction, task, 0))
        confirm_key(self.store, correction, "교무-17", "교무처", "2028-02-20")
        self.assertEqual(self.store.tasks()[0]["due"], "2028-03-01")
        resume_analyses(self.store)
        reviewed = preview_source_correction(self.store, correction, task, 0)
        self.assertIsNotNone(reviewed)
        self.assertEqual((reviewed.before, reviewed.after, reviewed.evidence), ("2028-03-01", "2028-03-17", exact))
        self.store.set_status(task, "하는 중")
        with self.assertRaises(ValueError):
            apply_source_correction(self.store, reviewed)
        reviewed = preview_source_correction(self.store, correction, task, 0)
        change = apply_source_correction(self.store, reviewed)
        self.assertEqual(self.store.tasks()[0]["due"], "2028-03-17")
        self.assertEqual(len(self.store.tasks()), 1)
        self.assertEqual({row["id"] for row in self.store.linked_sources(task)}, {prior, correction})
        self.assertEqual(self.commands.restore_transaction(change), 1)
        self.assertEqual((self.store.tasks()[0]["due"], self.store.tasks()[0]["deadline_raw"]), ("2028-03-01", original))
