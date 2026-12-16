"""Sync phase 1b acceptance (docs/qa/SYNC-PHASE1.md, section "1b", scenarios B1-B6, B9 recording, B10, B11 and the
entity/field naming rules) on disposable databases.

Written from the specification alone (without reading the 1b implementation). B7/B8 (alert plan computation) are covered
elsewhere. Operations go through application paths: DesktopStore / workspace_metadata (categories, groups, settings),
AcademicEvents + create_preparation_task (academic events and anchors), PlanningStore (repeat rules, occurrences, habits),
alert_inbox.add, workspace_reset. Plain SQL is used only where a comment says why.

Assumed general API (see the report): sync_journal.gid_for(db, entity, local_key), sync_journal.local_for(db, entity, gid),
sync_journal.flush(db, now_utc=aware_datetime). Field names may be given as "table.column" or as the bare column; the
helper `pick` accepts either for entities whose spec lists bare column names.
"""

import json
import re
import tempfile
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from schedule_helper import alert_inbox, sync_journal
from schedule_helper.academic_events import AcademicEvents, create_preparation_task
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import save_details
from schedule_helper.planning import KST, PlanningStore, today
from schedule_helper.recurrence_schedule import RecurrenceRule

GID = re.compile(r"^[0-9a-f]{32}$")
ENTITIES = {"task", "category", "group", "academic", "repeat", "habit", "alert", "setting", "alert_plan"}
NOW = datetime(2030, 4, 28, 0, 0, tzinfo=timezone.utc)  # fixed flush clock for the alert plan


def count(value):
    return len(value) if isinstance(value, (list, tuple, set, dict)) else int(value)


def fields_of(raw):
    return json.loads(raw) if isinstance(raw, (str, bytes)) else dict(raw)


def outbox(db, after=0):
    return [dict(seq=row[0], gid=row[1], entity=row[2], op=row[3], fields=fields_of(row[4]), hlc=row[5])
            for row in db.execute("SELECT seq,gid,entity,op,fields,hlc FROM sync_outbox WHERE seq>? ORDER BY seq", (after,))]


def last_seq(db):
    return db.execute("SELECT COALESCE(MAX(seq),0) FROM sync_outbox").fetchone()[0]


def flush_new(db, **kwargs):
    before = last_seq(db)
    made = sync_journal.flush(db, **kwargs)
    return made, outbox(db, before)


def of(records, entity):
    return [item for item in records if item["entity"] == entity]


def pick(fields, name):
    """The value of a field given as `table.name` or bare `name`; exactly one must exist."""
    found = [key for key in fields if key == name or key.endswith("." + name)]
    assert len(found) == 1, f"field {name!r} in {sorted(fields)}"
    return fields[found[0]]


def has(fields, name):
    return any(key == name or key.endswith("." + name) for key in fields)


def rows(value):
    """A bundled list field: a JSON string or an already decoded list."""
    return json.loads(value) if isinstance(value, (str, bytes)) else value


def sql(db, query, args=()):
    return db.execute(query, args).fetchall()


class SyncCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def open(self, name="a"):
        store = DesktopStore(self.root / f"{name}.sqlite3", product_profile=True)
        self.addCleanup(store.close)
        return store

    def ship(self, a, b, after=0):
        """A's pending changes into B; returns (apply result, bundle)."""
        bundle = sync_journal.export_bundle(a._connection, after)
        return sync_journal.apply_bundle(b._connection, bundle), bundle

    def settle(self, a, b):
        """Ship everything, then clear both outboxes (B's flush after the apply must be empty by itself)."""
        result, bundle = self.ship(a, b)
        sync_journal.acknowledge(a._connection, last_seq(a._connection))
        self.assertEqual(sync_journal.flush(b._connection), 0, "echo after apply")
        return result, bundle

    def gid(self, store, entity, key):
        return sync_journal.gid_for(store._connection, entity, key)

    def local(self, store, entity, gid):
        return sync_journal.local_for(store._connection, entity, gid)

    def b_task(self, a, b, task):
        """B's local id of A's task."""
        return self.local(b, "task", self.gid(a, "task", task))

    def make_completed(self, store, offsets=(3, 10, 17), title="실제 처리 기록"):
        """The existing habit test's way: three dated completions a week apart (UPDATE: no app path stamps a past date)."""
        ids = []
        for offset in offsets:
            task = store.add_manual(title)
            done = datetime.combine(today() - timedelta(days=offset), time(12), KST).astimezone(timezone.utc)
            with store._write() as db:
                db.execute("UPDATE tasks SET completed_at=? WHERE id=?", (done.isoformat(), task))
            ids.append(task)
        return ids

    def make_habit(self, store):
        store.set_setting("completion_learning", "1")
        planner = PlanningStore(store)
        done = self.make_completed(store)
        self.assertEqual(planner.refresh_habits(), 1)
        habit = planner.list_habits()[0]
        first = datetime.combine(today() + timedelta(days=1), time(9))
        self.assertTrue(planner.resolve_habit(habit["id"], first))
        occurrence = sql(store._connection, "SELECT proposal_id,task_id FROM habit_reminder_occurrences")
        self.assertEqual(len(occurrence), 1, "precondition: activating made one reminder occurrence task")
        return habit["id"], occurrence[0][1], done

    def make_repeat(self, store):
        planner = PlanningStore(store)
        rule_id = planner.add_repeat("주간 점검", RecurrenceRule(today() - timedelta(days=14), "weekly"))
        occurrences = sql(store._connection, "SELECT rule_id,occurrence_date,task_id FROM recurrence_occurrences")
        self.assertGreaterEqual(len(occurrences), 2, "precondition: occurrence tasks were generated")
        return rule_id, occurrences

    def make_academic(self, store):
        service = AcademicEvents(store)
        service.add_many([{"title": "중간고사", "start": "2030-04-19", "end": "2030-04-23", "kind": "성적·시험"}],
                         skip_holidays=False)
        event = next(item["id"] for item in service.events() if item["title"] == "중간고사")
        task = create_preparation_task(store, event, title="시험지 준비", days=3)
        self.assertEqual(sql(store._connection, "SELECT event_id FROM task_academic_anchors WHERE task_id=?", (task,))[0][0], event)
        return event, task


class B1Categories(SyncCase):
    def test_b1_categories_and_the_task_assignment_reach_b(self):
        a, b = self.open("a"), self.open("b")
        first = a.save_category("연구", "#112233", sort_order=5)
        second = a.save_category("행정", "#445566", sort_order=7)
        task = a.add_manual("분류된 업무", "2030-05-01")
        a.assign_category(task, first)
        result, bundle = self.ship(a, b)
        self.assertGreaterEqual(count(result["applied"]), 3)
        self.assertEqual(len(of(bundle["changes"], "category")), 2 + len([c for c in a.categories() if c["id"] not in (first, second)]))
        mine = {row["name"]: row for row in b.categories()}
        for source in (first, second):
            original = next(item for item in a.categories() if item["id"] == source)
            copy = mine[original["name"]]
            self.assertEqual((copy["color"], copy["sort_order"], copy["show_calendar"], copy["show_board"], copy["archived"]),
                             (original["color"], original["sort_order"], original["show_calendar"], original["show_board"],
                              original["archived"]))
            self.assertEqual(self.local(b, "category", self.gid(a, "category", source)), copy["id"])
        linked = sql(b._connection, "SELECT category_id FROM work_category_tasks WHERE task_id=?", (self.b_task(a, b, task),))
        self.assertEqual([row[0] for row in linked], [mine["연구"]["id"]])
        sync_journal.acknowledge(a._connection, last_seq(a._connection))
        self.assertEqual(sync_journal.flush(b._connection), 0)

    def test_b1_category_fields_are_a_single_value_change_when_one_column_moves(self):
        a = self.open()
        category = a.save_category("연구", "#112233", sort_order=5)
        sync_journal.flush(a._connection)
        before = last_seq(a._connection)
        a.save_category("연구", "#ABCDEF", category_id=category)
        made, records = flush_new(a._connection)
        self.assertEqual(made, 1)
        self.assertEqual((records[0]["entity"], records[0]["op"]), ("category", "upsert"))
        self.assertEqual(records[0]["gid"], self.gid(a, "category", category))
        self.assertEqual(len(records[0]["fields"]), 1)
        self.assertEqual(pick(records[0]["fields"], "color"), "#ABCDEF")
        self.assertGreater(last_seq(a._connection), before)


