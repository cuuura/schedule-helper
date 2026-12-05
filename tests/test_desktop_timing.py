from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, ReminderRuntime, _stamp, read_workday_calendar


class NotificationPresenter:
    def __init__(self):
        self.cards = []
        self.deliver = True
        self.available = True

    def can_show_reminder(self, mode):
        return self.available

    def show_recovery(self, *counts, acknowledge, inactive_interval):
        self.counts, self.acknowledge = counts, acknowledge
        self.inactive_interval = inactive_interval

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
        first = self.add_reminder("공문 A", 1)
        self.add_reminder("공문 B", 2)
        self.store._connection.execute(
            "INSERT INTO task_plan(task_id,condition,completion_check,priority,lead_days) VALUES (?, '', ?, 0, 0)",
            (first, "결재 완료 확인"),
        )
        self.tick()
        for _ in range(5):
            self.tick(1)
        self.assertEqual(self.presenter.cards, [])
        self.assertEqual(self.store._connection.execute("SELECT COUNT(*) FROM notification_dispatch").fetchone()[0], 0)
        self.tick(1)
        self.assertEqual([(title, detail) for title, detail, _ in self.presenter.cards],
                         [("챙길 업무 2건", "공문 A · 결재 완료 확인\n공문 B")])
        self.assertEqual([row[0] for row in self.store._connection.execute("SELECT state FROM notification_dispatch")],
                         ["delivered", "delivered"])

    def test_restart_distinguishes_queued_and_attempted_alerts(self):
        first = self.add_reminder("아직 발송 대기", 1)
        second = self.add_reminder("카드 표시 시도", 1)
        self.store.set_setting(f"notification_task:{second}", "3")
        self.presenter.deliver = False
        self.tick()
        self.tick(1)
        self.assertEqual(len(self.presenter.cards), 1)
        self.runtime = self.new_runtime()
        self.tick(1, new_occurrences=2)
        self.assertEqual(self.presenter.counts, (1, 1, 0, 2))
        self.assertEqual(self.presenter.inactive_interval, (self.now - timedelta(minutes=1), self.now))
        self.assertEqual(self.store._connection.execute("SELECT task_id FROM missed_reminders").fetchone()[0], first)
        safe_checkpoint = self.store._connection.execute("SELECT through_utc FROM reminder_checkpoint").fetchone()[0]
        self.tick(-2)
        self.assertEqual(self.store._connection.execute("SELECT through_utc FROM reminder_checkpoint").fetchone()[0],
                         safe_checkpoint)
        prior_summary = self.presenter.acknowledge
        self.runtime = self.new_runtime()
        self.tick(3, new_occurrences=1)
        self.assertEqual(self.presenter.counts, (1, 1, 0, 3))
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
            "INSERT INTO task_plan(task_id,due_time,condition,completion_check,priority,lead_days) VALUES (?,?, '', '', 2, 0)",
            (urgent, "16:36"),
        )
        self.tick()
        for _ in range(6):
            self.tick(1)
        self.assertEqual([title for title, _, _ in self.presenter.cards], ["긴급 마감"])
        self.assertEqual(self.presenter.cards[0][2]["task_id"], urgent)
        self.assertIn("기한 2026-06-16 16:36", self.presenter.cards[0][1])
        self.tick(1)
        self.assertEqual([title for title, _, _ in self.presenter.cards], ["긴급 마감", "챙길 업무 2건"])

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
        self.assertFalse(self.tick()[0]["urgent_alert"])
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
        self.assertEqual(self.tick()[0]["status"], "마감 초과")
        self.store.set_setting("workday_override:2026-06-16", None)
        self.tick(30)
        self.assertEqual(self.tick()[0]["status"], "사전 경고")
        self.assertTrue(self.store.set_status(exact, "끝남"))
        self.assertEqual(self.tick()[0]["status"], "끝남")
