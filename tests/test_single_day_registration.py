"""A single dated event must appear on the calendar without inventing a deadline."""
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import calendar_entries, resume_analyses
from schedule_helper.planning import PlanningStore
from schedule_helper.task_recommendations import _verified_period


class SingleDayRegistrationTests(TestCase):
    day = '2027-01-29'
    title = '학과 회의'
    body = '2027년 1월 29일 학과 회의 등록해줘'

    def schedule(self, evidence):
        return dict(period_start=self.day, period_end=self.day, period_evidence=evidence)

    def test_explicit_meeting_can_be_grounded_as_single_day_without_a_deadline(self):
        self.assertEqual(_verified_period(self.schedule('2027년 1월 29일'), self.title,
                                         [self.body], None, None), (self.day, self.day))

    def test_truncated_or_deadline_evidence_cannot_become_a_one_day_event(self):
        for source in ('학과 회의 2027년 1월 29일부터 1월 30일까지',
                       '학과 회의 자료 제출 마감 2027년 1월 29일',
                       '학과 회의 2027년 1월 29일 또는 1월 30일',
                       '학과 회의 날짜 미정\n별개 행사 2027년 1월 29일'):
            with self.subTest(source=source):
                self.assertIsNone(_verified_period(self.schedule('2027년 1월 29일'),
                                                   self.title, [source], None, None))

    def test_reopened_receipt_registers_one_calendar_event(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'schedule.db'
            with DesktopStore(path, product_profile=True) as store:
                source = store.create_source(self.body)
                task = dict(title=self.title, due_date=None, date_status='none', date_evidence=None,
                            schedule=self.schedule('2027년 1월 29일'))
                store.save_receipt(source, json.dumps({'tasks': [task]}), review_mode=1)
            # legacy_migration=False: a normal open moves a stored receipt to the inbox (MCP flow); this tests the old replay path
            with DesktopStore(path, product_profile=True, legacy_migration=False) as store:
                resume_analyses(store)
            with DesktopStore(path, product_profile=True, legacy_migration=False) as store:
                event, = store.tasks()
                self.assertEqual((event['period_start'], event['period_end'], event['due']),
                                 (self.day, self.day, None))
                calendar = calendar_entries(store, PlanningStore(store), 2027, [event], date(2027, 1, 29))
                self.assertEqual(calendar[self.day], [('일정', self.title, event['id'])])