class B2AcademicAnchors(SyncCase):
    def test_b2_event_anchor_and_a_rename_that_keeps_the_gid(self):
        a, b = self.open("a"), self.open("b")
        event, task = self.make_academic(a)
        result, bundle = self.settle(a, b)
        self.assertGreaterEqual(count(result["applied"]), 2)
        self.assertEqual(count(result["skipped"]), 0)
        db = b._connection
        copy = self.local(b, "academic", self.gid(a, "academic", event))
        self.assertIsNotNone(copy)
        self.assertEqual(sql(db, "SELECT name,day,kind FROM academic_event_ids i JOIN academic_events e USING(name,day) "
                                 "WHERE i.id=?", (copy,))[0][:2], ("중간고사", "2030-04-19"))
        anchor = sql(db, "SELECT event_id FROM task_academic_anchors WHERE task_id=?", (self.b_task(a, b, task),))
        self.assertEqual([row[0] for row in anchor], [copy])
        # the anchor travels as the event's gid, not as A's integer id
        anchors = [item for item in of(bundle["changes"], "task") if has(item["fields"], "task_academic_anchors.event_id")]
        self.assertEqual(len(anchors), 1)
        self.assertEqual(pick(anchors[0]["fields"], "task_academic_anchors.event_id"), self.gid(a, "academic", event))
        # rename: same gid, one record, only the name changes on B
        AcademicEvents(a).update(event, title="중간평가")
        made, records = flush_new(a._connection)
        academic = of(records, "academic")
        self.assertEqual(len(academic), 1)
        self.assertEqual(academic[0]["gid"], self.gid(a, "academic", event))
        self.assertNotEqual(academic[0]["op"], "delete")
        self.assertEqual(pick(academic[0]["fields"], "name"), "중간평가")
        self.ship(a, b, after=0)
        self.assertEqual(self.local(b, "academic", academic[0]["gid"]), copy, "same local row on B")
        names = sql(db, "SELECT e.name,e.day,e.kind FROM academic_event_ids i JOIN academic_events e ON e.name=i.name AND e.day=i.day "
                        "WHERE i.id=?", (copy,))
        self.assertEqual(names[0][:2], ("중간평가", "2030-04-19"))
        self.assertEqual(sql(db, "SELECT count(*) FROM academic_events")[0][0], 1)
        self.assertEqual(sql(db, "SELECT event_id FROM task_academic_anchors")[0][0], copy)


