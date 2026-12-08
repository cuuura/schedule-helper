from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import calendar_entries, confirm_key, link_source, matches, save_details, task_plan
from schedule_helper.planning import PlanningStore


class WorkspaceActions(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DesktopStore(Path(temp.name) / "test.db")
        self.addCleanup(self.store.close)

    def registered(self, number="교육-123", sender="교무처"):
        source = self.store.create_source("확인서 취합 마감 2027-04-14")
        confirm_key(self.store, source, number, sender, "2027-04-01")
        self.assertTrue(self.store.register_source_manually(source, "확인서 취합", "2027-04-14"))
        return source

    def test_a_confirmed_document_key_finds_the_task_and_a_second_source_links_to_it(self):
        first = self.registered()
        second = self.store.create_source("확인서 취합 마감 2027-04-14")
        confirm_key(self.store, second, "교육-123", "교무처", "2027-04-01")
        found = matches(self.store, second)
        self.assertEqual([(row["source_id"], row["confirmed"]) for row in found], [(first, True)])
        link_source(self.store, second, found[0]["id"], None)
        self.assertEqual(len(self.store.tasks()), 1)
        self.assertEqual(len(self.store.linked_sources(found[0]["id"])), 2)
        self.assertEqual(self.store.source(second)["state"], "approved")

    def test_a_different_sender_or_number_is_not_a_match_and_an_archived_task_stops_matching(self):
        self.registered()
        other_sender = self.store.create_source("확인서 취합 마감 2027-04-14")
        confirm_key(self.store, other_sender, "교육-123", "학생처", "2027-04-01")
        self.assertEqual(matches(self.store, other_sender), [])
        again = self.store.create_source("확인서 취합 마감 2027-04-14")
        confirm_key(self.store, again, "교육-123", "교무처", "2027-04-01")
        task = matches(self.store, again)[0]["id"]
        self.assertTrue(PlanningStore(self.store).archive_task(task))
        self.assertEqual(matches(self.store, again), [])

    def test_an_old_ai_proposal_waits_in_the_inbox_instead_of_the_confirmation_queue(self):
        from schedule_helper.confirmations import entries, install

        install(self.store)
        source = self.store.create_source("확인서 취합 마감 2027-04-14")
        self.store.save_proposals(source, [dict(title="확인서 취합", due_date="2027-04-14", date_status="explicit",
                                                date_evidence="확인서 취합 마감 2027-04-14")])
        self.assertFalse(entries(self.store))
        self.assertEqual(self.store.approve(source, [0]), 1)
        self.assertFalse(entries(self.store))

    def test_direct_registration_uses_the_final_task_title_with_or_without_a_source(self):
        first = self.store.add_manual("결재 올림")
        source = self.store.create_source("공문 원문")
        self.assertTrue(self.store.register_source_manually(source, "발송 완료"))
        self.assertEqual(task_plan(self.store, first)["completion_check"], "‘결재 올림’ 업무를 완료하셨나요?")
        last = self.store.tasks()[-1]
        self.assertEqual(last["completion_check"], "‘발송 완료’ 업무를 완료하셨나요?")
        self.assertEqual(self.store.linked_sources(last["id"])[0]["id"], source)

    def test_calendar_planning_does_not_move_deadline(self):
        self.store.add_manual("성적 입력", "2027-04-14")
        task = self.store.tasks()[0]
        self.store.set_setting("workday_override:2027-04-13", "holiday")
        save_details(self.store, task, task["title"], task["due"],
            dict(condition="", completion_check="", priority=0, lead_days=1), "학사")
        events = calendar_entries(self.store, PlanningStore(self.store), 2027, self.store.tasks(), date(2027,4,1))
        self.assertEqual(events["2027-04-12"][0][0], "권장 착수")
        self.assertEqual(events["2027-04-14"][0][0], "마감")

