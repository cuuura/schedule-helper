from datetime import date, datetime
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import sqlite3

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, _signals, decorate_tasks, read_workday_calendar
from schedule_helper.operations import apply_auto, calendar_entries
from schedule_helper.planning import PlanningStore
from schedule_helper.working_database import validate_workspace_snapshot


class TaskRecommendationTests(unittest.TestCase):
    def test_replayed_period_and_recommended_finish_keep_actual_due_empty(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'schedule.sqlite'
            with DesktopStore(path) as store:
                source = store.create_source('상담 자료 정리 · 금주 중')
                store._connection.execute('UPDATE ai_registration_requests SET created_utc=? WHERE id=?',
                                          ('2030-03-04T01:00:00Z', source))
                proposal = dict(title='상담 자료 정리', due_date=None, date_status='none',
                                date_evidence=None, schedule=dict(period_evidence='금주 중',
                                recommended_start='2030-03-06', recommended_finish='2030-03-07'))
                self.assertTrue(store.save_receipt(source, json.dumps({'tasks': [proposal]}), review_mode=1))
            with DesktopStore(path) as store:
                self.assertEqual(store.replay_receipt(source), 'applied')
                saved = store.source(source)['proposals'][0]
                self.assertEqual(saved['schedule']['period_evidence'], '금주 중')
                self.assertEqual((saved['date_status'], saved['due_date']), ('inferred', '2030-03-08'))
                self.assertEqual(apply_auto(store, source), 0)
                self.assertEqual(store.approve(source, [0], {0: None}), 1)
                task, = store.tasks()
                self.assertEqual((task['due'], task['deadline_precision'], task['estimated_due']),
                                 (None, 'period', '2030-03-08'))
                cal = read_workday_calendar(store)
                signals = list(_signals(task, 'normal', cal))
                self.assertEqual([s.detail for s in signals],
                                 ['추정 기한 확인', '권장 착수일 도래', '권장 완료일 도래'])
                displayed, = decorate_tasks([task], cal, datetime(2030, 3, 9, 12, tzinfo=KST))
                self.assertFalse(displayed['deadline_overdue'])
                events = calendar_entries(store, PlanningStore(store), 2030, [task], date(2030, 3, 4))
                self.assertIn(('권장 완료', task['title'], task['id']), events['2030-03-07'])
                self.assertFalse(any(kind == '마감' for entries in events.values() for kind, _, _ in entries))

    def test_korean_range_with_shared_year_survives_registration_and_restart(self):
        title = '1학기 예비수강신청'
        quote = '2027년 1월 28일부터 1월 29일까지'
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'period.sqlite'
            with DesktopStore(path) as store:
                source = store.create_source(f'{title} 안내 {quote}임 등록해줘')
                proposal = dict(title=title, due_date=None, date_evidence=None, date_status='none',
                                schedule=dict(period_start='2027-01-28', period_end='2027-01-29',
                                              period_evidence=quote))
                self.assertTrue(store.save_receipt(source, json.dumps({'tasks': [proposal]}), review_mode=1))
                self.assertEqual(store.replay_receipt(source), 'applied')
                self.assertEqual(store.approve(source, [0], {0: None}), 1)
            with DesktopStore(path) as store:
                task, = store.tasks()
                events = calendar_entries(store, PlanningStore(store), 2027, [task], date(2027, 1, 1))
                self.assertIn(('기간 시작', title, task['id']), events.get('2027-01-28', []))
                self.assertIn(('기간 끝', title, task['id']), events.get('2027-01-29', []))
                self.assertIsNone(task['due'])

    def test_shared_year_does_not_verify_unrelated_or_invented_end_date(self):
        from schedule_helper.task_recommendations import _verified_period

        for quote, start, end in [
                ('2027년 12월 31일부터 1월 1일까지', '2027-12-31', '2028-01-01'),
                ('2027년 1월 28일부터 1월 29일까지', '2027-01-28', '2027-01-30'),
                ('2027년 1월 28일부터 미정. 다른 행사 1월 29일까지', '2027-01-28', '2027-01-29'),
                ('2027년 1월 28일부터 1월 29일 또는 1월 30일까지', '2027-01-28', '2027-01-29')]:
            schedule = dict(period_start=start, period_end=end, period_evidence=quote)
            self.assertIsNone(_verified_period(schedule, '예비수강', ['예비수강 ' + quote], None, None))

    def test_unrelated_range_is_dropped_and_no_date_work_can_have_a_recommendation(self):
        with TemporaryDirectory() as tmp, DesktopStore(Path(tmp) / 'schedule.sqlite') as store:
            source = store.create_source('회의실 이용 기간 2030-03-01~2030-03-02\n직원 연락처 정리 조속히')
            proposal = dict(title='직원 연락처 정리', due_date=None, date_status='none', date_evidence=None,
                            schedule=dict(period_start='2030-03-01', period_end='2030-03-02',
                            period_evidence='회의실 이용 기간 2030-03-01~2030-03-02', recommended_finish='2030-03-06'))
            store.save_proposals(source, [proposal])
            saved = store.source(source)['proposals'][0]
            self.assertEqual(saved['schedule'], {'recommended_finish': '2030-03-06'})
            store.approve(source, [0], {0: None})
            task, = store.tasks()
            self.assertEqual((task['due'], task['recommended_finish']), (None, '2030-03-06'))
            displayed, = decorate_tasks([task], read_workday_calendar(store), datetime(2030, 3, 7, 12, tzinfo=KST))
            self.assertEqual(displayed['status'], '처리 지연')

    def test_extraction_retention_and_workday_adjustment_preserve_dates_without_quotes(self):
        with TemporaryDirectory() as tmp, DesktopStore(Path(tmp) / 'retention.sqlite', product_profile=True) as store:
            store.set_setting('source_retention', 'extracted')
            store.set_setting('workday_override:2030-03-08', 'holiday')
            source = store.create_source('교재 목록 검토 금주 중')
            store._connection.execute('UPDATE ai_registration_requests SET created_utc=? WHERE id=?',
                                      ('2030-03-03T15:05:00Z', source))
            proposal = dict(title='교재 목록 검토', due_date=None, date_status='none', date_evidence=None,
                            schedule=dict(period_evidence='금주 중', recommended_start='2030-03-10'))
            self.assertTrue(store.save_proposals(source, [proposal]))
            store.approve(source, [0], {0: None})
            task, = store.tasks()
            self.assertEqual((task['period_start'], task['period_end'], task['period_evidence']),
                             ('2030-03-04', '2030-03-07', None))
            self.assertIsNone(store._connection.execute('SELECT period_evidence FROM ai_registration_schedules').fetchone()[0])
            calendar = read_workday_calendar(store)
            cue, = [signal for signal in _signals(task, 'normal', calendar) if signal.detail == '권장 착수일 도래']
            self.assertEqual(cue.at.astimezone(KST).date(), date(2030, 3, 7))
            self.assertEqual(list(_signals(task, 'quiet', calendar)), [])
            with closing(sqlite3.connect(store.path)) as database:
                validate_workspace_snapshot(database, full=True)
                database.execute("UPDATE task_recommendations SET period_end='2030-02-30'")
                with self.assertRaises(ValueError):
                    validate_workspace_snapshot(database, full=True)

    def test_approved_preparation_does_not_shift_an_external_weekend_deadline(self):
        with TemporaryDirectory() as tmp, DesktopStore(Path(tmp) / 'actual.sqlite') as store:
            source = store.create_source('행사 예산 제출 마감 2030-03-10')
            proposal = dict(title='행사 예산 제출', due_date='2030-03-10', date_status='explicit',
                            date_evidence='마감 2030-03-10',
                            schedule=dict(recommended_start='2030-03-09', recommended_finish='2030-03-10'))
            store.save_proposals(source, [proposal])
            self.assertTrue(store.source(source)['proposals'][0]['date_grounded'])
            self.assertEqual(store.approve(source, [0]), 1)
            task, = store.tasks()
            self.assertEqual((task['due'], task['deadline_precision'], task['recommended_finish']),
                             ('2030-03-10', 'date', None))
            calendar = read_workday_calendar(store)
            events = calendar_entries(store, PlanningStore(store), 2030, [task], date(2030, 3, 4))
            self.assertIn(('권장 착수', task['title'], task['id']), events['2030-03-08'])
            self.assertIn(('마감', task['title'], task['id']), events['2030-03-10'])
            self.assertEqual([signal.detail for signal in _signals(task, 'normal', calendar)],
                             ['권장 착수일 도래', '내일 마감 · 내부 알림 기준', '오늘 마감 · 내부 알림 기준'])