class B3Repeat(SyncCase):
    def test_b3_rule_schedule_and_occurrences_arrive_linked(self):
        a, b = self.open("a"), self.open("b")
        rule, occurrences = self.make_repeat(a)
        result, bundle = self.settle(a, b)
        self.assertEqual(count(result["skipped"]), 0)
        copy = self.local(b, "repeat", self.gid(a, "repeat", rule))
        self.assertIsNotNone(copy)
        da, db = a._connection, b._connection
        self.assertEqual(sql(db, "SELECT title,first_date,interval_days,is_active FROM recurrence_rules WHERE id=?", (copy,)),
                         sql(da, "SELECT title,first_date,interval_days,is_active FROM recurrence_rules WHERE id=?", (rule,)))
        self.assertEqual(sql(db, "SELECT schedule FROM recurrence_schedules WHERE rule_id=?", (copy,)),
                         sql(da, "SELECT schedule FROM recurrence_schedules WHERE rule_id=?", (rule,)))
        got = {row[0]: row[1] for row in sql(db, "SELECT occurrence_date,task_id FROM recurrence_occurrences WHERE rule_id=?", (copy,))}
        self.assertEqual(set(got), {row[1] for row in occurrences})
        for _, day, task in occurrences:
            self.assertEqual(got[day], self.b_task(a, b, task), f"occurrence {day} points at the matching B task")
        slots_a = sql(da, "SELECT count(*) FROM recurrence_slots WHERE rule_id=? AND task_id IS NOT NULL", (rule,))[0][0]
        self.assertEqual(sql(db, "SELECT count(*) FROM recurrence_slots WHERE rule_id=? AND task_id IS NOT NULL", (copy,))[0][0], slots_a)
        self.assertEqual(sql(db, "PRAGMA foreign_key_check"), [])
        # the bundle form: one entity record, with the bundled lists referencing tasks by gid
        record = of(bundle["changes"], "repeat")
        self.assertEqual(len(record), 1)
        carried = rows(pick(record[0]["fields"], "occurrences"))
        self.assertEqual(len(carried), len(occurrences))
        task_gids = {self.gid(a, "task", row[2]) for row in occurrences}
        self.assertEqual({row["task_id"] for row in carried}, task_gids)

    def test_b3_unchanged_repeat_is_silent_and_a_rule_edit_is_one_record(self):
        a = self.open()
        rule, _ = self.make_repeat(a)
        sync_journal.flush(a._connection)
        self.assertEqual(sync_journal.flush(a._connection), 0)
        planner = PlanningStore(a)
        current = sql(a._connection, "SELECT revision FROM recurrence_schedules WHERE rule_id=?", (rule,))[0][0]
        first = date.fromisoformat(sql(a._connection, "SELECT first_date FROM recurrence_rules WHERE id=?", (rule,))[0][0])
        self.assertTrue(planner.update_repeat(rule, current, "주간 점검(개정)", RecurrenceRule(first, "weekly")))
        _, records = flush_new(a._connection)
        mine = [item for item in of(records, "repeat") if item["gid"] == self.gid(a, "repeat", rule)]
        self.assertEqual(len(mine), 1)
        self.assertEqual(pick(mine[0]["fields"], "title"), "주간 점검(개정)")


class B4Habit(SyncCase):
    def test_b4_active_habit_and_its_reminder_occurrence_arrive_linked(self):
        a, b = self.open("a"), self.open("b")
        habit, reminder, done = self.make_habit(a)
        result, bundle = self.settle(a, b)
        self.assertEqual(count(result["skipped"]), 0)
        copy = self.local(b, "habit", self.gid(a, "habit", habit))
        self.assertIsNotNone(copy)
        da, db = a._connection, b._connection
        self.assertEqual(sql(db, "SELECT title,category,interval_days,state,first_local FROM habit_proposals WHERE id=?", (copy,)),
                         sql(da, "SELECT title,category,interval_days,state,first_local FROM habit_proposals WHERE id=?", (habit,)))
        occurrence = sql(db, "SELECT local_day,task_id FROM habit_reminder_occurrences WHERE proposal_id=?", (copy,))
        self.assertEqual(len(occurrence), 1)
        self.assertEqual(occurrence[0][1], self.b_task(a, b, reminder))
        self.assertEqual(sql(da, "SELECT local_day FROM habit_reminder_occurrences")[0][0], occurrence[0][0])
        evidence = sql(db, "SELECT task_id FROM habit_evidence WHERE proposal_id=? ORDER BY task_id", (copy,))
        self.assertEqual(sorted(row[0] for row in evidence), sorted(self.b_task(a, b, task) for task in done))
        record = of(bundle["changes"], "habit")
        self.assertEqual(len(record), 1)
        self.assertEqual(len(rows(pick(record[0]["fields"], "reminder_occurrences"))), 1)
        self.assertEqual(len(rows(pick(record[0]["fields"], "evidence"))), 3)
        self.assertEqual(sql(db, "PRAGMA foreign_key_check"), [])


