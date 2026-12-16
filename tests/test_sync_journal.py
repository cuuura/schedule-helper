"""Sync phase 1 acceptance (docs/qa/SYNC-PHASE1.md S1-S14) on disposable databases.

Written from the specification alone. Business operations go through the application paths (DesktopStore, operations.
save_details, task_semantics, task_links, PlanningStore, task_deletion, workspace_reset, working_database); plain SQL is
used only where a comment says why.
"""

import gzip
import json
import re
import sqlite3
import tempfile
import time
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from schedule_helper import sync_journal
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import save_details
from schedule_helper.planning import PlanningStore

FIXTURE = Path(__file__).with_name("fixtures") / "csharp-v071.sqlite3.gz"
# The task tables of the specification (key column in the second slot); `tasks` is keyed by id.
TASK_TABLES = (("tasks", "id"), ("task_board", "task_id"), ("task_deadlines", "task_id"), ("task_plan", "task_id"),
               ("task_archive", "task_id"), ("workspace_cancelled", "task_id"), ("waiting_recheck_times", "task_id"),
               ("waiting_auto_returns", "task_id"), ("annual_cancellation_checks", "task_id"),
               ("task_deadline_data", "task_id"), ("task_importance", "task_id"), ("task_academic_anchors", "task_id"),
               ("task_memo", "task_id"), ("task_links", "task_id"), ("work_habit_task_defaults", "task_id"))
HLC = re.compile(r"^\d{13}-\d{4}-.+$")


def count(value):
    """`conflicts` may be a list or a number; either way, how many."""
    return len(value) if isinstance(value, (list, tuple, set, dict)) else int(value)


def fields_of(raw):
    return json.loads(raw) if isinstance(raw, (str, bytes)) else dict(raw)


def outbox(db, after=0):
    return [dict(seq=row[0], gid=row[1], entity=row[2], op=row[3], fields=fields_of(row[4]), hlc=row[5])
            for row in db.execute("SELECT seq,gid,entity,op,fields,hlc FROM sync_outbox WHERE seq>? ORDER BY seq", (after,))]


def last_seq(db):
    return db.execute("SELECT COALESCE(MAX(seq),0) FROM sync_outbox").fetchone()[0]


