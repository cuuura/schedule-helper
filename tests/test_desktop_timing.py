from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, ReminderRuntime, _signals, _stamp, read_workday_calendar
from schedule_helper.planning import PlanningStore


class NotificationPresenter:
    def __init__(self):
        self.cards = []
        self.deliver = True
        self.available = True

    def can_show_reminder(self, mode):
        return self.available

    def show_recovery(self, *counts, acknowledge, inactive_interval, newly_overdue=0):
        self.counts, self.acknowledge = counts, acknowledge
        self.inactive_interval = inactive_interval
        self.newly_overdue = newly_overdue

    def show_reminder(self, title, detail, **actions):
        self.cards.append((title, detail, actions))
        if self.deliver:
            actions["delivered"]()
        return True


class DesktopTimingTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "timing.sqlite3")
        self.addCleanup(self.store.close)
        self.now = datetime(2026, 6, 16, 16, 30, tzinfo=KST)
        clock = mock.patch("schedule_helper.display_text._override", lambda: self.now.date())
        clock.start()
        self.addCleanup(clock.stop)
        self.presenter = NotificationPresenter()
        self.runtime = self.new_runtime()

    def new_runtime(self):
        return ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)

    def add_reminder(self, title, minute):
        identifier = self.store.add_manual(title)
        self.store._connection.execute("UPDATE tasks SET reminder_at=?,created_at=? WHERE id=?", (
            _stamp(self.now + timedelta(minutes=minute)), _stamp(self.now), identifier,
        ))
        return identifier

    def tick(self, minutes=0, **options):
        self.now += timedelta(minutes=minutes)
        return self.runtime.refresh(self.store.tasks(), **options)

    def test_normal_signals_created_in_same_five_minute_window_batch(self):
        # AL-07 (was: the first alert also waited for the window): the first goes out at once, those that follow
        # within its five-minute window are sent together at its end, as names only (AL-08).
        first = self.add_reminder("공문 A", 1)
        self.add_reminder("공문 B", 2)
        self.add_reminder("공문 C", 3)
        self.store._connection.execute(
            "UPDATE task_plan SET completion_check=? WHERE task_id=?", ("결재 완료 확인", first),
        )
        self.tick()
        self.tick(1)
        self.assertEqual([(title, detail) for title, detail, _ in self.presenter.cards],
                         [("공문 A", "알림 시각 도달\n결재 완료 확인")])
        for _ in range(4):
            self.tick(1)
        self.assertEqual(len(self.presenter.cards), 1)
        self.tick(1)
        self.assertEqual([(title, detail) for title, detail, _ in self.presenter.cards[1:]],
                         [("챙길 업무 2건", "공문 B\n공문 C")])
        self.assertEqual([row[0] for row in self.store._connection.execute("SELECT state FROM notification_dispatch")],
                         ["delivered", "delivered", "delivered"])

    def test_reminder_reuses_question_generated_when_a_proposal_was_registered(self):
        title = "결재 올림"
        source = self.store.create_source(title)
        self.store.save_proposals(source, [{"title": title, "due_date": None,
                                           "date_status": "none", "date_evidence": None}])
        self.assertEqual(self.store.approve(source, [0]), 1)
        task = self.store.tasks()[0]
        expected = "‘결재 올림’ 업무를 완료하셨나요?"
        self.assertEqual(task["completion_check"], expected)
        self.store._connection.execute("UPDATE tasks SET reminder_at=?,created_at=? WHERE id=?", (
            _stamp(self.now + timedelta(minutes=1)), _stamp(self.now), task["id"],
        ))
        with DesktopStore(self.store.path) as reopened:
            runtime = ReminderRuntime(reopened, self.presenter, clock=lambda: self.now)
            runtime.refresh(reopened.tasks())
            for _ in range(7):
                self.now += timedelta(minutes=1)
                runtime.refresh(reopened.tasks())
        self.assertEqual([(name, detail) for name, detail, _ in self.presenter.cards],
                         [(title, f"알림 시각 도달\n{expected}")])

    def test_oldest_local_deadline_and_recheck_do_not_block_current_reminders(self):
        earliest = self.store.add_manual("이전 자료의 명시 마감", "0001-01-01")
        self.store._connection.execute("UPDATE task_plan SET due_time='00:00' WHERE task_id=?", (earliest,))
        waiting = self.store.add_manual("이전 자료의 대기 업무")
        self.assertTrue(PlanningStore(self.store).set_waiting(waiting, date.min))
        current = self.add_reminder("현재 업무 알림", 1)
        self.store.set_setting(f"notification_task:{current}", "3")
        self.tick()
        statuses = {task["id"]: task for task in self.tick(1)}
        self.assertEqual(statuses[earliest]["status"], "마감 초과")
        self.assertEqual(statuses[earliest]["due"], "0001-01-01T00:00:00")
        self.assertEqual(statuses[waiting]["status"], "기다리는 중")
        self.assertEqual([title for title, _, _ in self.presenter.cards], ["현재 업무 알림"])

    def test_late_created_date_only_task_uses_end_without_repeating_an_earlier_warning(self):
        self.store.set_setting("work_end", "18:00")
        early = self.store.add_manual("먼저 등록한 업무", self.now.date().isoformat())
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(self.now), early))
        self.now = self.now.replace(hour=16, minute=59)
        self.tick()
        for _ in range(6):
            self.tick(1)
        self.assertEqual([(title, detail.splitlines()[0]) for title, detail, _ in self.presenter.cards],
                         [("먼저 등록한 업무", "오늘 마감 · 사전 경고")])

        self.now = self.now.replace(minute=30)
        self.tick(recovering=True)
        late = self.store.add_manual("경고 이후 등록한 업무", self.now.date().isoformat())
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(self.now), late))
        self.now = self.now.replace(minute=59)
        self.tick(recovering=True)
        self.tick(1)
        self.assertEqual([(title, detail.splitlines()[0]) for title, detail, _ in self.presenter.cards],
                         [("먼저 등록한 업무", "오늘 마감 · 사전 경고"), ("경고 이후 등록한 업무", "마감 시각 도달")])

    def test_fresh_database_reminds_for_a_date_without_inventing_a_cutoff(self):
        self.assertIsNone(self.store.get_setting("work_end"))
        self.now = self.now.replace(hour=16, minute=59)
        task = self.store.add_manual("날짜만 명시된 공문", self.now.date().isoformat())
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(self.now), task))
        self.tick()
        for _ in range(6):
            view = self.tick(1)[0]
        self.assertEqual(view["due"], "2026-06-16")
        self.assertFalse(view["deadline_overdue"])
        self.assertEqual(view["status"], "알림 기준 경과")
        self.assertEqual(len(self.presenter.cards), 1)
        self.assertIn("시각 미명시", self.presenter.cards[0][1])
        self.assertNotIn("마감 시각 도달", self.presenter.cards[0][1])

    def test_fresh_database_delivers_tomorrow_and_today_internal_alerts_once(self):
        # AL-12 (was: Saturday 17:00 "내일 마감" and Sunday 17:00 "오늘 마감"): a Sunday deadline is announced once,
        # on the Friday before, with the real day in the text, and not again at the weekend or after a restart.
        self.now = datetime(2026, 6, 19, 16, 59, tzinfo=KST)
        task = self.store.add_manual("주말 날짜만 마감", "2026-06-21")
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?",
                                       (_stamp(self.now - timedelta(days=2)), task))
        self.tick()
        for _ in range(6):
            self.tick(1)
        self.assertEqual([text.splitlines()[0] for _, text, _ in self.presenter.cards],
                         ["6/21(일) 마감 · 시각 미명시"])
        self.runtime = self.new_runtime()
        self.now += timedelta(days=1, minutes=-6)
        self.assertEqual(self.tick()[0]["status"], "내일 마감")
        for _ in range(6):
            self.tick(1)
        self.now += timedelta(days=1)
        self.tick()
        self.assertEqual([text.splitlines()[0] for _, text, _ in self.presenter.cards], ["6/21(일) 마감 · 시각 미명시"])
        self.assertEqual(self.store._connection.execute(
            "SELECT COUNT(*) FROM notification_dispatch WHERE state='delivered'"
        ).fetchone()[0], 1)

    def test_configured_internal_alert_survives_restart_and_time_change_without_repeating(self):
        self.store.set_setting("work_end", "18:00")
        self.store.set_setting("notification_date_only_time", "16:31")
        identifier = self.store.add_manual("변경한 알림 시각", self.now.date().isoformat())
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(self.now), identifier))
        self.tick()
        for _ in range(6):
            self.tick(1)
        self.assertEqual(len(self.presenter.cards), 1)
        self.assertEqual(self.store.get_setting("work_end"), "18:00")
        self.assertEqual(self.store._connection.execute(
            "SELECT intended_utc FROM notification_dispatch WHERE task_id=?", (identifier,)
        ).fetchone()[0], _stamp(self.now.replace(minute=31)))
        self.store.set_setting("notification_date_only_time", "16:38")
        self.runtime = self.new_runtime()
        self.tick()
        for _ in range(10):
            self.tick(1)
        self.assertEqual(len(self.presenter.cards), 1)
        self.assertEqual(self.presenter.counts[0], 0)

    def test_approved_habit_lead_uses_previous_workday_and_defers_to_personal_reminder(self):
        candidate = {"id": 1, "title": "사업 서류 취합", "due": "2026-06-15", "status": "할 일",
                     "habit_start_days": 2, "habit_clock": "14:30"}
        work = read_workday_calendar(self.store)
        preparation = datetime(2026, 6, 12, 14, 30, tzinfo=KST)
        signals = list(_signals(candidate, "normal", work))
        self.assertEqual([signal.at for signal in signals if signal.detail == "업무 습관 · 권장 착수"], [preparation])
        self.assertEqual(candidate["due"], "2026-06-15")
        self.assertEqual(list(_signals(candidate, "quiet", work)), [])
        candidate["reminder_utc"] = _stamp(preparation + timedelta(hours=1))
        self.assertEqual([signal.detail for signal in _signals(candidate, "normal", work)], ["알림 시각 도달"])

    def test_at21_preparation_cues_the_previous_workday_without_moving_actual_deadline(self):
        self.now = datetime(2027, 4, 2, 8, 59, tzinfo=KST)
        planner = PlanningStore(self.store)
        planner.import_annual("연간 교재 계획\t2025-04-04\t학사\t\n")
        task = planner.decide_annual(planner.annual_candidates(2027)[0], "올해도 진행")
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(self.now - timedelta(days=10)), task))
        self.store.set_setting("workday_override:2027-04-05", "holiday")
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        explicit = self.store.add_manual("휴무일에 제출", "2027-04-05")
        self.store._connection.execute("UPDATE task_plan SET due_time='11:00' WHERE task_id=?", (explicit,))
        initial = self.tick()[0]
        self.assertIsNone(initial["due"])
        self.assertFalse(initial["deadline_overdue"])
        self.assertEqual(read_workday_calendar(self.store).cutoff(date(2027, 4, 5), time(11)),
                         datetime(2027, 4, 5, 11, tzinfo=KST))
        for _ in range(6):
            self.tick(1)
        self.assertEqual([(title, detail.splitlines()[0]) for title, detail, _ in self.presenter.cards],
                         [("연간 교재 계획", "권장 착수일 도래")])
        self.assertNotIn("기한 ", self.presenter.cards[0][1])
        self.tick(1)
        self.assertEqual(len(self.presenter.cards), 1)

    def test_restart_distinguishes_queued_and_attempted_alerts(self):
        # AL-07: an opener goes out at once, so that "아직 발송 대기" still waits for the window that it opened.
        self.add_reminder("먼저 나간 알림", 1)
        first = self.add_reminder("아직 발송 대기", 1)
        second = self.add_reminder("카드 표시 시도", 1)
        self.store.set_setting(f"notification_task:{second}", "3")
        self.presenter.deliver = False
        self.tick()
        self.tick(1)
        self.assertEqual(len(self.presenter.cards), 2)
        self.runtime = self.new_runtime()
        self.tick(1, new_occurrences=2)
        self.assertEqual(self.presenter.counts, (1, 2, 0, 2))
        self.assertEqual(self.presenter.inactive_interval, (self.now - timedelta(minutes=1), self.now))
        self.assertEqual(self.store._connection.execute("SELECT task_id FROM missed_reminders").fetchone()[0], first)
        safe_checkpoint = self.store._connection.execute("SELECT through_utc FROM reminder_checkpoint").fetchone()[0]
        self.tick(-2)
        self.assertEqual(self.store._connection.execute("SELECT through_utc FROM reminder_checkpoint").fetchone()[0],
                         safe_checkpoint)
        prior_summary = self.presenter.acknowledge
        self.runtime = self.new_runtime()
        self.tick(3, new_occurrences=1)
        self.assertEqual(self.presenter.counts, (1, 2, 0, 3))
        prior_summary()
        self.assertEqual(self.presenter.counts, (0, 0, 0, 1))
        self.assertEqual(self.presenter.inactive_interval, (self.now - timedelta(minutes=1), self.now))
        self.presenter.acknowledge()
        self.assertEqual(self.presenter.counts, (0, 0, 0, 0))
        self.assertIsNone(self.presenter.inactive_interval)

    def test_urgent_alert_is_presented_on_its_own_ahead_of_a_released_batch(self):
        self.add_reminder("일반 알림 A", 1)
        self.add_reminder("일반 알림 B", 2)
        urgent = self.store.add_manual("긴급 마감", self.now.date().isoformat())
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(self.now), urgent))
        self.store._connection.execute(
            "UPDATE task_plan SET due_time=?,priority=2 WHERE task_id=?", ("16:36", urgent),
        )
        self.tick()
        for _ in range(6):
            self.tick(1)
        # AL-07: "일반 알림 A" opened the window at once; B (waiting for its end) yields to the urgent deadline.
        self.assertEqual([title for title, _, _ in self.presenter.cards], ["일반 알림 A", "긴급 마감"])
        self.assertEqual(self.presenter.cards[1][2]["task_id"], urgent)
        self.assertIn("기한 6/16(화) 16:36", self.presenter.cards[1][1])
        self.tick(1)
        self.assertEqual([title for title, _, _ in self.presenter.cards], ["일반 알림 A", "긴급 마감", "일반 알림 B"])

    def test_occupied_tray_does_not_merge_distinct_five_minute_windows(self):
        self.add_reminder("먼저 도착한 알림", 1)
        self.add_reminder("나중에 도착한 알림", 8)
        self.presenter.available = False
        self.tick()
        for _ in range(13):
            self.tick(1)
        self.assertFalse(self.presenter.cards)
        self.presenter.available = True
        self.tick(1)
        self.assertEqual([title for title, _, _ in self.presenter.cards], ["먼저 도착한 알림"])
        self.tick(1)
        self.assertEqual([title for title, _, _ in self.presenter.cards], ["먼저 도착한 알림", "나중에 도착한 알림"])

    def test_aggressive_stages_are_immediate_and_one_hour_marker_honors_quiet_hours(self):
        task = self.store.add_manual("집중 알림", self.now.date().isoformat())
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(self.now), task))
        self.store.set_setting("notification_mode", "2")
        self.store.set_setting("work_end", "19:31")
        self.assertFalse(self.tick()[0]["urgent_alert"])
        self.tick(1)
        self.assertEqual(self.presenter.cards[0][1].splitlines()[0], "마감 3시간 전")
        self.now = self.now.replace(hour=18, minute=30)
        self.assertFalse(self.tick(recovering=True)[0]["urgent_alert"])
        self.assertTrue(self.tick(1)[0]["urgent_alert"])
        self.assertEqual(self.presenter.cards[1][1].splitlines()[0], "마감 1시간 전")
        self.store.set_setting("notification_quiet_hours", "18:30/20:00")
        self.assertTrue(self.tick()[0]["urgent_alert"])  # AL-09: quiet hours hold alerts back, not the panel highlight
        self.store.set_setting("notification_quiet_hours", None)
        self.now = self.now.replace(hour=19)
        self.assertFalse(self.tick(recovering=True)[0]["urgent_alert"])

    def test_workday_warning_boundary_and_explicit_cancellation(self):
        self.store.set_setting("work_end", "18:00")
        self.store.set_setting("workday_override:2026-06-16", "short:16:30")
        calendar = read_workday_calendar(self.store)
        self.assertEqual(calendar.end_on(date(2026, 6, 16)), time(16, 30))
        self.assertFalse(calendar.working(date(2026, 8, 17)))
        exact = self.store.add_manual("단축 업무", "2026-06-16")
        self.assertEqual(self.tick()[0]["status"], "마감 초과 · 근무 종료 지남")
        self.store.set_setting("workday_override:2026-06-16", None)
        self.tick(30)
        self.assertEqual(self.tick()[0]["status"], "사전 경고")
        self.assertTrue(self.store.set_status(exact, "끝남"))
        self.assertEqual(self.tick()[0]["status"], "끝남")

    def test_workday_subtraction_crosses_leap_day_weekends_and_observed_holidays(self):
        self.store.set_setting("work_end", "18:00")
        schedule = read_workday_calendar(self.store)
        windows = (
            (date(2028, 3, 2), (date(2028, 2, 29), date(2028, 2, 28), date(2028, 2, 25))),
            (date(2026, 8, 18), (date(2026, 8, 14), date(2026, 8, 13), date(2026, 8, 12))),
        )
        for start, expected in windows:
            with self.subTest(start=start):
                self.assertEqual(tuple(schedule.subtract_workdays(start, count) for count in (1, 2, 3)), expected)
                self.assertIsNone(schedule.cutoff(start - timedelta(days=1)))
        self.store.set_setting("workday_override:2028-03-01", "short:13:30")
        schedule = read_workday_calendar(self.store)
        holiday = date(2028, 3, 1)
        self.assertEqual(schedule.subtract_workdays(date(2028, 3, 2), 1), holiday)
        self.assertEqual(schedule.cutoff(holiday), datetime(2028, 3, 1, 13, 30, tzinfo=KST))
        self.assertEqual(schedule.cutoff(holiday, time(11)), datetime(2028, 3, 1, 11, tzinfo=KST))

    def test_exact_holiday_deadline_dispatches_once_through_leap_day_clock_rollback(self):
        self.now = datetime(2028, 2, 29, 23, 59, tzinfo=KST)
        task = self.store.add_manual("공휴일 명시 마감", "2028-03-01")
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(self.now), task))
        self.store._connection.execute("UPDATE task_plan SET due_time='00:00' WHERE task_id=?", (task,))
        self.store.set_setting("notification_quiet_hours", "23:58/00:00")
        self.assertFalse(self.tick()[0]["deadline_overdue"])
        self.assertEqual(self.presenter.cards, [])
        self.assertTrue(self.tick(1)[0]["deadline_overdue"])
        self.assertEqual(len(self.presenter.cards), 1)
        self.assertEqual(self.presenter.cards[0][2]["task_id"], task)
        checkpoint = self.store._connection.execute("SELECT through_utc FROM reminder_checkpoint").fetchone()[0]
        self.assertEqual(checkpoint, "2028-02-29T15:00:00.0000000Z")
        self.tick(-2)
        self.runtime = self.new_runtime()
        self.tick(1)
        self.assertEqual(self.store._connection.execute("SELECT through_utc FROM reminder_checkpoint").fetchone()[0],
                         checkpoint)
        self.tick(1)
        self.tick(1)
        self.assertEqual(len(self.presenter.cards), 1)
        self.assertEqual(self.store._connection.execute(
            "SELECT intended_utc,state FROM notification_dispatch"
        ).fetchone()[:], (checkpoint, "delivered"))

    def test_past_date_is_overdue_without_a_fabricated_deadline_signal(self):
        old = self.store.add_manual("이전 날짜 문서", "2026-06-15")
        current = self.store.add_manual("오늘 날짜 문서", "2026-06-16")
        self.store._connection.execute("UPDATE tasks SET created_at=?", (_stamp(self.now - timedelta(days=2)),))
        initial = {task["id"]: task for task in self.tick()}
        self.assertTrue(initial[old]["deadline_overdue"])
        self.assertEqual(initial[old]["status"], "마감 초과")
        self.assertFalse(initial[current]["deadline_overdue"])
        self.store.set_setting("work_end", "18:00")
        self.store.set_setting("workday_override:2026-06-16", "holiday")
        self.now = self.now.replace(hour=23, minute=59)
        self.assertFalse(self.tick(recovering=True)[1]["deadline_overdue"])
        self.assertTrue(self.tick(1)[1]["deadline_overdue"])
        self.assertEqual(self.presenter.cards, [])
        # AL-12: the holiday deadline was announced on the workday before (6/15 17:00), earlier than this run's
        # checkpoint, so nothing counts as missed on the holiday itself any more.
        self.assertEqual(self.presenter.counts[0], 0)
        self.assertEqual(self.store._connection.execute("SELECT COUNT(*) FROM missed_reminders").fetchone()[0], 0)

    def test_no_event_three_day_gap_is_offered_once_until_acknowledged(self):
        start = self.now
        self.tick()
        self.assertIsNone(self.presenter.inactive_interval)
        self.runtime = self.new_runtime()
        self.tick(minutes=3 * 24 * 60)
        self.assertEqual(self.presenter.inactive_interval, (start, self.now))
        self.assertEqual(self.presenter.counts, (0, 0, 0, 0))
        self.assertEqual(self.presenter.cards, [])
        original_interval = self.presenter.inactive_interval
        self.runtime = self.new_runtime()
        self.tick(1)
        self.assertEqual(self.presenter.inactive_interval, original_interval)
        self.presenter.acknowledge()
        self.assertIsNone(self.presenter.inactive_interval)
        self.runtime = self.new_runtime()
        self.tick(1)
        self.assertIsNone(self.presenter.inactive_interval)

    def test_recovery_counts_only_newly_overdue_even_when_notifications_are_quiet(self):
        self.store.set_setting("notification_mode", "0")
        self.store.set_setting("work_end", "18:00")
        self.store.set_setting("workday_override:2026-06-17", "holiday")
        self.store.add_manual("이미 마감 초과", "2026-06-15")
        self.store.add_manual("근무 종료 마감", "2026-06-16")
        self.store.add_manual("시간 없는 휴무일 마감", "2026-06-17")
        self.store._connection.execute("UPDATE tasks SET created_at=?", (_stamp(self.now - timedelta(days=2)),))
        self.tick()
        created_later = self.store.add_manual("중단 이후 생성한 업무", "2026-06-17")
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?",
                                       (_stamp(self.now + timedelta(days=1)), created_later))
        self.runtime = self.new_runtime()
        self.tick(3 * 24 * 60)
        self.assertEqual(self.presenter.newly_overdue, 2)
        self.assertEqual(self.presenter.counts, (0, 0, 0, 0))
        self.assertEqual(self.presenter.cards, [])
        earlier_acknowledgement = self.presenter.acknowledge

        upcoming = self.store.add_manual("다음 중단 때 경과", "2026-06-19")
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(self.now), upcoming))
        self.runtime = self.new_runtime()
        self.tick(2 * 24 * 60)
        self.assertEqual(self.presenter.newly_overdue, 3)
        earlier_acknowledgement()
        self.assertEqual(self.presenter.newly_overdue, 1)
        self.presenter.acknowledge()
        self.runtime = self.new_runtime()
        self.tick(1)
        self.assertEqual(self.presenter.newly_overdue, 0)

    def test_estimate_has_a_review_signal_and_never_becomes_an_actual_deadline(self):
        from schedule_helper.desktop_timing import decorate_tasks
        cal = read_workday_calendar(self.store)
        task = {"id": 1, "title": "금주 중 제출", "status": "할 일", "due": None,
                "estimated_due": "2026-06-19", "estimate_status": "inferred"}
        signals = list(_signals(task, "normal", cal))
        self.assertEqual([signal.detail for signal in signals], ["추정 기한 확인"])
        after = datetime(2026, 6, 20, 12, tzinfo=KST)
        row = decorate_tasks([task], cal, after)[0]
        self.assertEqual(row["status"], "추정 기한 경과")
        self.assertFalse(row["deadline_overdue"])
        self.assertIsNone(row["due"])
        task["estimate_status"] = "unverified"
        self.assertFalse(list(_signals(task, "normal", cal)))


class NextSignalPreviewTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "preview.sqlite3")
        self.addCleanup(self.store.close)
        self.now = datetime(2026, 1, 5, 10, 0, tzinfo=KST)  # Monday

    def task(self, **values):
        return {"id": 1, "title": "시험", "status": "해야 함", "due": None, "due_time": None, "reminder_utc": None,
                "habit_start_days": None, "habit_clock": None, "created_utc": None, **values}

    def test_fixed_reminder(self):
        from schedule_helper.desktop_timing import describe_next_signal, next_signal
        task = self.task(reminder_utc=_stamp(datetime(2026, 1, 6, 8, 30, tzinfo=KST)))
        found = next_signal(task, self.store, self.now)
        self.assertEqual(found, (datetime(2026, 1, 6, 8, 30, tzinfo=KST), "알림 시각 도달"))
        self.assertEqual(describe_next_signal(task, self.store, self.now), "다음 알림: 1/6(화) 08:30 · 지정한 알림")

    def test_due_based_habit_with_and_without_clock(self):
        from schedule_helper.desktop_timing import describe_next_signal, next_signal
        task = self.task(due="2026-01-14", habit_start_days=3, habit_clock="08:30")
        found = next_signal(task, self.store, self.now)
        # Jan 11 is a Sunday: the alert moves to the last workday before it.
        self.assertEqual(found[0].date().isoformat(), "2026-01-09")
        self.assertEqual(found[1], "업무 습관 · 권장 착수")
        self.assertEqual(describe_next_signal(task, self.store, self.now), "다음 알림: 1/9(금) 08:30 · 마감 기준 알림(마감 3일 전)")
        self.store.set_setting("work_end", "18:00")
        bare = next_signal(self.task(due="2026-01-14", habit_start_days=2), self.store, self.now)
        self.assertEqual(bare, (datetime(2026, 1, 12, 18, 0, tzinfo=KST), "업무 습관 · 권장 착수"))

    def test_recommended_start_replaces_due_based_alert(self):
        from schedule_helper.desktop_timing import describe_next_signal, next_signal
        task = self.task(due="2026-01-14", habit_start_days=3, habit_clock="08:30", recommended_start="2026-01-07")
        found = next_signal(task, self.store, self.now)
        self.assertEqual(found[1], "권장 착수일 도래")
        text = describe_next_signal(task, self.store, self.now)
        self.assertEqual(text.splitlines()[0], "다음 알림: 1/7(수) 09:00 · 권장 착수일")
        self.assertEqual(text.splitlines()[1], "권장 착수일이 있어 그 알림이 마감 기준 알림 대신 울립니다.")

    def test_due_based_day_already_past_is_explained(self):
        from schedule_helper.desktop_timing import describe_next_signal
        # Due Tue Jan 6, 1 day before = Mon Jan 5 08:30, already past at 10:00 Monday.
        text = describe_next_signal(self.task(due="2026-01-06", habit_start_days=1, habit_clock="08:30"), self.store, self.now)
        self.assertEqual(text.splitlines()[1], "마감 기준 알림일(1/5(월))이 이미 지나 울리지 않습니다.")
        # Due Mon Jan 5 + 1 day before = Sunday Jan 4: moved to Friday Jan 2, also past.
        text = describe_next_signal(self.task(due="2026-01-05", habit_start_days=1, habit_clock="08:30"), self.store, self.now)
        self.assertEqual(text.splitlines()[1], "마감 기준 알림일(1/2(금), 근무일이 아니어서 앞당겨짐)이 이미 지나 울리지 않습니다.")
        # Upcoming due-based alert: no extra line.
        text = describe_next_signal(self.task(due="2026-01-14", habit_start_days=3, habit_clock="08:30"), self.store, self.now)
        self.assertEqual(len(text.splitlines()), 1)

    def test_habit_without_due_explains_missing_alert(self):
        from schedule_helper.desktop_timing import describe_next_signal
        text = describe_next_signal(self.task(habit_start_days=2), self.store, self.now)
        self.assertEqual(text, "예정된 알림이 없습니다.\n실제 마감이 없어 마감 기준 알림은 울리지 않습니다.")

    def test_quiet_closed_and_empty(self):
        from schedule_helper.desktop_timing import describe_next_signal
        self.assertEqual(describe_next_signal(self.task(status="끝남", due="2026-01-14"), self.store, self.now),
                         "끝난 업무라 알림이 없습니다.")
        self.assertEqual(describe_next_signal(self.task(), self.store, self.now), "예정된 알림이 없습니다.")
        from schedule_helper.workspace_settings import write_setting
        write_setting(self.store._connection, "notification_task:1", "0")
        self.assertEqual(describe_next_signal(self.task(due="2026-01-14"), self.store, self.now),
                         "이 업무는 알림이 꺼져 있습니다.")

    def test_alert_in_quiet_hours_is_shown_when_they_end(self):
        from schedule_helper.desktop_timing import next_signal
        self.store.set_setting("notification_quiet_hours", "22:00/08:00")
        task = self.task(reminder_utc=_stamp(datetime(2026, 1, 6, 23, 30, tzinfo=KST)))
        self.assertEqual(next_signal(task, self.store, self.now)[0], datetime(2026, 1, 7, 8, 0, tzinfo=KST))

    def test_bad_dates_return_empty_text(self):
        from schedule_helper.desktop_timing import describe_next_signal
        self.assertEqual(describe_next_signal(self.task(due="2026-13-45"), self.store, self.now), "")
