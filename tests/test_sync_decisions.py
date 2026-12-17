"""Decisions taken before sync phase 2 (docs/qa/SYNC-PHASE1.md, "2단계 전 결정 반영"), on disposable databases.

1. restore issues a new device id as well as a new generation, 2. the logical time is the real edit time,
3. tasks.scheduled_utc is not synchronised, 4. receiving a delete unlinks PC-only records instead of deleting them.
"""

import json
import sqlite3
import time
import unittest

from schedule_helper import sync_journal
from tests.test_sync_journal import (SyncCase, count, delete_task, edit, last_seq, meta, outbox, raw_tasks, title_of)


def copy_of(store, path):
    """A byte-faithful backup of the store's database, opened without the application (like a restored file)."""
    target = sqlite3.connect(path, isolation_level=None)
    store._connection.backup(target)
    target.execute("PRAGMA foreign_keys=ON")
    return target


class RestoreReissuesDevice(SyncCase):
    def test_restore_changes_device_and_generation(self):
        store = self.open()
        db = store._connection
        sync_journal.install(db)
        device, generation = meta(db, "device_id"), meta(db, "generation")
        new_generation = sync_journal.mark_replaced(db, "restore")
        self.assertNotEqual(meta(db, "device_id"), device)
        self.assertRegex(meta(db, "device_id"), r"^[0-9a-f]{32}$")
        self.assertNotEqual(new_generation, generation)
        self.assertEqual(meta(db, "generation"), new_generation)
        # the logical clock keeps working under the new device id
        self.assertTrue(meta(db, "hlc").endswith(meta(db, "device_id")) or meta(db, "hlc").endswith(device))
        self.assertEqual(sync_journal.export_bundle(db)["device"], meta(db, "device_id"))

    def test_own_old_bundle_is_a_foreign_bundle_after_restore_and_follows_lww(self):
        a, b, (task,), _ = self.pair()
        gid = sync_journal.gid_for_task(a._connection, task)
        backup = copy_of(a, self.root / "backup.sqlite3")
        self.addCleanup(backup.close)
        edit(a, task, "백업 뒤의 제목")
        old = sync_journal.export_bundle(a._connection)  # made by the old device id
        self.assertEqual(old["device"], meta(backup, "device_id"))
        # the backup is restored on another PC: it must not be taken for the machine that wrote `old`
        sync_journal.mark_replaced(backup, "restore")
        self.assertNotEqual(meta(backup, "device_id"), old["device"])
        result = sync_journal.apply_bundle(backup, old)
        self.assertGreaterEqual(count(result["applied"]), 1)
        self.assertEqual(title_of(backup, sync_journal.task_for_gid(backup, gid)), "백업 뒤의 제목")
        # a newer local value beats the same old bundle (LWW, not "ignored" and not "overwritten")
        time.sleep(0.02)
        local = sync_journal.task_for_gid(a._connection, gid)
        edit(a, local, "로컬이 더 새것")
        sync_journal.mark_replaced(a._connection, "restore")
        again = sync_journal.apply_bundle(a._connection, old)
        self.assertEqual(count(again["applied"]), 0)
        self.assertGreaterEqual(count(again["skipped"]), 1)
        self.assertEqual(title_of(a._connection, local), "로컬이 더 새것")

    def test_unsent_outbox_goes_out_under_the_new_device_as_differences_only(self):
        a, b, (task,), _ = self.pair()
        gid = sync_journal.gid_for_task(a._connection, task)
        edit(a, task, "미전송 제목")
        sync_journal.flush(a._connection)  # unsent: stays in the outbox
        pending = outbox(a._connection)
        self.assertTrue(pending)
        backup = copy_of(a, self.root / "unsent.sqlite3")
        self.addCleanup(backup.close)
        old_device = meta(backup, "device_id")
        sync_journal.mark_replaced(backup, "restore")
        bundle = sync_journal.export_bundle(backup)
        self.assertNotEqual(bundle["device"], old_device)
        self.assertEqual(bundle["generation"], meta(backup, "generation"))
        self.assertEqual([change["fields"] for change in bundle["changes"]], [change["fields"] for change in pending])
        # replaced files are compared again against the shadow, but unchanged values are not sent twice
        self.assertEqual(sync_journal.flush(backup), 0)
        result = sync_journal.apply_bundle(b._connection, bundle)
        self.assertGreaterEqual(count(result["applied"]), 1)
        self.assertEqual(title_of(b._connection, sync_journal.task_for_gid(b._connection, gid)), "미전송 제목")