def meta(db, key):
    row = db.execute("SELECT value FROM sync_meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def flush_new(db):
    """flush and return (count, the records it appended)."""
    before = last_seq(db)
    made = sync_journal.flush(db)
    return made, outbox(db, before)


def raw_tasks(db):
    return [row[0] for row in db.execute("SELECT id FROM tasks ORDER BY id")]


def delete_task(store, task):
    """The archive list's permanent deletion (planning_ui._delete_archived_task): archive, review, delete."""
    from schedule_helper import task_deletion

    PlanningStore(store).archive_task(task)
    review = task_deletion.review_archived(store, task)
    task_deletion.delete_archived(store, task, review["sources"], datetime.now(timezone.utc).isoformat())


def edit(store, task, title=None, **plan):
    """The detail dialog's save (operations.save_details) with only the given title / plan fields changed."""
    original = next(item for item in store.tasks() if item["id"] == task)
    row = dict(store._connection.execute("SELECT * FROM task_plan WHERE task_id=?", (task,)).fetchone())
    details = {key: row[key] for key in ("condition", "completion_check", "priority", "lead_days", "internal_due",
                                          "due_time", "anchor_task", "anchor_event")}
    details.update(plan)
    return save_details(store, original, title or original["title"], original["due"], details,
                        original["category"], reminder=original["reminder_utc"])


def memo(store, task, text):
    from schedule_helper.task_semantics import save_memo

    with store._write() as db:
        save_memo(db, task, text)


def title_of(db, task):
    row = db.execute("SELECT title FROM tasks WHERE id=?", (task,)).fetchone()
    return row[0] if row else None


def task_by_title(db, title):
    row = db.execute("SELECT id FROM tasks WHERE title=?", (title,)).fetchone()
    return row[0] if row else None


def state(db):
    """Per task title: every included table's row (task id and local keys left out), the anchor task as its title, and
    the per-task notification setting."""
    result = {}
    names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for ident, title in db.execute("SELECT id,title FROM tasks ORDER BY id").fetchall():
        item = {}
        for table, key in TASK_TABLES:
            if table not in names:
                continue
            cursor = db.execute(f"SELECT * FROM {table} WHERE {key}=?", (ident,))
            columns = [column[0] for column in cursor.description]
            rows = []
            for values in cursor.fetchall():
                row = {column: value for column, value in zip(columns, values) if column != key}
                if table == "task_plan" and row.get("anchor_task") is not None:
                    row["anchor_task"] = "anchor:" + str(title_of(db, row["anchor_task"]))
                rows.append(row)
            if rows:
                item[table] = rows
        settings = "workspace_settings" if "workspace_settings" in names else "settings"
        found = db.execute(f"SELECT value FROM {settings} WHERE key=?", (f"notification_task:{ident}",)).fetchone()
        if found:
            item["notification_task"] = found[0]
        assert title not in result, f"duplicate title {title}"
        result[title] = item
    return result


class SyncCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def open(self, name="a"):
        store = DesktopStore(self.root / f"{name}.sqlite3", product_profile=True)
        self.addCleanup(store.close)
        return store

    def pair(self, titles=("공통 업무",)):
        """A with the tasks, exported once, applied to an empty B, and both outboxes cleared."""
        a, b = self.open("a"), self.open("b")
        ids = [a.add_manual(title, "2030-05-01") for title in titles]
        base = sync_journal.export_bundle(a._connection)
        result = sync_journal.apply_bundle(b._connection, base)
        self.assertGreaterEqual(count(result["applied"]), 1)
        sync_journal.acknowledge(a._connection, last_seq(a._connection))
        sync_journal.flush(b._connection)
        sync_journal.acknowledge(b._connection, last_seq(b._connection))
        return a, b, ids, base

    def exchange(self, a, b):
        bundle_a = sync_journal.export_bundle(a._connection)
        bundle_b = sync_journal.export_bundle(b._connection)
        return (sync_journal.apply_bundle(b._connection, bundle_a), sync_journal.apply_bundle(a._connection, bundle_b),
                bundle_a, bundle_b)


class InstallTests(SyncCase):
    def test_open_installs_tables_and_meta_idempotently(self):
        store = self.open()
        db = store._connection
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"sync_meta", "sync_ids", "sync_dirty", "sync_shadow", "sync_outbox"} <= names)
        self.assertRegex(meta(db, "device_id"), r"^[0-9a-f]{32}$")
        self.assertTrue(meta(db, "generation"))
        device, generation = meta(db, "device_id"), meta(db, "generation")
        sync_journal.install(db)
        sync_journal.install(db)
        self.assertEqual((meta(db, "device_id"), meta(db, "generation")), (device, generation))
        store.add_manual("기록")
        sync_journal.flush(db)
        self.assertRegex(meta(db, "hlc"), HLC)
        store.close()
        with DesktopStore(self.root / "a.sqlite3", product_profile=True) as again:
            self.assertEqual((meta(again._connection, "device_id"), meta(again._connection, "generation")),
                             (device, generation))


class S01FirstFlush(SyncCase):
    def test_s01_one_upsert_then_nothing(self):
        store = self.open()
        db = store._connection
        task = store.add_manual("회의 자료 준비", "2030-05-01")
        made, records = flush_new(db)
        self.assertEqual(made, 1)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["op"], "upsert")
        self.assertEqual(records[0]["entity"], "task")
        self.assertIn("tasks.title", records[0]["fields"])
        self.assertEqual(records[0]["fields"]["tasks.title"], "회의 자료 준비")
        self.assertRegex(records[0]["hlc"], HLC)
        self.assertEqual(records[0]["gid"], sync_journal.gid_for_task(db, task))
        self.assertRegex(records[0]["gid"], r"^[0-9a-f]{32}$")
        self.assertEqual(sync_journal.task_for_gid(db, records[0]["gid"]), task)
        again, extra = flush_new(db)
        self.assertEqual((again, extra), (0, []))