class B5Settings(SyncCase):
    def test_b5_only_allow_listed_keys_become_setting_records(self):
        a = self.open()
        db = a._connection
        sync_journal.flush(db)
        sync_journal.acknowledge(db, last_seq(db))
        a.set_setting("work_end", "18:30")
        a.set_setting("notification_quiet_hours", "22:00/07:00")
        a.set_setting("workday_override:2030-05-06", "holiday")
        a.set_setting("chat_session", "abc")  # not allow-listed: PC only
        a.set_setting("window_geometry", "1,2,3,4")  # not allow-listed
        made, records = flush_new(db)
        settings = of(records, "setting")
        keys = {self.local(a, "setting", item["gid"]) for item in settings}
        self.assertEqual(keys, {"work_end", "notification_quiet_hours", "workday_override:2030-05-06"})
        for item in settings:
            self.assertEqual(item["op"], "upsert")
            self.assertEqual(set(item["fields"]), {k for k in item["fields"] if k == "value" or k.endswith(".value")})
        by_key = {self.local(a, "setting", item["gid"]): pick(item["fields"], "value") for item in settings}
        self.assertEqual(by_key["work_end"], "18:30")
        self.assertEqual(by_key["notification_quiet_hours"], "22:00/07:00")
        self.assertEqual(len(settings), 3)
        self.assertEqual(sql(db, "SELECT count(*) FROM sync_ids WHERE entity='setting' AND local_key IN "
                                 "('chat_session','window_geometry')")[0][0], 0)
        self.assertEqual(sync_journal.flush(db), 0)

    def test_b5_per_task_notification_stays_a_task_field_and_a_value_change_is_one_record(self):
        a = self.open()
        db = a._connection
        task = a.add_manual("알림 업무", "2030-05-01")
        sync_journal.flush(db)
        a.set_setting(f"notification_task:{task}", "0")
        made, records = flush_new(db)
        self.assertEqual(of(records, "setting"), [])
        self.assertEqual([item["entity"] for item in records], ["task"])
        self.assertIn("settings.notification_task", records[0]["fields"])
        a.set_setting("work_end", "17:00")
        sync_journal.flush(db)
        a.set_setting("work_end", "18:00")
        made, records = flush_new(db)
        self.assertEqual((made, len(of(records, "setting"))), (1, 1))
        self.assertEqual(pick(records[0]["fields"], "value"), "18:00")
        a.set_setting("work_end", "18:00")  # rewriting the same value
        self.assertEqual(sync_journal.flush(db), 0)

    def test_b5_allow_listed_settings_arrive_on_b(self):
        a, b = self.open("a"), self.open("b")
        a.set_setting("work_end", "18:30")
        a.set_setting("chat_session", "abc")
        self.settle(a, b)
        self.assertEqual(b.get_setting("work_end"), "18:30")
        self.assertIsNone(b.get_setting("chat_session"))


class B6AlertInbox(SyncCase):
    def test_b6_inbox_row_flushes_once_and_arrives_linked(self):
        a, b = self.open("a"), self.open("b")
        task = a.add_manual("알림 대상", "2030-05-01")
        sync_journal.flush(a._connection)  # not acknowledged: the task travels in the same bundle as the alert
        with a._write() as db:
            alert_inbox.add(db, task, "마감 초과", "알림 대상", "어제 마감", "2030-04-30T08:00:00Z", "missed")
        made, records = flush_new(a._connection)
        alerts = of(records, "alert")
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["op"], "upsert")
        self.assertEqual(pick(alerts[0]["fields"], "task_id"), self.gid(a, "task", task), "reference travels as a gid")
        self.assertEqual(pick(alerts[0]["fields"], "kind"), "마감 초과")
        self.assertEqual(sync_journal.flush(a._connection), 0)
        # ship everything (the task first appears in the same bundle: references resolve at the end)
        result, _ = self.ship(a, b)
        self.assertEqual(count(result["skipped"]), 0)
        copy = self.local(b, "alert", alerts[0]["gid"])
        row = sql(b._connection, "SELECT task_id,kind,title,detail,intended_utc,state,source FROM alert_inbox WHERE id=?", (copy,))
        self.assertEqual(row[0][0], self.b_task(a, b, task))
        self.assertEqual(row[0][1:], ("마감 초과", "알림 대상", "어제 마감", "2030-04-30T08:00:00Z", "new", "missed"))
        self.assertEqual(sync_journal.flush(b._connection), 0)

    def test_b6_state_change_is_one_alert_record(self):
        a = self.open()
        task = a.add_manual("알림 대상", "2030-05-01")
        with a._write() as db:
            alert_inbox.add(db, task, "마감 초과", "알림 대상", "", "2030-04-30T08:00:00Z", "missed")
        sync_journal.flush(a._connection)
        row = sql(a._connection, "SELECT id FROM alert_inbox")[0][0]
        with a._write() as db:
            alert_inbox.set_state(db, [row], "seen")
        made, records = flush_new(a._connection)
        self.assertEqual((made, len(of(records, "alert"))), (1, 1))
        self.assertEqual(pick(records[0]["fields"], "state"), "seen")


