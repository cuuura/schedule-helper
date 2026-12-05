import gzip
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.confirmations import entries, install
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, ReminderRuntime
from schedule_helper.operations import save_details
from schedule_helper.planning import PlanningStore


class Presenter:
    def __init__(self):
        self.reminders = []
        self.recovery = None

    def can_show_reminder(self, mode):
        return True

    def show_reminder(self, title, detail, **actions):
        self.reminders.append((title, detail))
        actions["delivered"]()
        return True

    def show_recovery(self, *counts, **_):
        self.recovery = counts


class WaitingRecheckTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "work.sqlite3"
        self.store = DesktopStore(self.path)
        self.addCleanup(self.store.close)
        self.plan = PlanningStore(self.store)
        self.day = date(2042, 3, 16)
        self.at = datetime(2042, 3, 16, 9, tzinfo=KST)

    def test_time_gates_inbox_and_same_day_extension_rejects_stale_review(self):
        ident = self.store.add_manual("시설 결재 재확인")
        self.assertTrue(self.plan.set_waiting(ident, self.day, recheck_time="09:00"))
        install(self.store)
        before = self.at - timedelta(minutes=1)
        self.assertFalse(entries(self.store, current=before))
        at = self.at.astimezone(timezone.utc)
        self.assertIn("09:00", entries(self.store, current=at)[0]["caption"])
        review = self.plan.waiting_reviews(at)[0]
        self.assertEqual(review["recheck_time"], "09:00")
        self.assertTrue(self.plan.resolve_waiting(review, "계속 대기", self.day, at, recheck_time="10:00"))
        self.assertFalse(self.plan.waiting_reviews(at))
        hour_later = at + timedelta(hours=1)
        self.assertFalse(self.plan.resolve_waiting(review, "완료", as_of=hour_later))
        fresh = self.plan.waiting_reviews(hour_later)[0]
        self.assertTrue(self.plan.resolve_waiting(fresh, "이전 상태 복귀", as_of=hour_later))
        self.assertIsNone(self.store.tasks()[0]["recheck_time"])
        self.assertFalse(self.store._connection.execute("SELECT 1 FROM waiting_recheck_times").fetchall())

    def test_details_require_date_and_archive_round_trip_preserves_clock_but_invalidates_review(self):
        ident = self.store.add_manual("원본 확인")
        original = self.store.tasks()[0]
        details = dict(condition="", completion_check="", priority=0, lead_days=0)
        with self.assertRaisesRegex(ValueError, "재확인 날짜"):
            save_details(self.store, original, original["title"], None, details, "",
                         status="기다리는 중", recheck_time="09:00")
        self.assertEqual(self.store.tasks(), [original])
        with self.assertRaisesRegex(ValueError, "HH:MM"):
            self.plan.set_waiting(ident, self.day, recheck_time="24:00")
        save_details(self.store, original, original["title"], None, details, "",
                     recheck=self.day.isoformat(), status="기다리는 중", recheck_time="09:00")
        original = self.store.tasks()[0]
        review = self.plan.waiting_reviews(self.at)[0]
        save_details(self.store, original, original["title"], None, details, "",
                     recheck=self.day.isoformat(), recheck_time="10:00")
        self.assertFalse(self.plan.resolve_waiting(review, "완료", as_of=self.at + timedelta(hours=1)))
        before_archive = self.plan.waiting_reviews(self.at + timedelta(hours=1))[0]
        self.assertTrue(self.plan.archive_task(ident))
        self.assertFalse(self.plan.waiting_reviews(self.at + timedelta(hours=1)))
        self.assertTrue(self.plan.restore_task(ident))
        self.assertEqual(self.store.tasks()[0]["recheck_time"], "10:00")
        self.assertEqual(self.store.tasks()[0]["recheck_date"], self.day.isoformat())
        self.assertFalse(self.plan.waiting_reviews(self.at))
        self.assertFalse(self.plan.resolve_waiting(before_archive, "완료", as_of=self.at + timedelta(hours=1)))

    def test_legacy_and_timed_backup_round_trip(self):
        legacy = self.path.with_name("legacy.sqlite3")
        fixture = Path(__file__).with_name("fixtures") / "csharp-v071.sqlite3.gz"
        raw = gzip.decompress(fixture.read_bytes())
        legacy.write_bytes(raw)
        with DesktopStore(legacy) as old:
            self.assertTrue(all(task["recheck_time"] is None for task in old.tasks()))
            self.assertIsNone(old.migration_backup)
        self.assertEqual(legacy.read_bytes(), raw)
        ident = self.store.add_manual("시각 백업")
        self.plan.set_waiting(ident, self.day, recheck_time="09:00")
        backup = self.plan.backup(self.path.with_name("backup.sqlite3"))
        with DesktopStore(backup, read_only=True) as restored:
            self.assertEqual(restored.tasks()[0]["recheck_time"], "09:00")
            self.assertFalse(PlanningStore(restored).waiting_reviews(self.at - timedelta(minutes=1)))
        with DesktopStore(backup) as changed:
            self.assertTrue(changed.set_status(ident, "끝남"))
            self.assertFalse(changed._connection.execute("SELECT 1 FROM waiting_recheck_times").fetchall())
        self.store._connection.execute("UPDATE waiting_recheck_times SET revision=?", ("0" * 32,))
        invalid = self.path.with_name("stale-backup.sqlite3")
        with self.assertRaisesRegex(ValueError, "읽을 수 없는 업무 또는 날짜"):
            self.plan.backup(invalid)
        self.assertFalse(invalid.exists())

    def test_clock_is_used_for_live_reminders_and_restart_recovery(self):
        for title, clock in (("실시간 확인", "09:00"), ("종료 중 확인", "09:01")):
            ident = self.store.add_manual(title)
            self.plan.set_waiting(ident, self.day, recheck_time=clock)
            self.store.set_setting(f"notification_task:{ident}", "3")
        presenter = Presenter()
        now = self.at - timedelta(minutes=1)
        runtime = ReminderRuntime(self.store, presenter, clock=lambda: now)
        runtime.refresh(self.store.tasks())
        self.assertFalse(presenter.reminders)
        now = self.at
        runtime.refresh(self.store.tasks())
        self.assertEqual([title for title, _ in presenter.reminders], ["실시간 확인"])
        now = self.at + timedelta(minutes=2)
        runtime = ReminderRuntime(self.store, presenter, clock=lambda: now)
        runtime.refresh(self.store.tasks())
        self.assertEqual(presenter.recovery[2], 1)
        self.assertEqual([title for title, _ in presenter.reminders], ["실시간 확인"])
