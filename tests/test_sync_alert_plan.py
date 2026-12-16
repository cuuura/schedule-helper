"""B7-B9 (docs/qa/SYNC-PHASE1.md, 1b): the alert plan that `compute_alert_plan` hands to other devices."""
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, UTC, _stamp, next_signal
from schedule_helper.sync_alert_plan import MAX_PER_TASK, compute_alert_plan

NOW = datetime(2026, 12, 16, 10, 0, tzinfo=KST)  # a Wednesday


class PlanTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "plan.sqlite3", product_profile=True)
        self.addCleanup(self.store.close)
        patcher = mock.patch("schedule_helper.display_text._override", lambda: NOW.date())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.db = self.store._connection

    def exact(self, title, day, clock, mode=None):
        task = self.store.add_manual(title, day, due_time=clock)
        self.db.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(NOW - timedelta(days=3)), task))
        if mode is not None:
            self.store.set_setting(f"notification_task:{task}", str(mode))
        return task

    def plan(self, days=14):
        return compute_alert_plan(self.db, NOW.astimezone(UTC), days)

    def pc_next(self, task):
        record = next(item for item in self.store.tasks() if item["id"] == task)
        return next_signal(record, self.store, NOW)

    @staticmethod
    def utc(moment):
        return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def test_b7_first_item_matches_the_pc_next_signal(self):
        task = self.exact("보고서", "2026-12-17", "17:00")
        plan = self.plan()
        found = self.pc_next(task)
        self.assertEqual(plan[0]["task_id"], task)
        self.assertEqual(plan[0]["at_utc"], self.utc(found[0]))
        self.assertEqual(plan[0]["at_utc"], "2026-12-17T08:00:00Z")
        self.assertEqual((plan[0]["kind"], plan[0]["title"]), (found[1], "보고서"))

    def test_b7_alert_inside_quiet_hours_moves_to_their_end(self):
        self.store.set_setting("notification_quiet_hours", "16:00/18:00")
        task = self.exact("보고서", "2026-12-17", "17:00")
        plan = self.plan()
        self.assertEqual(plan[0]["at_utc"], self.utc(datetime(2026, 12, 17, 18, 0, tzinfo=KST)))
        self.assertEqual(plan[0]["at_utc"], self.utc(self.pc_next(task)[0]))

    def test_b8_finished_and_silenced_tasks_are_left_out(self):
        done = self.exact("끝난 일", "2026-12-17", "17:00")
        silent = self.exact("꺼진 알림", "2026-12-17", "17:00", mode=0)
        archived = self.exact("보관", "2026-12-17", "17:00")
        kept = self.exact("남는 일", "2026-12-17", "17:00")
        self.store.set_status(done, "끝남")
        from schedule_helper.planning import PlanningStore
        PlanningStore(self.store).archive_task(archived)
        self.assertEqual({item["task_id"] for item in self.plan()}, {kept})
        self.assertNotIn(silent, {item["task_id"] for item in self.plan()})

    def test_items_are_sorted_and_limited_to_the_range(self):
        late = self.exact("나중", "2026-12-20", "09:00")
        soon = self.exact("먼저", "2026-12-17", "09:00")
        far = self.exact("범위 밖", "2027-02-01", "09:00")
        past = self.exact("지남", "2026-12-16", "09:00")
        plan = self.plan()
        times = [item["at_utc"] for item in plan]
        self.assertEqual(times, sorted(times))
        self.assertTrue(all(t.endswith("Z") for t in times))
        ids = [item["task_id"] for item in plan]
        self.assertEqual(ids, [soon, late])
        self.assertTrue({far, past}.isdisjoint(ids))
        self.assertEqual([item["task_id"] for item in self.plan(days=2)], [soon])

    def test_aggressive_task_lists_each_stage_with_the_cap_per_task(self):
        task = self.exact("단계 알림", "2026-12-17", "17:00", mode=2)
        self.store.set_setting("notification_aggressive_minutes", "1440,720,180,60,10")
        plan = [item for item in self.plan() if item["task_id"] == task]
        self.assertEqual([item["kind"] for item in plan],
                         ["마감 24시간 전", "마감 12시간 전", "마감 3시간 전", "마감 1시간 전", "마감 10분 전"])
        self.assertTrue(plan[-1]["urgent"])
        with mock.patch("schedule_helper.sync_alert_plan.MAX_PER_TASK", 2):
            self.assertEqual(len([i for i in self.plan() if i["task_id"] == task]), 2)
        self.assertEqual(MAX_PER_TASK, 20)

    def test_snooze_replaces_the_signals_until_it_ends(self):
        task = self.exact("미룸", "2026-12-17", "17:00")
        wake = NOW + timedelta(days=1, hours=2)  # 12-17 12:00, before the deadline alert
        self.db.execute("INSERT INTO notification_snoozes(task_id,due_utc) VALUES (?,?)", (task, _stamp(wake)))
        plan = self.plan()
        self.assertEqual([item["kind"] for item in plan], ["다시 확인할 업무", "마감 시각 도달"])
        self.assertEqual(plan[0]["at_utc"], self.utc(wake))

    def test_b9_plan_changes_only_when_the_deadline_changes(self):
        task = self.exact("보고서", "2026-12-17", "17:00")
        first = self.plan()
        self.assertEqual(first, self.plan())
        self.db.execute("UPDATE task_plan SET due_time='15:00' WHERE task_id=?", (task,))
        self.assertNotEqual(first, self.plan())
        self.assertEqual(self.plan()[0]["at_utc"], "2026-12-17T06:00:00Z")

    def test_a_plain_connection_without_row_factory_works_and_is_left_unchanged(self):
        import sqlite3
        self.exact("보고서", "2026-12-17", "17:00")
        plain = sqlite3.connect(self.store.path)
        self.addCleanup(plain.close)
        self.assertEqual(compute_alert_plan(plain, NOW.astimezone(UTC)), self.plan())
        self.assertIsNone(plain.row_factory)


if __name__ == "__main__":
    unittest.main()