class B9AlertPlanRecording(SyncCase):
    def timed_task(self, store, title="내일 마감", due="2030-04-29"):
        return store.add_manual(title, due, due_time="17:00")

    def test_b9_no_change_between_flushes_means_no_alert_plan_record(self):
        a = self.open()
        self.timed_task(a)
        first, records = flush_new(a._connection, now_utc=NOW)
        plan = of(records, "alert_plan")
        self.assertEqual(len(plan), 1, "the first flush records the (non-empty) plan once")
        self.assertRegex(plan[0]["gid"], GID)
        self.assertEqual(plan[0]["op"], "upsert")
        items = rows(pick(plan[0]["fields"], "items"))
        self.assertTrue(items)
        self.assertEqual(sync_journal.flush(a._connection, now_utc=NOW), 0)
        self.assertEqual(sync_journal.flush(a._connection, now_utc=NOW), 0)

    def test_b9_changed_deadline_records_exactly_one_alert_plan(self):
        a = self.open()
        task = self.timed_task(a)
        sync_journal.flush(a._connection, now_utc=NOW)
        original = next(item for item in a.tasks() if item["id"] == task)
        row = dict(a._connection.execute("SELECT * FROM task_plan WHERE task_id=?", (task,)).fetchone())
        details = {key: row[key] for key in ("condition", "completion_check", "priority", "lead_days", "internal_due",
                                              "due_time", "anchor_task", "anchor_event")}
        save_details(a, original, original["title"], "2030-05-02", details, original["category"],
                     reminder=original["reminder_utc"])
        made, records = flush_new(a._connection, now_utc=NOW)
        self.assertEqual(len(of(records, "alert_plan")), 1)
        plan = of(records, "alert_plan")[0]
        gid_task = self.gid(a, "task", task)
        self.assertTrue(all(item["task_id"] == gid_task for item in rows(pick(plan["fields"], "items"))),
                        "plan items reference tasks by gid")
        self.assertEqual(sync_journal.flush(a._connection, now_utc=NOW), 0)

    def test_b9_only_the_passing_of_time_records_nothing(self):
        a = self.open()
        self.timed_task(a)
        sync_journal.flush(a._connection, now_utc=NOW)
        # a minute later nothing has become due, so no item is added or changed (past items would only drop out)
        self.assertEqual(sync_journal.flush(a._connection, now_utc=NOW + timedelta(minutes=1)), 0)


class B10CategoryDelete(SyncCase):
    def test_b10_deleting_an_unused_category_deletes_it_on_b(self):
        a, b = self.open("a"), self.open("b")
        keep = a.save_category("남길 구분")
        drop = a.save_category("지울 구분")
        self.settle(a, b)
        gid = self.gid(a, "category", drop)
        self.assertIsNotNone(self.local(b, "category", gid))
        self.assertTrue(a.delete_category(drop))
        made, records = flush_new(a._connection)
        mine = of(records, "category")
        self.assertEqual([(item["gid"], item["op"]) for item in mine], [(gid, "delete")])
        self.assertEqual(sql(a._connection, "SELECT count(*) FROM sync_ids WHERE entity='category' AND gid=?", (gid,))[0][0], 1)
        result, _ = self.ship(a, b, after=last_seq(a._connection) - len(records))
        self.assertEqual(count(result["conflicts"]), 0)
        self.assertEqual([row["name"] for row in b.categories() if row["name"] == "지울 구분"], [])
        self.assertTrue(any(row["name"] == "남길 구분" for row in b.categories()))
        self.assertIsNotNone(self.local(b, "category", self.gid(a, "category", keep)))

    def test_b10_b_still_using_the_category_keeps_it_and_counts_a_conflict(self):
        a, b = self.open("a"), self.open("b")
        drop = a.save_category("지울 구분")
        task = a.add_manual("공용 업무", "2030-05-01")
        self.settle(a, b)
        mine = self.local(b, "category", self.gid(a, "category", drop))
        b.assign_category(self.b_task(a, b, task), mine)  # B starts using it before A's deletion arrives
        sync_journal.flush(b._connection)
        sync_journal.acknowledge(b._connection, last_seq(b._connection))
        self.assertTrue(a.delete_category(drop))
        result, _ = self.ship(a, b)
        self.assertGreaterEqual(count(result["conflicts"]), 1)
        self.assertIn("지울 구분", [row["name"] for row in b.categories()])
        self.assertEqual(sql(b._connection, "PRAGMA foreign_key_check"), [])