class RealEditTime(SyncCase):
    def test_dirty_keeps_the_latest_change_time(self):
        store = self.open()
        db = store._connection
        task = store.add_manual("시각", "2030-05-01")
        sync_journal.flush(db)
        edit(store, task, "첫 수정")
        first = db.execute("SELECT changed_ms FROM sync_dirty WHERE entity='task' AND local_key=?", (task,)).fetchone()[0]
        self.assertIsNotNone(first)
        self.assertLess(abs(first - time.time() * 1000), 5000)
        time.sleep(0.03)
        edit(store, task, "둘째 수정")
        second = db.execute("SELECT changed_ms FROM sync_dirty WHERE entity='task' AND local_key=?", (task,)).fetchone()[0]
        self.assertGreater(second, first)
        before = last_seq(db)
        time.sleep(0.03)
        sync_journal.flush(db)  # flushed later, but stamped with the edit time (never behind the local clock + 1)
        stamp = outbox(db, before)[-1]["hlc"]
        self.assertLess(int(stamp[:13]), second + 25)
        self.assertGreaterEqual(int(stamp[:13]), second)

    def test_earlier_edit_flushed_later_loses_to_later_edit_flushed_earlier(self):
        a, b, (task,), _ = self.pair()
        gid = sync_journal.gid_for_task(a._connection, task)
        edit(a, task, "A가 먼저 고침")
        time.sleep(0.05)
        edit(b, sync_journal.task_for_gid(b._connection, gid), "B가 나중에 고침")
        time.sleep(0.05)
        bundle_b = sync_journal.export_bundle(b._connection)  # B flushes first
        time.sleep(0.05)
        bundle_a = sync_journal.export_bundle(a._connection)  # A flushes last, with the older edit
        sync_journal.apply_bundle(b._connection, bundle_a)
        sync_journal.apply_bundle(a._connection, bundle_b)
        for store in (a, b):
            self.assertEqual(title_of(store._connection, sync_journal.task_for_gid(store._connection, gid)), "B가 나중에 고침")

    def test_old_database_without_the_column_is_migrated_and_triggers_rebuilt(self):
        store = self.open()
        db = store._connection
        task = store.add_manual("옛 DB", "2030-05-01")
        sync_journal.flush(db)
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name GLOB 'sync_dirty_*'").fetchall():
            db.execute(f'DROP TRIGGER "{name}"')
        db.execute("DROP TABLE sync_dirty")
        db.execute("CREATE TABLE sync_dirty(entity TEXT NOT NULL, local_key INTEGER NOT NULL, PRIMARY KEY(entity,local_key))")
        sync_journal.install(db)
        columns = [row[1] for row in db.execute("PRAGMA table_info(sync_dirty)")]
        self.assertIn("changed_ms", columns)
        edit(store, task, "마이그레이션 뒤 수정")
        self.assertIsNotNone(db.execute("SELECT changed_ms FROM sync_dirty WHERE entity='task' AND local_key=?",
                                        (task,)).fetchone()[0])
        self.assertEqual(sync_journal.flush(db), 1)
        # same table kept in place (column added), not only for freshly dropped ones
        db.execute("ALTER TABLE sync_dirty RENAME TO sync_dirty_new")
        db.execute("CREATE TABLE sync_dirty(entity TEXT NOT NULL, local_key INTEGER NOT NULL, PRIMARY KEY(entity,local_key))")
        db.execute("INSERT INTO sync_dirty SELECT entity,local_key FROM sync_dirty_new")
        db.execute("DROP TABLE sync_dirty_new")
        sync_journal.install(db)
        self.assertIn("changed_ms", [row[1] for row in db.execute("PRAGMA table_info(sync_dirty)")])
        self.assertEqual(sync_journal.flush(db), 0)