class S02UnchangedRewrite(SyncCase):
    def test_s02_same_value_rewrite_is_silent_then_only_the_changed_field(self):
        store = self.open()
        db = store._connection
        task = store.add_manual("상세 저장", "2030-05-01")
        sync_journal.flush(db)
        # SQL on purpose: the detail dialog skips an unchanged save, so only a direct INSERT OR REPLACE of the identical
        # row reproduces "same value written again".
        row = dict(db.execute("SELECT * FROM task_plan WHERE task_id=?", (task,)).fetchone())
        columns = ",".join(row)
        db.execute(f"INSERT OR REPLACE INTO task_plan({columns}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
        made, records = flush_new(db)
        self.assertEqual((made, records), (0, []))
        edit(store, task, priority=1)
        made, records = flush_new(db)
        self.assertEqual(made, 1)
        self.assertEqual(set(records[0]["fields"]), {"task_plan.priority"})
        self.assertEqual(records[0]["fields"]["task_plan.priority"], 1)
        self.assertEqual(records[0]["op"], "upsert")


class S03MemoCleared(SyncCase):
    def test_s03_clearing_the_memo_is_a_value_change_not_a_delete(self):
        store = self.open()
        db = store._connection
        task = store.add_manual("메모 업무")
        sync_journal.flush(db)
        memo(store, task, "처음 메모")
        made, records = flush_new(db)
        self.assertEqual(made, 1)
        self.assertEqual(records[0]["fields"]["task_memo.memo"], "처음 메모")
        self.assertIs(records[0]["fields"]["task_memo.@row"], True)
        memo(store, task, "")
        self.assertEqual(db.execute("SELECT count(*) FROM task_memo WHERE task_id=?", (task,)).fetchone()[0], 0)
        made, records = flush_new(db)
        self.assertEqual(made, 1)
        last = outbox(db)[-1]
        self.assertEqual(last["op"], "upsert")
        self.assertIs(last["fields"]["task_memo.@row"], False)
        self.assertIsNone(last["fields"]["task_memo.memo"])
        self.assertIn("task_memo.memo", last["fields"])


class S04FirstUseTable(SyncCase):
    def test_s04_links_table_created_after_install_is_tracked(self):
        from schedule_helper.task_links import save_links

        store = self.open()
        db = store._connection
        self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='task_links'").fetchone(),
                          "precondition: a fresh product database has no task_links table")
        task = store.add_manual("링크 업무")
        self.assertEqual(sync_journal.flush(db), 1)
        with store._write() as write:
            save_links(write, task, [{"url": "https://example.com/a", "label": "자료"}])
        self.assertIsNotNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='task_links'").fetchone())
        made, records = flush_new(db)
        self.assertGreaterEqual(made, 1)
        keys = set().union(*(set(item["fields"]) for item in records))
        self.assertTrue(any(key.startswith("task_links.") for key in keys), keys)
        self.assertIn("task_links.links", keys)
        # and a later change of the new table keeps being recorded
        with store._write() as write:
            save_links(write, task, [{"url": "https://example.com/b", "label": "다른 자료"}])
        made, records = flush_new(db)
        self.assertEqual(made, 1)
        self.assertEqual(set(records[0]["fields"]), {"task_links.links"})


class S05Delete(SyncCase):
    def test_s05_deleting_a_task_records_a_delete_and_keeps_the_id_row(self):
        store = self.open()
        db = store._connection
        task = store.add_manual("지울 업무")
        sync_journal.flush(db)
        gid = sync_journal.gid_for_task(db, task)
        self.assertTrue(gid)
        delete_task(store, task)
        self.assertEqual(raw_tasks(db), [])
        made, records = flush_new(db)
        self.assertEqual(made, 1)
        self.assertEqual((records[0]["op"], records[0]["gid"]), ("delete", gid))
        self.assertEqual(db.execute("SELECT count(*) FROM sync_ids WHERE entity='task' AND local_key=? AND gid=?",
                                    (task, gid)).fetchone()[0], 1)
        self.assertEqual(sync_journal.flush(db), 0)


