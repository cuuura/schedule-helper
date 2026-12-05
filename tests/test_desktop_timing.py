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