class ScheduledUtcIsLocal(SyncCase):
    def test_only_scheduled_utc_changing_flushes_nothing(self):
        store = self.open()
        db = store._connection
        task = store.add_manual("알림 표식", "2030-05-01")
        first = sync_journal.flush(db)
        self.assertGreaterEqual(first, 1)
        self.assertNotIn("tasks.scheduled_utc", {key for change in outbox(db) for key in change["fields"]})
        db.execute("UPDATE tasks SET scheduled_utc='2030-04-30T00:00:00Z' WHERE id=?", (task,))
        self.assertEqual(sync_journal.flush(db), 0)
        db.execute("UPDATE tasks SET scheduled_utc=NULL WHERE id=?", (task,))
        self.assertEqual(sync_journal.flush(db), 0)

    def test_received_scheduled_utc_is_not_applied(self):
        a, b = self.open("a"), self.open("b")
        a.add_manual("받는 쪽 표식", "2030-05-01")
        bundle = sync_journal.export_bundle(a._connection)
        for change in bundle["changes"]:
            if change["entity"] == "task":
                change["fields"]["tasks.scheduled_utc"] = "2031-01-01T00:00:00Z"
        sync_journal.apply_bundle(b._connection, bundle)
        self.assertEqual([tuple(row) for row in b._connection.execute("SELECT scheduled_utc FROM tasks")], [(None,)])
        self.assertEqual(sync_journal.flush(b._connection), 0)


class DeleteUnlinksPcOnlyRecords(SyncCase):
    def received_delete(self):
        a, b, (task,), _ = self.pair()
        gid = sync_journal.gid_for_task(a._connection, task)
        return a, b, gid, sync_journal.task_for_gid(b._connection, gid), task

    def test_history_and_other_pc_only_rows_survive_a_received_delete(self):
        a, b, gid, local, task = self.received_delete()
        db = b._connection
        history = db.execute("SELECT count(*) FROM task_history WHERE task_id=?", (local,)).fetchone()[0]
        self.assertGreaterEqual(history, 1)
        delete_task(a, task)
        result = sync_journal.apply_bundle(db, sync_journal.export_bundle(a._connection))
        self.assertGreaterEqual(count(result["applied"]), 1)
        self.assertEqual(raw_tasks(db), [])
        self.assertEqual(db.execute("SELECT count(*) FROM task_history WHERE task_id=?", (local,)).fetchone()[0], history)
        self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        self.assertEqual(sync_journal.flush(db), 0)

    def test_nullable_reference_is_set_to_null_and_the_row_stays(self):
        a, b, gid, local, task = self.received_delete()
        db = b._connection
        db.execute("INSERT INTO ai_registration_requests(id,input,state) VALUES (1,'입력','approved')")
        db.execute("INSERT INTO ai_registration_items(request_id,position,title) VALUES (1,0,'항목')")
        db.execute("INSERT INTO ai_registration_policy(request_id,mode,applied_utc) VALUES (1,1,'2030-01-01T00:00:00Z')")
        db.execute("INSERT INTO ai_registration_auto_tasks(request_id,position,task_id,created_utc) VALUES (1,0,?,?)",
                   (local, "2030-01-01T00:00:00Z"))
        delete_task(a, task)
        result = sync_journal.apply_bundle(db, sync_journal.export_bundle(a._connection))
        self.assertGreaterEqual(count(result["applied"]), 1)
        self.assertEqual(raw_tasks(db), [])
        self.assertEqual([tuple(row) for row in db.execute("SELECT request_id,task_id FROM ai_registration_auto_tasks")], [(1, None)])

    def test_not_null_reference_makes_the_delete_a_conflict_and_nothing_is_removed(self):
        a, b, gid, local, task = self.received_delete()
        db = b._connection
        category = db.execute("SELECT id FROM work_categories LIMIT 1").fetchone()[0]
        db.execute("INSERT INTO work_habit_edits(task_id,category_id,title) VALUES (?,?,?)", (local, category, "PC 전용"))
        delete_task(a, task)
        before = state_of(db, local)
        result = sync_journal.apply_bundle(db, sync_journal.export_bundle(a._connection))
        self.assertGreaterEqual(count(result["conflicts"]), 1)
        self.assertEqual(count(result["applied"]), 0)
        self.assertEqual(raw_tasks(db), [local])
        self.assertEqual(db.execute("SELECT count(*) FROM work_habit_edits WHERE task_id=?", (local,)).fetchone()[0], 1)
        self.assertEqual(state_of(db, local), before)
        self.assertFalse(db.execute("SELECT 1 FROM sync_shadow WHERE gid=? AND field='@deleted'", (gid,)).fetchone())


def state_of(db, task):
    return [tuple(row) for row in db.execute("SELECT * FROM task_plan WHERE task_id=?", (task,))] + \
        [tuple(row) for row in db.execute("SELECT id,title FROM tasks WHERE id=?", (task,))]


if __name__ == "__main__":
    unittest.main()
