from datetime import date, datetime
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import sqlite3

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, _signals, decorate_tasks, read_workday_calendar
from schedule_helper.operations import apply_auto, calendar_entries, resume_analyses, undo_auto
from schedule_helper.planning import PlanningStore
from schedule_helper.working_database import validate_workspace_snapshot


class TaskRecommendationTests(unittest.TestCase):
    _title = '1학기 예비수강신청'
    _quote = '2027년 1월 28일부터 1월 29일까지'

    def _period_receipt(self, store, *, original=None, quote=None, mode=1, extra=(), memo='', **fields):
        source = store.create_source(original or f'{self._title} 안내 {self._quote}임 등록해줘', memo=memo)
        proposal = dict(title=self._title, due_date=None, date_evidence=None, date_status='none',
                        schedule=dict(period_start='2027-01-28', period_end='2027-01-29',
                                      period_evidence=quote or self._quote))
        proposal.update(fields)
        self.assertTrue(store.save_receipt(source, json.dumps({'tasks': [proposal, *extra]}), review_mode=mode))
        return source

    def test_explicit_period_automatically_registers_after_receipt_reopen_and_can_be_undone(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'automatic.sqlite3'
            with DesktopStore(path) as store:
                source = self._period_receipt(store)
                self.assertTrue(store.source(source)['has_receipt'])
                self.assertEqual(store.tasks(), [])
            with DesktopStore(path) as store:
                self.assertEqual(resume_analyses(store), {source: 'applied'})
                self.assertEqual(apply_auto(store, source), 0)
            with DesktopStore(path) as store:
                task, = store.tasks()
                self.assertEqual((task['due'], task['period_start'], task['period_end'], task['period_evidence'],
                                  task['deadline_precision'], task['estimated_due']),
                                 (None, '2027-01-28', '2027-01-29', self._quote, 'period', None))
                self.assertEqual(store.linked_sources(task['id'])[0]['id'], source)
                events = calendar_entries(store, PlanningStore(store), 2027, [task], date(2027, 1, 1))
                self.assertIn(('기간 시작', self._title, task['id']), events['2027-01-28'])
                self.assertIn(('기간 끝', self._title, task['id']), events['2027-01-29'])
                self.assertFalse(any(kind == '마감' for rows in events.values() for kind, _, _ in rows))
                self.assertEqual(undo_auto(store, source), 1)
                self.assertEqual(undo_auto(store, source), 0)
                self.assertEqual(resume_analyses(store), {})
                self.assertEqual(store.tasks(), [])
                self.assertEqual(store.source(source)['proposals'][0]['schedule']['period_evidence'], self._quote)
                self.assertEqual(store.approve(source, [0], {0: None}), 1)

    def test_competing_periods_cancellation_additional_proposals_and_duplicates_stay_in_review(self):
        cases = {
            'alternatives': (f'{self._title} {self._quote} 또는 1월 30일까지', (), False),
            'separate alternatives': (f'{self._title} {self._quote}\n대체 일정 2027년 2월 1일부터 2월 2일까지', (), False),
            'revoked elsewhere': (f'{self._title} {self._quote}\n위 일정은 취소됐습니다.', (), False),
            'separate deadline': (f'{self._title} {self._quote}\n신청 마감 2027년 1월 29일', (), False),
            'separate time': (f'{self._title} {self._quote} 오후 5시까지', (), False),
            'ambiguous batch': (None, (dict(title='별도 업무', due_date=None, date_status='none', date_evidence=None),), False),
            'existing task': (None, (), True),
        }
        for label, (original, extra, existing) in cases.items():
            with self.subTest(label=label), TemporaryDirectory() as tmp, DesktopStore(Path(tmp) / 'ambiguity.db') as store:
                if existing:
                    store.add_manual('1학기 예비 수강 신청', '2027-01-29')
                source = self._period_receipt(store, original=original, extra=extra)
                resume_analyses(store)
                self.assertEqual(store.source(source)['state'], 'ready')
                self.assertEqual(len(store.tasks()), int(existing))

    def test_more_conservative_review_mode_wins_across_receipt_replay(self):
        for captured, current in ((0, 'auto'), (1, 'confirm'), (2, 'confirm')):
            with self.subTest(captured=captured, current=current), TemporaryDirectory() as tmp, DesktopStore(Path(tmp) / 'mode.db') as store:
                source = self._period_receipt(store, mode=captured)
                store.set_setting('command_review_mode', current)
                resume_analyses(store)
                self.assertEqual(store.source(source)['state'], 'ready')
                self.assertEqual(store.tasks(), [])

    def test_conflicting_or_review_first_memo_never_auto_applies_unchanged_original(self):
        for memo in ('기한 미정', '날짜 확인 후 등록', '1월 30일로 변경', '1월 30일 또는 2월 1일'):
            with self.subTest(memo=memo), TemporaryDirectory() as tmp, DesktopStore(Path(tmp) / 'memo.db') as store:
                source = self._period_receipt(store, memo=memo)
                self.assertEqual(resume_analyses(store), {source: 'applied'})
                self.assertEqual(store.source(source)['state'], 'ready')
                self.assertEqual(store.tasks(), [])

    def test_memo_alone_does_not_ground_a_new_automatic_period(self):
        with TemporaryDirectory() as tmp, DesktopStore(Path(tmp) / 'memo-only.db') as store:
            source = self._period_receipt(store, original='예비수강신청 안내',
                                          memo=f'{self._title} {self._quote}')
            resume_analyses(store)
            self.assertEqual(store.source(source)['state'], 'ready')
            self.assertEqual(store.tasks(), [])

    def test_explicit_negation_or_review_only_stops_single_day_and_deadline_autoregistration(self):
        for instruction in ('등록하지 마세요', '가 아닙니다', '등록 금지', '검토만 해주세요',
                            '위 일정은 취소됐습니다', '날짜 확인 후 등록'):
            for form in ('single-day', 'deadline', 'memo'):
                with (self.subTest(instruction=instruction, form=form), TemporaryDirectory() as tmp,
                      DesktopStore(Path(tmp) / 'negated.db') as store):
                    title = '학과 회의'
                    if form == 'single-day':
                        source = store.create_source(f'2027년 1월 29일 {title} {instruction}')
                        task = dict(title=title, due_date=None, date_status='none', date_evidence=None,
                                    schedule=dict(period_start='2027-01-29', period_end='2027-01-29',
                                                  period_evidence='2027년 1월 29일'))
                    else:
                        proposal_line = f'{title} 자료 제출 마감 2027-01-29'
                        original, memo = (proposal_line, instruction) if form == 'memo' else (
                            f'{proposal_line}\n{instruction}', '')
                        source = store.create_source(original, memo=memo)
                        task = dict(title=title + ' 자료 제출', due_date='2027-01-29', date_status='explicit',
                                    date_evidence='마감 2027-01-29')
                    self.assertTrue(store.save_receipt(source, json.dumps({'tasks': [task]}), review_mode=1))
                    resume_analyses(store)
                    self.assertEqual(store.source(source)['state'], 'ready')
                    self.assertEqual(store.tasks(), [])

    def test_risk_mode_at_replay_does_not_apply_saved_auto_only_no_date_proposal(self):
        with TemporaryDirectory() as tmp, DesktopStore(Path(tmp) / 'mode.db') as store:
            store.set_setting('command_review_mode', 'auto')
            source = store.create_source('자료 분류 · 기한 없음')
            task = dict(title='자료 분류', due_date=None, date_evidence=None, date_status='none')
            self.assertTrue(store.save_receipt(source, json.dumps({'tasks': [task]}), review_mode=2))
            store.set_setting('command_review_mode', 'risk')
            resume_analyses(store)
            self.assertEqual(store.source(source)['state'], 'ready')
            self.assertEqual(store.tasks(), [])

    def test_undo_does_not_delete_auto_period_after_schedule_changed(self):
        with TemporaryDirectory() as tmp, DesktopStore(Path(tmp) / 'updated.db') as store:
            source = self._period_receipt(store)
            resume_analyses(store)
            task, = store.tasks()
            store._connection.execute("UPDATE task_recommendations SET period_end='2027-01-30' WHERE task_id=?",
                                      (task['id'],))
            with self.assertRaises(ValueError):
                undo_auto(store, source)
            self.assertEqual(store.tasks()[0]['period_end'], '2027-01-30')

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
                             ['권장 착수일 도래', '2030/3/10(일) 마감 · 시각 미명시'])  # AL-12: Sunday deadline, announced on the Friday before