class GroupAndNaming(SyncCase):
    def make_group(self, store, task):
        from schedule_helper.workspace_metadata import attach_work_group

        source = store.create_source("묶음 원문")
        with store._write() as db:
            return attach_work_group(db, source, task)

    def test_group_title_and_membership_travel_with_gids(self):
        a, b = self.open("a"), self.open("b")
        task = a.add_manual("묶음 업무", "2030-05-01")
        group = self.make_group(a, task)
        _, bundle = self.settle(a, b)
        record = of(bundle["changes"], "group")
        self.assertEqual(len(record), 1)
        self.assertEqual(record[0]["gid"], self.gid(a, "group", group))
        carried = [item for item in of(bundle["changes"], "task") if has(item["fields"], "task_work_groups.group_id")]
        self.assertEqual(pick(carried[0]["fields"], "task_work_groups.group_id"), record[0]["gid"])
        copy = self.local(b, "group", record[0]["gid"])
        self.assertEqual(sql(b._connection, "SELECT title FROM work_groups WHERE id=?", (copy,))[0][0],
                         sql(a._connection, "SELECT title FROM work_groups WHERE id=?", (group,))[0][0])
        self.assertEqual(sql(b._connection, "SELECT group_id FROM task_work_groups WHERE task_id=?", (self.b_task(a, b, task),))[0][0], copy)

    def test_entity_names_gids_and_reference_fields_follow_the_rules(self):
        a, b = self.open("a"), self.open("b")
        category = a.save_category("연구")
        task = a.add_manual("분류 업무", "2030-05-01")
        a.assign_category(task, category)
        group = self.make_group(a, task)
        event, prep = self.make_academic(a)
        rule, occurrences = self.make_repeat(a)
        habit, reminder, _ = self.make_habit(a)
        a.set_setting("work_end", "18:00")
        with a._write() as db:
            alert_inbox.add(db, task, "마감 초과", "분류 업무", "", "2030-04-30T08:00:00Z", "missed")
        made, records = flush_new(a._connection, now_utc=NOW)
        seen = {item["entity"] for item in records}
        self.assertLessEqual(seen, ENTITIES, "only the specified entity names appear")
        self.assertTrue({"task", "category", "group", "academic", "repeat", "habit", "alert", "setting"} <= seen, seen)
        self.assertEqual(made, len(records))
        self.assertEqual(len({item["gid"] for item in records}), len(records), "one record per gid at the first flush")
        for item in records:
            self.assertRegex(item["gid"], GID)
        expected = {"category": category, "group": group, "academic": event, "repeat": rule, "habit": habit}
        for entity, key in expected.items():
            self.assertIn(self.gid(a, entity, key), {item["gid"] for item in of(records, entity)})
            self.assertEqual(self.local(a, entity, self.gid(a, entity, key)), key, f"{entity} gid <-> local key round trip")
        self.assertEqual(self.local(a, "task", self.gid(a, "task", task)), task)
        # references are gids of the right entity, never integers
        by_gid = {item["gid"]: item for item in records}
        mine = by_gid[self.gid(a, "task", task)]["fields"]
        self.assertEqual(pick(mine, "work_category_tasks.category_id"), self.gid(a, "category", category))
        self.assertEqual(pick(mine, "task_work_groups.group_id"), self.gid(a, "group", group))
        anchor = by_gid[self.gid(a, "task", prep)]["fields"]
        self.assertEqual(pick(anchor, "task_academic_anchors.event_id"), self.gid(a, "academic", event))
        alert = of(records, "alert")[0]
        self.assertEqual(pick(alert["fields"], "task_id"), self.gid(a, "task", task))
        for item in of(records, "repeat") + of(records, "habit"):
            for name in ("occurrences", "reminder_occurrences", "evidence"):
                if has(item["fields"], name):
                    for entry in rows(pick(item["fields"], name)):
                        self.assertRegex(str(entry["task_id"]), GID)
        # sync bookkeeping and PC-only tables never appear as fields
        for item in records:
            for key in item["fields"]:
                self.assertFalse(key.startswith(("sync_", "recurrence_schedule_history", "academic_impact_reviews",
                                                 "annual_decisions", "command_", "ai_registration")), key)
        # the whole thing reaches an empty B, and B has nothing to send back
        result, _ = self.ship(a, b)
        self.assertEqual(count(result["skipped"]), 0)
        self.assertEqual(sync_journal.flush(b._connection), 0)
        self.assertEqual(sql(b._connection, "PRAGMA foreign_key_check"), [])
        self.assertEqual(b.get_setting("work_end"), "18:00")


