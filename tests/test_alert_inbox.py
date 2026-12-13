"""알림함 store layer: rows, dedupe, states, folding, retention, migration and the reminder engine's hooks."""
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from schedule_helper import alert_inbox
from schedule_helper.alert_inbox import AlertInbox, stamp
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, ReminderRuntime, _stamp

UTC = timezone.utc


class Presenter:
    def __init__(self):
        self.cards = []
        self.undelivered = []

    def can_show_reminder(self, mode):
        return True

    def set_missed_items(self, items):
        pass

    def show_recovery(self, *counts, acknowledge, inactive_interval, newly_overdue=0):
        self.counts, self.acknowledge, self.interval = counts, acknowledge, inactive_interval

    def show_reminder(self, title, detail, **actions):
        self.cards.append((title, detail, actions))
        self.undelivered.append(actions["undelivered"])
        actions["delivered"]()
        return True


class StoreCase(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "inbox.sqlite3")
        self.addCleanup(self.store.close)
        self.now = datetime(2026, 12, 7, 10, 0, tzinfo=KST)
        self.inbox = AlertInbox(self.store, clock=lambda: self.now)

    def add(self, task, kind="마감 시각 도달", at=None, source="delivered", title=None, detail=""):
        at = at or self.now
        with self.store._write() as db:
            alert_inbox.add(db, task, kind, title or f"업무{task}", detail, stamp(at), source, now=self.now)

    def lines(self):
        return self.inbox.entries()


class StoreTests(StoreCase):
    def test_table_is_created_by_the_store_migration(self):
        names = {row[0] for row in self.store._connection.execute("SELECT name FROM sqlite_master")}
        self.assertIn("alert_inbox", names)
        self.assertIn("alert_inbox_state", names)

    def test_the_same_alert_is_one_row(self):
        task = self.store.add_manual("보고서")
        self.add(task)
        self.add(task)
        self.assertEqual(self.store._connection.execute("SELECT COUNT(*) FROM alert_inbox").fetchone()[0], 1)

    def test_a_delivery_upgrades_a_missed_row_but_never_reopens_a_handled_one(self):
        task = self.store.add_manual("보고서")
        self.add(task, source="missed", detail="조용한 시간에 가려짐")
        self.assertEqual(self.lines()[0]["section"], "missed")
        self.add(task, source="delivered")
        line = self.lines()[0]
        self.assertEqual((line["section"], line["count"], line["detail"]), ("now", 1, "조용한 시간에 가려짐"))
        self.inbox.mark_seen()
        self.add(task, source="delivered")
        self.assertEqual(self.lines()[0]["state"], "seen")

    def test_a_missed_row_does_not_downgrade_a_delivered_one(self):
        task = self.store.add_manual("보고서")
        self.add(task, source="delivered")
        self.add(task, source="missed")
        self.assertEqual(self.lines()[0]["source"], "delivered")

    def test_alerts_of_one_task_fold_into_a_line_with_a_count(self):
        task = self.store.add_manual("보고서")
        other = self.store.add_manual("공문")
        self.add(task, "마감 3시간 전", self.now - timedelta(hours=3))
        self.add(task, "마감 1시간 전", self.now - timedelta(hours=1))
        self.add(other)
        lines = self.lines()
        self.assertEqual(len(lines), 2)
        folded = next(line for line in lines if line["task_id"] == task)
        self.assertEqual((folded["count"], folded["kind"]), (2, "마감 1시간 전"))
        self.assertEqual(self.inbox.unread(), 2)

    def test_states_badge_and_seen(self):
        first, second = (self.store.add_manual(name) for name in ("가", "나"))
        self.add(first)
        self.add(second, source="missed")
        self.assertEqual(self.inbox.unread(), 2)
        self.inbox.mark_task_seen([first])
        self.assertEqual(self.inbox.unread(), 1)
        self.inbox.mark_seen()
        self.assertEqual(self.inbox.unread(), 0)
        self.assertEqual({line["state"] for line in self.lines()}, {"seen"})

    def test_snooze_leaves_the_badge_and_returns_when_due(self):
        task = self.store.add_manual("보고서")
        self.add(task)
        ids = self.lines()[0]["ids"]
        until = self.inbox.snooze(ids, 30)
        self.assertEqual(self.inbox.unread(), 0)
        line = self.lines()[0]
        self.assertEqual(line["state"], "snoozed")
        self.assertEqual(stamp(line["snooze_until"]), until)
        self.now += timedelta(minutes=31)
        self.assertEqual(self.inbox.unread(), 1)
        self.assertEqual(self.lines()[0]["state"], "new")

    def test_finish_and_restore(self):
        task = self.store.add_manual("보고서")
        self.add(task)
        ids = self.lines()[0]["ids"]
        before = self.inbox.finish(ids)
        self.assertEqual(self.lines()[0]["section"], "history")
        self.assertEqual(self.inbox.unread(), 0)
        self.inbox.restore(before)
        self.assertEqual(self.lines()[0]["state"], "new")

    def test_a_task_completed_archived_or_muted_elsewhere_is_done_and_a_deleted_one_is_gone(self):
        done, muted, gone, open_ = (self.store.add_manual(name) for name in ("완료", "끔", "삭제", "열림"))
        for task in (done, muted, gone, open_):
            self.add(task)
        self.store._connection.execute("UPDATE tasks SET completed_at=? WHERE id=?", (_stamp(self.now), done))
        self.store.set_setting(f"notification_task:{muted}", "0")
        self.store._connection.execute("DELETE FROM tasks WHERE id=?", (gone,))
        sections = {line["task_id"]: line["section"] for line in self.lines()}
        self.assertEqual(sections, {done: "history", muted: "history", open_: "now"})
        self.assertEqual(self.inbox.unread(), 1)

    def test_retention_keeps_30_days_of_handled_rows_and_90_of_open_ones(self):
        tasks = [self.store.add_manual(name) for name in "abcd"]
        old = self.now - timedelta(days=40)
        for task in tasks[:2]:
            self.add(task, at=old)
        self.add(tasks[2], at=self.now - timedelta(days=100))
        self.add(tasks[3])
        with self.store._write() as db:  # created_utc follows the alert time here
            db.execute("UPDATE alert_inbox SET created_utc=intended_utc")
            db.execute("UPDATE alert_inbox SET state='seen' WHERE task_id=?", (tasks[0],))
        self.inbox.entries()
        self.assertEqual({line["task_id"] for line in self.lines()}, {tasks[1], tasks[3]})

    def test_the_table_is_capped(self):
        task = self.store.add_manual("보고서")
        with self.store._write() as db:
            for index in range(alert_inbox.MAX_ROWS + 20):
                alert_inbox.add(db, task, f"종류{index}", "보고서", "", stamp(self.now + timedelta(minutes=index)),
                                "delivered", now=self.now)
            alert_inbox.purge(db, self.now)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM alert_inbox").fetchone()[0], alert_inbox.MAX_ROWS)


