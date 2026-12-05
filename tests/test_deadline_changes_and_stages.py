from datetime import date, time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import NotificationPreferences, WorkdayCalendar, _signals, reminder_stages
from schedule_helper.operations import save_details


class DeadlinePolicyTests(TestCase):
    def test_time_only_change_records_user_evidence_and_checks_stale_snapshot(self):
        details = {"due_time":"18:00", "condition":"", "completion_check":"", "priority":0, "lead_days":0}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "tasks.db"
            with DesktopStore(path) as store:
                ident = store.add_manual("서식", "2030-12-31")
                task = store.tasks()[0]
                save_details(store, task, task["title"], task["due"], details, "")
                original = store.tasks()[0]
                save_details(store, original, task["title"], task["due"], dict(details, due_time="15:00"), "")
                with self.assertRaises(ValueError):
                    save_details(store, original, task["title"], task["due"], details, "")
            with DesktopStore(path) as store:
                self.assertEqual(store.tasks()[0]["due_time"], "15:00")
                history = store._connection.execute("SELECT event FROM task_history WHERE task_id=? ORDER BY id DESC LIMIT 1",
                                                    (ident,)).fetchone()[0]
                self.assertEqual(history, "마감 2030-12-31 18:00 → 2030-12-31 15:00 · 사용자 지정")

    def test_custom_stages_persist_and_only_last_is_urgent(self):
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "timing.db") as store:
            store.set_setting("notification_aggressive_minutes", "3,120,30")
            options = NotificationPreferences(store)
            task = {"id":1, "title":"제출", "due":date(2030, 12, 31).isoformat(), "due_time":"11:00"}
            signals = list(_signals(task, "aggressive", WorkdayCalendar(time(18), {}), options.aggressive_minutes))
            self.assertEqual([s.detail for s in signals], ["마감 2시간 전","마감 30분 전","마감 3분 전"])
            self.assertEqual([s.urgent for s in signals], [False,False,True])
            for invalid in ("", "10,10", "0", "10081", "1,xx"):
                with self.assertRaises(ValueError):
                    reminder_stages(invalid)