class S06Transfer(SyncCase):
    def build(self, a):
        from schedule_helper.task_semantics import save_importance
        from schedule_helper.task_links import save_links

        base = a.add_manual("대기 업무", "2030-07-01")
        main = a.add_manual("마감·계획 업무", "2030-05-01")
        shelved = a.add_manual("보관 업무", "2030-06-01")
        PlanningStore(a).set_waiting(base, date(2030, 6, 20), recheck_time="09:00")
        edit(a, main, priority=2, anchor_task=base, lead_days=3, condition="먼저 확인")
        memo(a, main, "본문 메모")
        with a._write() as db:
            save_importance(db, main, 3)
            save_links(db, main, [{"url": "https://example.com/x", "label": "링크"}])
        a.set_setting(f"notification_task:{main}", "0")
        PlanningStore(a).archive_task(shelved)
        return base, main, shelved

    def test_s06_bundle_rebuilds_the_same_state_without_echo(self):
        from schedule_helper.working_database import validate_workspace_snapshot

        a, b = self.open("a"), self.open("b")
        base, main, shelved = self.build(a)
        before = state(a._connection)
        for title in ("대기 업무", "마감·계획 업무", "보관 업무"):
            self.assertIn(title, before)
        self.assertIn("task_archive", before["보관 업무"])
        self.assertIn("task_deadlines", before["마감·계획 업무"])
        self.assertIn("waiting_recheck_times", before["대기 업무"])
        self.assertEqual(before["마감·계획 업무"]["task_plan"][0]["anchor_task"], "anchor:대기 업무")
        bundle = sync_journal.export_bundle(a._connection)
        self.assertEqual(bundle["format"], 1)
        self.assertEqual(bundle["device"], meta(a._connection, "device_id"))
        self.assertEqual(bundle["generation"], meta(a._connection, "generation"))
        self.assertEqual({item["entity"] for item in bundle["changes"]}, {"task"})
        self.assertEqual(len(bundle["changes"]), 3)
        self.assertTrue(all({"seq", "gid", "entity", "op", "fields", "hlc"} <= set(item) for item in bundle["changes"]))
        result = sync_journal.apply_bundle(b._connection, bundle)
        self.assertGreaterEqual(count(result["applied"]), 3)
        self.assertEqual(count(result["conflicts"]), 0)
        self.assertEqual(state(b._connection), before)
        # the anchor points at B's own local id of the same task
        plan = b._connection.execute("SELECT anchor_task FROM task_plan WHERE task_id=?",
                                     (task_by_title(b._connection, "마감·계획 업무"),)).fetchone()
        self.assertEqual(plan[0], task_by_title(b._connection, "대기 업무"))
        for title in before:  # same global id on both sides
            self.assertEqual(sync_journal.gid_for_task(a._connection, task_by_title(a._connection, title)),
                             sync_journal.gid_for_task(b._connection, task_by_title(b._connection, title)))
        validate_workspace_snapshot(b._connection, full=True)
        self.assertEqual(sync_journal.flush(b._connection), 0)
        self.assertEqual(outbox(b._connection), [])


class S07DisjointEdits(SyncCase):
    def test_s07_title_on_one_side_and_memo_on_the_other_both_survive(self):
        a, b, (task,), _ = self.pair()
        gid = sync_journal.gid_for_task(a._connection, task)
        edit(a, task, "새 제목")
        memo(b, sync_journal.task_for_gid(b._connection, gid), "B의 메모")
        applied_b, applied_a, _, _ = self.exchange(a, b)
        self.assertGreaterEqual(count(applied_a["applied"]), 1)
        self.assertGreaterEqual(count(applied_b["applied"]), 1)
        for store in (a, b):
            ident = sync_journal.task_for_gid(store._connection, gid)
            self.assertEqual(title_of(store._connection, ident), "새 제목")
            self.assertEqual(store._connection.execute("SELECT memo FROM task_memo WHERE task_id=?", (ident,)).fetchone()[0],
                             "B의 메모")
        self.assertEqual(state(a._connection), state(b._connection))
        self.assertEqual(sync_journal.flush(a._connection), 0)
        self.assertEqual(sync_journal.flush(b._connection), 0)