class MigrationTests(StoreCase):
    def test_legacy_missed_and_unknown_alerts_are_copied_once(self):
        task = self.store.add_manual("보고서")
        other = self.store.add_manual("공문")
        db = self.store._connection
        db.execute("INSERT INTO missed_reminders(task_id,title,reminder_utc) VALUES (?,?,?)", (task, "보고서", stamp(self.now)))
        db.execute("INSERT INTO missed_reminders(task_id,title,reminder_utc,acknowledged) VALUES (?,?,?,1)",
                   (other, "공문", stamp(self.now)))
        db.execute("INSERT INTO notification_dispatch(task_id,intended_utc,state) VALUES (?,?,'unknown')", (other, stamp(self.now)))
        db.commit()
        with self.store._write() as write:
            self.assertEqual(alert_inbox.import_legacy(write, self.now), 2)
            self.assertEqual(alert_inbox.import_legacy(write, self.now), 0)
        lines = {line["task_id"]: line for line in self.lines()}
        self.assertEqual((lines[task]["source"], lines[other]["source"]), ("missed", "unknown"))
        self.assertEqual(self.inbox.unread(), 2)

    def test_an_older_database_without_the_table_gets_it(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "old.sqlite3"
        first = DesktopStore(path)
        first.add_manual("옛 업무")
        first._connection.execute("DROP TABLE alert_inbox")
        first._connection.commit()
        first.close()
        reopened = DesktopStore(path, product_profile=True)  # what the app opens; a bare C# sample file is left as it is
        self.addCleanup(reopened.close)
        self.assertEqual(reopened._connection.execute("SELECT COUNT(*) FROM alert_inbox").fetchone()[0], 0)

    def test_without_the_table_the_helpers_create_it_instead_of_failing(self):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, completed_at TEXT)")
        alert_inbox.add(db, 1, "알림", "제목", "", stamp(self.now), "missed", now=self.now)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM alert_inbox").fetchone()[0], 1)

    def test_workspace_reset_knows_the_table(self):
        from schedule_helper import workspace_reset

        self.assertIn("alert_inbox", workspace_reset._CLEAR)
        self.add(self.store.add_manual("보고서"))
        workspace_reset._scope(self.store._connection)  # raises for a table the reset does not know


class EngineTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.presenter = Presenter()
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)

    def reminder(self, title, at):
        task = self.store.add_manual(title)
        self.store._connection.execute("UPDATE tasks SET reminder_at=?,created_at=? WHERE id=?",
                                       (_stamp(at), _stamp(self.now - timedelta(days=3)), task))
        return task

    def tick(self, minutes=0):
        self.now += timedelta(minutes=minutes)
        return self.runtime.refresh(self.store.tasks())

    def walk(self, minutes):
        for _ in range(minutes):
            self.tick(1)

    def test_a_shown_reminder_enters_the_inbox_even_if_its_card_is_closed(self):
        task = self.reminder("회신", self.now + timedelta(minutes=5))
        self.tick()
        self.walk(6)
        self.assertEqual([card[0] for card in self.presenter.cards], ["회신"])
        line = self.lines()[0]
        self.assertEqual((line["task_id"], line["state"], line["source"]), (task, "new", "delivered"))
        self.assertEqual(self.inbox.unread(), 1)

    def test_an_unconfirmed_balloon_becomes_unknown_in_the_inbox(self):
        self.reminder("회신", self.now + timedelta(minutes=5))
        self.tick()
        self.walk(6)
        self.presenter.undelivered[-1]()
        self.assertEqual(self.lines()[0]["source"], "unknown")

    def test_alerts_missed_while_the_app_was_off_are_listed_per_task(self):
        first = self.reminder("첫 업무", self.now + timedelta(minutes=30))
        second = self.reminder("둘째 업무", self.now + timedelta(minutes=60))
        self.tick()
        self.now += timedelta(hours=3)
        self.runtime.resume()
        self.tick()
        lines = {line["task_id"]: line for line in self.lines()}
        self.assertEqual({lines[first]["section"], lines[second]["section"]}, {"missed"})
        self.assertIn("앱이 꺼져", lines[first]["detail"])
        self.assertEqual(self.inbox.unread(), 2)

    def test_quiet_hours_row_is_upgraded_when_the_alert_is_delivered_later(self):
        self.now = datetime(2026, 12, 7, 21, 50, tzinfo=KST)
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)
        task = self.reminder("야간", datetime(2026, 12, 7, 23, 0, tzinfo=KST))
        self.tick()
        for _ in range(600):
            self.tick(1)
            if self.presenter.cards:
                break
        rows = self.store._connection.execute("SELECT source,detail FROM alert_inbox WHERE task_id=?", (task,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "delivered")
        self.assertIn("조용한 시간", rows[0][1])

    def test_snooze_marks_the_task_and_the_expiry_returns_it(self):
        task = self.reminder("회신", self.now + timedelta(minutes=5))
        self.tick()
        self.walk(6)
        self.runtime.snooze(task, 30)
        self.assertEqual((self.lines()[0]["state"], self.inbox.unread()), ("snoozed", 0))
        self.walk(31)
        states = {line["state"] for line in self.lines()}
        self.assertEqual(states, {"new"})
        self.assertEqual(self.inbox.unread(), 1)

    def test_completing_the_task_elsewhere_closes_its_rows(self):
        task = self.reminder("회신", self.now + timedelta(minutes=5))
        self.tick()
        self.walk(6)
        self.store._connection.execute("UPDATE tasks SET completed_at=? WHERE id=?", (_stamp(self.now), task))
        self.assertEqual(self.inbox.unread(), 0)
        self.assertEqual(self.lines()[0]["section"], "history")

    def test_a_newly_overdue_task_gets_a_row_after_a_stop(self):
        task = self.store.add_manual("마감 업무", "2026-12-08")
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?", (_stamp(self.now - timedelta(days=5)), task))
        self.tick()
        self.now += timedelta(days=3)
        self.runtime.resume()
        self.tick()
        kinds = {line["kind"] for line in self.lines() if line["task_id"] == task}
        self.assertIn("마감 초과", kinds)


if __name__ == "__main__":
    unittest.main()
