from datetime import date, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, _signals, decorate_tasks, read_workday_calendar
from schedule_helper.operations import apply_auto, calendar_entries
from schedule_helper.planning import PlanningStore


class TaskRecommendationTests(unittest.TestCase):
    def test_replayed_period_and_recommended_finish_keep_actual_due_empty(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'schedule.sqlite'
            with DesktopStore(path) as store:
                source = store.create_source('상담 자료 정리 · 금주 중')
                store._connection.execute('UPDATE ai_registration_requests SET created_utc=? WHERE id=?',
                                          ('2030-03-04T01:00:00Z', source))
                proposal = dict(title='상담 자료 정리', due_date='2030-03-08', date_status='inferred',
                                date_evidence='금주 중', schedule=dict(period_start='2030-03-04',
                                period_end='2030-03-08', period_evidence='금주 중',
                                recommended_start='2030-03-06', recommended_finish='2030-03-07'))
                self.assertTrue(store.save_receipt(source, json.dumps({'tasks': [proposal]}), review_mode=1))
            with DesktopStore(path) as store:
                self.assertEqual(store.replay_receipt(source), 'applied')
                saved = store.source(source)['proposals'][0]
                self.assertEqual(saved['schedule']['period_evidence'], '금주 중')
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