class S08LastWriterWins(SyncCase):
    def test_s08_later_hlc_wins_in_any_arrival_order(self):
        a, b, (task,), base = self.pair()
        gid = sync_journal.gid_for_task(a._connection, task)
        edit(a, task, "A의 제목")
        bundle_a = sync_journal.export_bundle(a._connection)
        time.sleep(0.02)  # a real later edit, not a faked clock
        edit(b, sync_journal.task_for_gid(b._connection, gid), "B의 제목")
        bundle_b = sync_journal.export_bundle(b._connection)
        self.assertGreater(bundle_b["changes"][-1]["hlc"], bundle_a["changes"][-1]["hlc"])
        sync_journal.apply_bundle(b._connection, bundle_a)
        sync_journal.apply_bundle(a._connection, bundle_b)
        for store in (a, b):
            self.assertEqual(title_of(store._connection, sync_journal.task_for_gid(store._connection, gid)), "B의 제목")
        # a third device receives the newer bundle first, then the older one again
        c = self.open("c")
        sync_journal.apply_bundle(c._connection, base)
        sync_journal.apply_bundle(c._connection, bundle_b)
        late = sync_journal.apply_bundle(c._connection, bundle_a)
        self.assertEqual(title_of(c._connection, sync_journal.task_for_gid(c._connection, gid)), "B의 제목")
        self.assertGreaterEqual(count(late["skipped"]), 1)
        self.assertEqual(count(late["applied"]), 0)
        # and the other order converges to the same value
        d = self.open("d")
        sync_journal.apply_bundle(d._connection, base)
        sync_journal.apply_bundle(d._connection, bundle_a)
        sync_journal.apply_bundle(d._connection, bundle_b)
        self.assertEqual(title_of(d._connection, sync_journal.task_for_gid(d._connection, gid)), "B의 제목")
        # re-applying the old bundle to the winner keeps the value too
        sync_journal.apply_bundle(b._connection, bundle_a)
        self.assertEqual(title_of(b._connection, sync_journal.task_for_gid(b._connection, gid)), "B의 제목")


class S09DeleteWins(SyncCase):
    def test_s09_delete_beats_a_later_edit_and_the_edit_is_counted_as_conflict(self):
        a, b, (task,), _ = self.pair()
        gid = sync_journal.gid_for_task(a._connection, task)
        delete_task(a, task)
        bundle_a = sync_journal.export_bundle(a._connection)
        time.sleep(0.02)
        edit(b, sync_journal.task_for_gid(b._connection, gid), "삭제된 뒤의 수정")
        bundle_b = sync_journal.export_bundle(b._connection)
        self.assertEqual([item["op"] for item in bundle_a["changes"]], ["delete"])
        result_a = sync_journal.apply_bundle(a._connection, bundle_b)
        result_b = sync_journal.apply_bundle(b._connection, bundle_a)
        self.assertEqual(raw_tasks(a._connection), [])
        self.assertEqual(raw_tasks(b._connection), [])
        self.assertGreaterEqual(count(result_a["conflicts"]), 1)
        self.assertGreaterEqual(count(result_b["applied"]), 1)
        for store in (a, b):
            self.assertEqual(store._connection.execute("SELECT count(*) FROM sync_ids WHERE gid=?", (gid,)).fetchone()[0], 1)
            self.assertEqual(sync_journal.flush(store._connection), 0)


class S10OwnBundle(SyncCase):
    def test_s10_own_bundle_is_ignored(self):
        store = self.open()
        store.add_manual("내 업무", "2030-05-01")
        store.add_manual("내 두번째 업무")
        before = state(store._connection)
        bundle = sync_journal.export_bundle(store._connection)
        self.assertEqual(len(bundle["changes"]), 2)
        result = sync_journal.apply_bundle(store._connection, bundle)
        self.assertEqual(count(result["applied"]), 0)
        self.assertEqual(state(store._connection), before)
        self.assertEqual(sync_journal.flush(store._connection), 0)