class B11Reset(SyncCase):
    LOCAL = {"category": "work_categories", "group": "work_groups", "academic": "academic_event_ids",
             "repeat": "recurrence_rules", "habit": "habit_proposals", "alert": "alert_inbox"}

    def test_b11_reset_is_not_blocked_and_what_it_removed_goes_out_as_delete(self):
        from schedule_helper import workspace_reset

        a = self.open()
        db = a._connection
        category = a.save_category("연구")
        task = a.add_manual("분류 업무", "2030-05-01")
        a.assign_category(task, category)
        self.make_academic(a)
        self.make_repeat(a)
        self.make_habit(a)
        a.set_setting("work_end", "18:00")
        with a._write() as write:
            alert_inbox.add(write, task, "마감 초과", "분류 업무", "", "2030-04-30T08:00:00Z", "missed")
        sync_journal.flush(db, now_utc=NOW)
        sync_journal.acknowledge(db, last_seq(db))
        task_gids = {self.gid(a, "task", row[0]) for row in sql(db, "SELECT id FROM tasks")}
        self.assertGreaterEqual(len(task_gids), 6)
        before = {entity: {row[0] for row in sql(db, f"SELECT id FROM {table}")} for entity, table in self.LOCAL.items()}
        gids = {entity: {self.gid(a, entity, key) for key in keys} for entity, keys in before.items()}
        review = workspace_reset.examine(db, batch_id=None)
        with a._write() as write:  # ValueError here means a sync table is missing from the reset's keep list
            workspace_reset.clear(write, review, batch_id=None)
        self.assertEqual(sql(db, "SELECT count(*) FROM tasks")[0][0], 0)
        made, records = flush_new(db, now_utc=NOW)
        deletes = {entity: {item["gid"] for item in of(records, entity) if item["op"] == "delete"} for entity in ENTITIES}
        self.assertEqual(deletes["task"], task_gids)
        for entity, table in self.LOCAL.items():
            remaining = {row[0] for row in sql(db, f"SELECT id FROM {table}")}
            gone = {gid for gid in gids[entity] if self.local(a, entity, gid) not in remaining}
            kept = gids[entity] - gone
            self.assertEqual(deletes[entity], gone, f"{entity}: exactly the rows the reset removed are deleted")
            self.assertFalse(kept & deletes[entity])
        self.assertTrue(deletes["academic"] and deletes["repeat"] and deletes["habit"] and deletes["alert"],
                        "event, repeat, habit and alert rows are reset data")
        self.assertEqual(deletes["setting"], set(), "kept settings are not deleted")
        self.assertEqual(a.get_setting("work_end"), "18:00")
        self.assertEqual([item["op"] for item in of(records, "task")], ["delete"] * len(task_gids))
        self.assertEqual(sync_journal.flush(db, now_utc=NOW), 0)
        self.assertEqual(sql(db, "SELECT count(*) FROM sync_ids WHERE entity='task'")[0][0], len(task_gids))


if __name__ == "__main__":
    unittest.main()
