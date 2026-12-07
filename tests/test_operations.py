from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import (
    apply_auto, calendar_entries, confirm_key, link_source, matches, resume_analyses, save_details, task_plan, undo_auto,
)
from schedule_helper.planning import PlanningStore


class WorkspaceActions(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DesktopStore(Path(temp.name) / "test.db")
        self.addCleanup(self.store.close)

    def candidate(self, *titles):
        titles = titles or ("확인서 취합",)
        lines = [title + " 마감 2027-04-14" for title in titles]
        source = self.store.create_source("\n".join(lines))
        proposals = [dict(title=title, due_date="2027-04-14", date_status="explicit", date_evidence=line)
                     for title, line in zip(titles, lines)]
        self.store.save_receipt(source, json.dumps(dict(tasks=proposals), ensure_ascii=False), review_mode=1)
        self.assertEqual(self.store.replay_receipt(source), "applied")
        return source

    def document(self, original, *, evidence="문서번호: 교육-123", number="교육-123", sender="교무처", memo="",
                 images=(), documents=()):
        source = self.store.create_source(original, images, memo, documents=documents)
        payload = dict(tasks=[dict(title="신청서 확인", due_date=None, date_status="none", date_evidence=None)],
                       document=dict(number=number, sender=sender, issued="2027-04-01", evidence=evidence))
        self.assertTrue(self.store.save_receipt(source, json.dumps(payload, ensure_ascii=False), review_mode=2))
        self.assertEqual(self.store.replay_receipt(source), "applied")
        return source

    def test_auto_undo_and_invalidation(self):
        source = self.candidate()
        self.assertEqual(apply_auto(self.store, source), 1)
        ident = self.store.tasks()[0]["id"]
        self.assertEqual(task_plan(self.store, ident)["completion_check"], "‘확인서 취합’ 업무를 완료하셨나요?")
        self.assertEqual(apply_auto(self.store, source), 0)
        self.assertEqual(undo_auto(self.store, source), 1)
        self.assertEqual(self.store.source(source)["state"], "ready")
        self.assertFalse(self.store.tasks())
        self.assertEqual(task_plan(self.store, ident), {})
        source = self.candidate()
        self.assertEqual(apply_auto(self.store, source), 1)
        self.store.set_status(self.store.tasks()[0]["id"], "하는 중")
        with self.assertRaises(ValueError):
            undo_auto(self.store, source)

    def test_completion_question_is_editable_and_auto_undo_checks_the_saved_plan(self):
        source = self.candidate("발송 완료")
        self.assertEqual(apply_auto(self.store, source), 1)
        task = self.store.tasks()[0]
        self.assertEqual(task["completion_check"], "‘발송 완료’ 업무를 완료하셨나요?")
        custom = "공문 발송 기록을 확인하셨나요?"
        self.store._connection.execute("UPDATE task_plan SET completion_check=? WHERE task_id=?", (custom, task["id"]))
        with self.assertRaises(ValueError):
            undo_auto(self.store, source)
        saved = task_plan(self.store, task["id"])
        saved["completion_check"] = "발송 결과를 기록하셨나요?"
        save_details(self.store, self.store.tasks()[0], task["title"], task["due"], saved, "")
        with DesktopStore(self.store.path) as reopened:
            self.assertEqual(reopened.tasks()[0]["completion_check"], saved["completion_check"])

    def test_direct_registration_uses_the_final_task_title_with_or_without_a_source(self):
        first = self.store.add_manual("결재 올림")
        source = self.store.create_source("공문 원문")
        self.assertTrue(self.store.register_source_manually(source, "발송 완료"))
        self.assertEqual(task_plan(self.store, first)["completion_check"], "‘결재 올림’ 업무를 완료하셨나요?")
        last = self.store.tasks()[-1]
        self.assertEqual(last["completion_check"], "‘발송 완료’ 업무를 완료하셨나요?")
        self.assertEqual(self.store.linked_sources(last["id"])[0]["id"], source)

    def test_match_before_auto_register(self):
        first = self.candidate()
        confirm_key(self.store, first, "교육-123", "교무처", "2027-04-01")
        self.store.approve(first,[0])
        second = self.candidate()
        confirm_key(self.store, second, "교육-123", "교무처", "2027-04-01")
        self.assertEqual(apply_auto(self.store, second), 0)
        task = matches(self.store, second)[0]["id"]
        link_source(self.store, second, task, 0)
        self.assertEqual(len(self.store.tasks()),1)
        self.assertEqual(len(self.store.linked_sources(task)),2)

    def test_grounded_suggestion_matches_an_earlier_unconfirmed_approved_source(self):
        first = self.document("발신: 교무처\n문서번호: 교육-123\n시행일: 2027. 4. 1.\n신청서 확인")
        self.store.approve(first, [0])
        self.assertIsNone(self.store.source(first)["suggested_number"])
        second = self.document("발신처： 교 무 처\n공문번호： 교육－１２３\n시행일자： 2027년 4월 1일\n신청서 확인",
                               evidence="공문번호： 교육－１２３")
        task = self.store.tasks()[0]
        candidates = matches(self.store, second)
        self.assertEqual([(entry["id"], entry["source_id"]) for entry in candidates], [(task["id"], first)])
        self.assertIn("공문번호·발신처·시행일", candidates[0]["reason"])
        self.assertEqual(apply_auto(self.store, second), 0)
        self.assertEqual(self.store.source(second)["state"], "ready")
        self.assertEqual(len(self.store.linked_sources(task["id"])), 1)

    def test_document_grounding_ignores_copied_evidence_in_memo_and_conflicting_headers(self):
        header = "발신: 교무처\n문서번호: 교육-123\n시행일: 2027. 4. 1."
        first = self.document(header)
        confirm_key(self.store, first, "교육-123", "교무처", "2027-04-01")
        self.store.approve(first, [0])
        wrong_role = self.document(header.replace("발신", "수신"), memo=header)
        wrong_quote = self.document(header, evidence="문서번호: 새로 만든 문구 교육-123")
        mixed = self.document(header + "\n\n" + header.replace("교육-123", "교육-124"))
        image = Path(__file__).resolve().parent.parent / "poc2_fixtures" / "cropped.png"
        image_only = self.document("", images=[("image/png", image.read_bytes())])
        for source in (wrong_role, wrong_quote, mixed):
            self.assertEqual(matches(self.store, source), [])
        # AR-09 (docs/qa/AI-AUTO-REGISTRATION.md): a capture has no header text, so the AI-read key alone identifies it.
        self.assertEqual([item["id"] for item in matches(self.store, image_only)], [1])

    def test_manual_key_priority_and_retention_match_rules(self):
        original = "발신: 교무처\n문서번호: 교육-123\n시행일: 2027. 4. 1."
        first = self.document(original)
        confirm_key(self.store, first, "교육-123", "교무처", "2027-04-01")
        self.store.approve(first, [0])
        later = self.document(original)
        confirm_key(self.store, later, "교육-123", "학생처", "2027-04-01")
        self.assertEqual(matches(self.store, later), [])
        self.store.approve(later, [0])
        current = self.document(original)
        self.assertEqual([row["source_id"] for row in matches(self.store, current)], [first])
        self.store.set_setting("source_retention", "extracted")
        self.store.approve(current, [0])
        after_retention = self.document(original)
        self.assertEqual([row["source_id"] for row in matches(self.store, after_retention)], [first])
        task = matches(self.store, after_retention)[0]["id"]
        self.assertTrue(PlanningStore(self.store).archive_task(task))
        self.assertEqual(matches(self.store, after_retention), [])

    def test_undo_rejects_edit_and_revert_after_clock_rollback_without_partial_deletion(self):
        source = self.candidate("확인서 취합", "점검표 제출")
        future = "2099-01-01T00:00:00.000000+00:00"
        with patch("schedule_helper.desktop_store._utc_now", return_value=future):
            self.assertEqual(apply_auto(self.store, source), 2)
        tasks = self.store.tasks()
        last = tasks[-1]
        connection = self.store._connection
        connection.execute("UPDATE tasks SET title='임시 이름' WHERE id=?", (last["id"],))
        connection.execute("UPDATE tasks SET title=? WHERE id=?", (last["title"], last["id"]))
        edit = connection.execute(
            "SELECT at_utc FROM task_history WHERE task_id=? AND event='편집' ORDER BY id DESC",
            (last["id"],),
        ).fetchone()
        self.assertLess(edit["at_utc"], future)
        with self.assertRaises(ValueError):
            undo_auto(self.store, source)
        self.assertEqual(self.store.tasks(), tasks)
        self.assertTrue(all(p["approved"] for p in self.store.source(source)["proposals"]))
        self.assertEqual([self.store.linked_sources(task["id"])[0]["id"] for task in tasks], [source, source])

    def test_undo_unedited_auto_registration_survives_restart_before_manual_approval(self):
        source = self.candidate()
        with patch("schedule_helper.desktop_store._utc_now", return_value="2099-01-01T00:00:00+00:00"):
            self.assertEqual(apply_auto(self.store, source), 1)
        # Automatic registrations from older databases have no task plan row.
        self.store._connection.execute("DELETE FROM task_plan WHERE task_id=?", (self.store.tasks()[0]["id"],))
        with DesktopStore(self.store.path) as reopened:
            self.assertEqual(undo_auto(reopened, source), 1)
            resume_analyses(reopened)
            self.assertFalse(reopened.tasks())
            self.assertEqual(reopened.approve(source, [0]), 1)
            self.assertEqual(reopened.approve(source, [0]), 0)
            self.assertEqual(undo_auto(reopened, source), 0)

    def test_calendar_planning_does_not_move_deadline(self):
        self.store.add_manual("성적 입력", "2027-04-14")
        task = self.store.tasks()[0]
        self.store.set_setting("workday_override:2027-04-13", "holiday")
        save_details(self.store, task, task["title"], task["due"],
            dict(condition="", completion_check="", priority=0, lead_days=1), "학사")
        events = calendar_entries(self.store, PlanningStore(self.store), 2027, self.store.tasks(), date(2027,4,1))
        self.assertEqual(events["2027-04-12"][0][0], "권장 착수")
        self.assertEqual(events["2027-04-14"][0][0], "마감")

    def test_confirmation_queue_items_disappear_when_resolved(self):
        from schedule_helper.confirmations import entries, install
        install(self.store)
        source = self.candidate()
        self.assertEqual([(r["kind"],r["target"],r["title"]) for r in entries(self.store)],
                         [("source",source,"확인서 취합")])
        self.store.approve(source,[0])
        self.assertFalse(entries(self.store))