class S11WorkspaceReset(SyncCase):
    def test_s11_reset_is_not_blocked_and_every_task_goes_out_as_delete(self):
        from schedule_helper import workspace_reset

        store = self.open()
        db = store._connection
        ids = [store.add_manual(f"초기화 업무 {number}", "2030-05-01") for number in range(3)]
        sync_journal.flush(db)
        sync_journal.acknowledge(db, last_seq(db))
        gids = {sync_journal.gid_for_task(db, ident) for ident in ids}
        self.assertEqual(len(gids), 3)
        review = workspace_reset.examine(db, batch_id=None)
        with store._write() as write:  # a ValueError here is "scope cannot be confirmed" (sync tables missing from _KEEP)
            workspace_reset.clear(write, review, batch_id=None)
        self.assertEqual(raw_tasks(db), [])
        made, records = flush_new(db)
        self.assertEqual(made, 3)
        self.assertEqual({item["op"] for item in records}, {"delete"})
        self.assertEqual({item["gid"] for item in records}, gids)
        self.assertEqual(db.execute("SELECT count(*) FROM sync_ids WHERE entity='task'").fetchone()[0], 3)
        self.assertTrue(meta(db, "device_id"))  # sync bookkeeping survives the reset
        self.assertEqual(sync_journal.flush(db), 0)


class S12Restore(SyncCase):
    def test_s12_applying_a_pending_restore_issues_a_new_generation(self):
        from schedule_helper import working_database

        default = self.root / "tasks.sqlite3"
        backup = self.root / "backup.sqlite3"
        pointer = self.root / "profile.json"
        with DesktopStore(default, product_profile=True) as store:
            store.add_manual("현재 업무")
            before = meta(store._connection, "generation")
        with DesktopStore(backup, product_profile=True) as store:
            store.add_manual("복원 업무", "2028-02-29")
            backup_generation = meta(store._connection, "generation")
        self.assertTrue(before)
        working_database._stage_restore(backup, default, pointer)
        notice = working_database._apply_pending_restore(default, pointer)
        self.assertIn("복원한 업무 파일", notice)
        with closing_connection(default) as raw:  # read before DesktopStore opens it: the restore itself must reissue
            after = meta(raw, "generation")
        self.assertTrue(after)
        self.assertNotEqual(after, before)
        self.assertNotEqual(after, backup_generation)
        with DesktopStore(default, product_profile=True) as restored:
            self.assertEqual(meta(restored._connection, "generation"), after)
            self.assertEqual([task["title"] for task in restored.tasks()], ["복원 업무"])

    def test_mark_replaced_returns_and_stores_a_new_generation(self):
        store = self.open()
        before = meta(store._connection, "generation")
        issued = sync_journal.mark_replaced(store._connection, "restore")
        self.assertEqual(issued, meta(store._connection, "generation"))
        self.assertNotEqual(issued, before)


class closing_connection:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.connection = sqlite3.connect(self.path)
        return self.connection

    def __exit__(self, *_):
        self.connection.close()


