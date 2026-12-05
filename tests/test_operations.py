from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import apply_auto, calendar_entries, confirm_key, link_source, matches, save_details, undo_auto
from schedule_helper.planning import PlanningStore


class WorkspaceActions(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DesktopStore(Path(temp.name) / "test.db")
        self.addCleanup(self.store.close)

    def candidate(self):
        title = "확인서 취합"
        line = title + " 마감 2027-04-14"
        source = self.store.create_source(line)
        proposal = dict(title=title, due_date="2027-04-14", date_status="explicit", date_evidence=line)
        self.store.save_receipt(source, json.dumps(dict(tasks=[proposal]), ensure_ascii=False), review_mode=1)
        self.assertEqual(self.store.replay_receipt(source), "applied")
        return source

    def test_auto_undo_and_invalidation(self):
        source = self.candidate()
        self.assertEqual(apply_auto(self.store, source), 1)
        self.assertEqual(apply_auto(self.store, source), 0)
        self.assertEqual(undo_auto(self.store, source), 1)
        self.assertEqual(self.store.source(source)["state"], "ready")
        self.assertFalse(self.store.tasks())
        source = self.candidate()
        self.assertEqual(apply_auto(self.store, source), 1)
        self.store.set_status(self.store.tasks()[0]["id"], "하는 중")
        with self.assertRaises(ValueError):
            undo_auto(self.store, source)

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