class S13Migration(SyncCase):
    # tests/legacy_ai_fixtures.py only builds removed-AI-analysis rows, not old databases; the old-database sources
    # are the C# 0.7.1 fixture file and a database written by the legacy schedule_helper.store.TaskStore.
    def assert_first_flush_exports_everything(self, path):
        with DesktopStore(path, product_profile=True) as store:
            db = store._connection
            ids = raw_tasks(db)
            self.assertTrue(ids)
            made, records = flush_new(db)
            # 1b adds other entities (categories, groups, ...) a migrated file may carry; S13 is about the tasks.
            records = [item for item in records if item["entity"] == "task"]
            self.assertEqual(len(records), len(ids))
            self.assertEqual({item["op"] for item in records}, {"upsert"})
            self.assertEqual({item["gid"] for item in records},
                             {sync_journal.gid_for_task(db, ident) for ident in ids})
            self.assertTrue(all("tasks.title" in item["fields"] for item in records))
            self.assertEqual(sync_journal.flush(db), 0)
        with DesktopStore(path, product_profile=True) as store:  # reopening keeps ids and does not export again
            self.assertEqual(sync_journal.flush(store._connection), 0)

    def test_s13_csharp_071_database(self):
        path = self.root / "csharp.sqlite3"
        path.write_bytes(gzip.decompress(FIXTURE.read_bytes()))
        self.assert_first_flush_exports_everything(path)

    def test_s13_legacy_taskstore_database(self):
        from contextlib import closing
        from schedule_helper.store import TaskStore

        path = self.root / "legacy.sqlite3"
        original = TaskStore(path)
        with closing(original._connection):
            original.add("이전 버전 업무 하나")
            original.add("이전 버전 업무 둘")
        self.assert_first_flush_exports_everything(path)

    def test_s13_rc88_database_without_sync_tables(self):
        path = self.root / "rc88.sqlite3"
        with DesktopStore(path, product_profile=True) as store:
            for number in range(4):
                store.add_manual(f"기존 업무 {number}", "2030-05-01")
            store.set_status(1, "하는 중")
            memo(store, 2, "기존 메모")
        # SQL on purpose: there is no app path that produces a database from before the sync tables existed, so they
        # (and their triggers) are removed from a current-schema file.
        with closing_connection(path) as raw:
            raw.isolation_level = None
            for name, sql in raw.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'").fetchall():
                if sql and "sync_" in sql:
                    raw.execute(f'DROP TRIGGER "{name}"')
            for (name,) in raw.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'sync\\_%' ESCAPE '\\'").fetchall():
                raw.execute(f'DROP TABLE "{name}"')
            self.assertFalse(raw.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'sync\\_%' ESCAPE '\\'").fetchall())
        self.assert_first_flush_exports_everything(path)


class S14Bulk(SyncCase):
    def test_s14_one_statement_over_200_tasks_flushes_200_within_five_seconds(self):
        store = self.open()
        db = store._connection
        ids = [store.add_manual(f"대량 업무 {number}") for number in range(200)]
        self.assertEqual(sync_journal.flush(db), 200)
        sync_journal.acknowledge(db, last_seq(db))
        self.assertEqual(db.execute("SELECT count(*) FROM sync_dirty").fetchone()[0], 0)
        # SQL on purpose: the whole point is one statement touching 200 rows (no app path does that).
        started = time.perf_counter()
        db.execute("UPDATE tasks SET reminder_at='2031-01-01T00:00:00.0000000Z'")
        self.assertEqual(db.execute("SELECT count(*) FROM sync_dirty").fetchone()[0], 200)
        made, records = flush_new(db)
        elapsed = time.perf_counter() - started
        self.assertEqual(made, 200)
        self.assertEqual(len(records), 200)
        self.assertEqual({item["op"] for item in records}, {"upsert"})
        self.assertTrue(all(set(item["fields"]) == {"tasks.reminder_at"} for item in records))
        self.assertLess(elapsed, 5.0)
        self.assertEqual(len({item["gid"] for item in records}), len(ids))


class AckTests(SyncCase):
    def test_acknowledge_removes_up_to_the_number_and_after_seq_filters_export(self):
        store = self.open()
        db = store._connection
        store.add_manual("하나")
        first = sync_journal.export_bundle(db)
        seq = first["changes"][-1]["seq"]
        store.add_manual("둘")
        second = sync_journal.export_bundle(db, after_seq=seq)
        self.assertEqual(len(second["changes"]), 1)
        self.assertGreater(second["changes"][0]["seq"], seq)
        sync_journal.acknowledge(db, seq)
        self.assertEqual([item["seq"] for item in outbox(db)], [second["changes"][0]["seq"]])


if __name__ == "__main__":
    unittest.main()
