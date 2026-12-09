"""P1 of docs/design/ACADEMIC-EVENTS.md: academic events (학사 일정) storage, migration, rules, undo, backup and reset."""
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper import agent_notice, academic_events as ae
from schedule_helper.academic_events import AcademicEvents
from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.mcp_server import McpServer
from schedule_helper.planning import PlanningStore
from schedule_helper.working_database import validate_workspace_snapshot

NEW_COLUMNS = {"end_day", "kind", "source_url", "memo", "origin", "edited", "created_utc"}


def make_old_database(path, rows=(("개강", "2027-03-02"),)):
    """A workspace file the way 0.8.x / RC65 wrote it: academic_events has only name and day."""
    DesktopStore(path, product_profile=True).close()
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("DROP TABLE academic_event_ids")
        db.execute("DROP TABLE academic_events")
        db.execute("CREATE TABLE academic_events(name TEXT NOT NULL,day TEXT NOT NULL,PRIMARY KEY(name,day))")
        db.executemany("INSERT INTO academic_events VALUES (?,?)", rows)
        db.execute("""CREATE TABLE academic_event_ids(
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, day TEXT NOT NULL, UNIQUE(name,day),
            FOREIGN KEY(name,day) REFERENCES academic_events(name,day) ON UPDATE CASCADE ON DELETE CASCADE)""")
        db.execute("INSERT INTO academic_event_ids(name,day) SELECT name,day FROM academic_events")
        db.commit()


class Base(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "work.sqlite3"
        self.store = DesktopStore(self.path, product_profile=True)
        self.addCleanup(self.store.close)
        self.events = AcademicEvents(self.store)
        self.server = McpServer(self.path, today=lambda: date(2026, 12, 10), notify=lambda: None)

    def agent_add(self, *items, **options):
        before = self.server._last_transaction(self.store)
        result = self.events.add_many(list(items), actor="agent", **options)
        self.server._commit_batch(self.store, before, "AI 앱: 학사 일정 등록")
        return result

    def undo_last_batch(self):
        batch = self.store._connection.execute("SELECT MAX(id) FROM command_batches WHERE state='applied'").fetchone()[0]
        return CommandService(self.store).undo(batch)

    def rows(self):
        return [(row["name"], row["day"], row["end_day"], row["kind"]) for row in
                self.store._connection.execute("SELECT * FROM academic_events ORDER BY day,name")]


class MigrationTests(Base):
    def test_ac01_old_database_gets_columns_once_after_a_snapshot(self):
        self.store.close()
        old = self.root / "old.sqlite3"
        make_old_database(old, [("개강", "2027-03-02"), ("종강", "2027-06-18")])
        store = DesktopStore(old, product_profile=True)
        self.addCleanup(store.close)
        backup = store.migration_backup
        self.assertIsNotNone(backup)
        self.assertTrue(Path(backup).exists())
        with closing(sqlite3.connect(backup)) as copy:  # the snapshot is the file as it was: no new columns yet
            self.assertEqual([c[1] for c in copy.execute("PRAGMA table_info(academic_events)")], ["name", "day"])
        columns = {c[1] for c in store._connection.execute("PRAGMA table_info(academic_events)")}
        self.assertTrue(NEW_COLUMNS <= columns)
        rows = [dict(r) for r in store._connection.execute("SELECT * FROM academic_events ORDER BY day")]
        self.assertEqual([(r["name"], r["day"], r["end_day"], r["kind"], r["origin"], r["edited"], r["memo"]) for r in rows],
                         [("개강", "2027-03-02", None, "기타", "manual", 0, ""), ("종강", "2027-06-18", None, "기타", "manual", 0, "")])
        store.close()
        snapshots = sorted(old.parent.glob("old.pre-python-migration-*"))
        again = DesktopStore(old, product_profile=True)  # idempotent: nothing to migrate, no second snapshot
        self.addCleanup(again.close)
        self.assertIsNone(again.migration_backup)
        self.assertEqual(sorted(old.parent.glob("old.pre-python-migration-*")), snapshots)
        self.assertEqual(AcademicEvents(again).count(), 2)

    def test_ac02_numbers_survive_and_old_app_writes_still_work(self):
        self.store.close()
        old = self.root / "old.sqlite3"
        make_old_database(old)
        with closing(DesktopStore(old, product_profile=True)) as store:
            ids = {row["title"]: row["id"] for row in AcademicEvents(store).events()}
        with closing(sqlite3.connect(old)) as db:  # what an older app does: write only name and day
            db.execute("INSERT OR IGNORE INTO academic_events(name,day) VALUES ('중간고사','2027-04-19')")
            db.commit()
        with closing(DesktopStore(old, product_profile=True)) as store:
            events = {row["title"]: row for row in AcademicEvents(store).events()}
            self.assertEqual(events["개강"]["id"], ids["개강"])
            self.assertEqual((events["중간고사"]["kind"], events["중간고사"]["origin"]), ("기타", "manual"))
            self.assertIsNotNone(events["중간고사"]["id"])

    def test_ac03_new_database_has_the_columns(self):
        columns = {c[1] for c in self.store._connection.execute("PRAGMA table_info(academic_events)")}
        self.assertTrue(NEW_COLUMNS <= columns)
        self.assertEqual(self.events.count(), 0)

    def test_ac04_a_file_opened_as_it_is_gets_the_columns_when_the_feature_first_touches_it(self):
        self.store.close()
        old = self.root / "plain.sqlite3"
        DesktopStore(old).close()
        with closing(sqlite3.connect(old)) as db:
            db.execute("DROP TABLE academic_events")
            db.execute("CREATE TABLE academic_events(name TEXT NOT NULL,day TEXT NOT NULL,PRIMARY KEY(name,day))")
            db.execute("INSERT INTO academic_events VALUES ('개강','2027-03-02')")
            db.commit()
        with closing(DesktopStore(old)) as store:  # the C# sample's file is read as it is
            self.assertIsNone(store.migration_backup)
            self.assertFalse(NEW_COLUMNS & {c[1] for c in store._connection.execute("PRAGMA table_info(academic_events)")})
            self.assertEqual(len(AcademicEvents(store).events()), 1)  # columns and numbers are added on first use
            self.assertTrue(NEW_COLUMNS <= {c[1] for c in store._connection.execute("PRAGMA table_info(academic_events)")})
            self.assertIsNotNone(store.migration_backup)


class RuleTests(Base):
    def test_ac10_period_validation(self):
        add = self.events.add_many
        with self.assertRaisesRegex(ValueError, "종료일.*빠릅니다"):
            add([{"title": "역순", "start": "2027-01-10", "end": "2027-01-01"}])
        with self.assertRaisesRegex(ValueError, "최대 366일"):
            add([{"title": "너무 긺", "start": "2027-01-01", "end": "2028-01-02"}])
        self.assertEqual(add([{"title": "정확히 366일", "start": "2027-01-01", "end": "2027-12-31"}])["added"][0]["end"], "2027-12-31")
        with self.assertRaisesRegex(ValueError, "달력에 없는 날짜"):
            add([{"title": "없는 날", "start": "2027-02-30"}])
        with self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
            add([{"title": "형식", "start": "2027/03/01"}])
        with self.assertRaisesRegex(ValueError, "알 수 없는 종류"):
            add([{"title": "종류", "start": "2027-03-01", "kind": "휴가"}])
        with self.assertRaisesRegex(ValueError, "title이 비어"):
            add([{"title": "  ", "start": "2027-03-01"}])
        with self.assertRaisesRegex(ValueError, "events\\[1\\]"):
            add([{"title": "가", "start": "2027-03-01"}, {"title": "나", "start": "2027-03-01", "end": "2027-02-01"}])
        with self.assertRaisesRegex(ValueError, "120건"):
            add([{"title": f"일정 {i}", "start": "2027-03-01"} for i in range(121)])
        self.assertEqual(self.events.count(), 1)  # nothing of a refused call was written

    def test_ac11_same_day_end_is_a_one_day_event(self):
        self.events.add_many([{"title": "하루", "start": "2027-03-01", "end": "2027-03-01"}])
        self.assertEqual(self.rows(), [("하루", "2027-03-01", None, "기타")])

    def test_ac12_the_six_key_cases(self):
        item = {"title": "동기방학", "start": "2026-12-21", "end": "2027-02-28", "kind": "학기·방학"}
        first = self.events.add_many([item], origin="agent", source_url="https://example.test/cal")
        self.assertEqual(len(first["added"]), 1)
        event_id = first["added"][0]["id"]
        self.assertEqual(self.events.get(event_id)["source_url"], "https://example.test/cal")
        same = self.events.add_many([item], source_url="https://example.test/cal")  # same key, same content
        self.assertEqual((len(same["unchanged"]), len(same["added"]), len(same["updated"])), (1, 0, 0))
        changed = self.events.add_many([{**item, "end": "2027-03-01"}])  # same key, other end: updated in place
        self.assertEqual(changed["updated"][0]["changed"], ["end_day"])
        self.assertEqual(self.events.get(event_id)["end"], "2027-03-01")
        self.events.update(event_id, memo="내가 고침")  # the user's own edit is kept
        kept = self.events.add_many([{**item, "end": "2027-02-28"}])
        self.assertEqual((len(kept["kept_user_edit"]), len(kept["updated"])), (1, 0))
        self.assertEqual(self.events.get(event_id)["end"], "2027-03-01")
        conflict = self.events.add_many([{**item, "start": "2026-12-22"}])  # same title and year, other start: reported
        self.assertEqual(conflict["conflicts"], [{"title": "동기방학", "start": "2026-12-22", "existing_starts": ["2026-12-21"]}])
        self.assertEqual(self.events.count(), 1)
        both = self.events.add_many([{**item, "start": "2026-12-22"}, item])  # both dates in one call: two real events
        self.assertEqual((len(both["added"]), len(both["conflicts"])), (1, 0))
        file_style = self.events.add_many([{"title": "다른 학기 수강신청", "start": "2027-02-09"}, {"title": "다른 학기 수강신청", "start": "2027-08-10"}])
        self.assertEqual(len(file_style["added"]), 1 + 1)  # the same title in another year or in one call is not a conflict
        again = self.events.add_many([{"title": "다른 학기 수강신청", "start": "2027-02-09"}])
        self.assertEqual(len(again["unchanged"]), 1)

    def test_ac13_duplicate_in_one_call_and_dry_run(self):
        report = self.events.add_many([{"title": "개강", "start": "2027-03-02"}, {"title": "개강", "start": "2027-03-02"}], dry_run=True)
        self.assertTrue(report["dry_run"])
        self.assertEqual((len(report["added"]), report["skipped"][0]["code"]), (1, "duplicate_in_request"))
        self.assertEqual(self.events.count(), 0)  # a dry run writes nothing
        self.assertEqual(len(self.events.add_many([{"title": "개강", "start": "2027-03-02"}])["added"]), 1)

    def test_ac14_public_holidays_are_skipped_school_closures_are_kept(self):
        report = self.events.add_many([
            {"title": "기독탄신일", "start": "2026-12-25", "kind": "공휴일·휴업"},
            {"title": "신정", "start": "2027-01-01", "kind": "공휴일·휴업"},
            {"title": "설날 연휴", "start": "2027-02-06", "end": "2027-02-09", "kind": "공휴일·휴업"},
            {"title": "개교기념일", "start": "2027-05-20", "kind": "공휴일·휴업"},
            {"title": "임시 휴업", "start": "2027-05-21", "end": "2027-05-24", "kind": "공휴일·휴업"},
            {"title": "동기방학", "start": "2026-12-21", "end": "2027-02-28", "kind": "학기·방학"},
            {"title": "성탄 행사", "start": "2026-12-25", "kind": "행사"},
        ])
        self.assertEqual([item["title"] for item in report["skipped"]], ["기독탄신일", "신정", "설날 연휴"])
        self.assertTrue(all(item["code"] == "known_holiday" for item in report["skipped"]))
        self.assertEqual(sorted(item["title"] for item in report["added"]), ["개교기념일", "동기방학", "성탄 행사", "임시 휴업"])
        off = self.events.add_many([{"title": "신정", "start": "2027-01-01", "kind": "공휴일·휴업"}], skip_holidays=False)
        self.assertEqual(len(off["added"]), 1)

    def test_ac15_a_date_the_user_moved_is_not_brought_back(self):
        event_id = self.events.add_many([{"title": "개강", "start": "2027-03-02"}])["added"][0]["id"]
        self.events.update(event_id, start="2027-03-04")
        report = self.events.add_many([{"title": "개강", "start": "2027-03-02"}])
        self.assertEqual(report["skipped"][0]["code"], "user_moved")
        self.assertEqual(self.rows(), [("개강", "2027-03-04", None, "학기·방학")])

    def test_ac16_kind_dictionary(self):
        expected = {"동기방학": "학기·방학", "1학기 개강": "학기·방학", "수강신청": "수강·등록", "계절학기 수강신청": "수강·등록",
                    "중간고사": "성적·시험", "성적 이의신청": "성적·시험", "개교기념일": "공휴일·휴업", "졸업식": "행사",
                    "교직원 워크숍": "기타", "휴학 신청": "수강·등록"}
        self.assertEqual({title: ae.classify(title) for title in expected}, expected)
        report = self.events.add_many([{"title": "동계 계절학기", "start": "2026-12-22", "end": "2027-01-14"}])
        self.assertEqual(report["added"][0]["kind"], "학기·방학")  # no kind given: the dictionary decides
        self.assertEqual(ae.display_kind("없는 종류"), "기타")  # an unknown stored value reads as 기타

    def test_ac17_update_fields_and_validation(self):
        event_id = self.events.add_many([{"title": "수강신청", "start": "2027-02-09", "end": "2027-02-12", "kind": "수강·등록"}])["added"][0]["id"]
        result = self.events.update(event_id, end="")  # an empty end removes the period
        self.assertTrue(result["changed"])
        self.assertIsNone(self.events.get(event_id)["end"])
        self.assertTrue(self.events.get(event_id)["edited"])
        self.assertFalse(self.events.update(event_id, end="")["changed"])
        with self.assertRaisesRegex(ValueError, "종료일"):
            self.events.update(event_id, end="2027-02-01")
        self.events.update(event_id, end="2027-02-12")
        with self.assertRaisesRegex(ValueError, "end도 함께"):
            self.events.update(event_id, start="2027-02-20")
        with self.assertRaisesRegex(ValueError, "찾을 수 없습니다"):
            self.events.update(999, memo="없음")
        self.events.update(event_id, title="수강신청(2학기)", kind="수강", memo="안내", source_url="https://example.test")
        view = self.events.get(event_id)
        self.assertEqual((view["title"], view["kind"], view["memo"]), ("수강신청(2학기)", "수강·등록", "안내"))

    def test_ac18_moving_the_start_queues_the_impact_review_except_for_closures(self):
        from schedule_helper.academic_impact import pending

        school = self.events.add_many([{"title": "기말고사", "start": "2027-06-14", "end": "2027-06-18", "kind": "성적·시험"}])["added"][0]["id"]
        closure = self.events.add_many([{"title": "개교기념일", "start": "2027-05-20", "kind": "공휴일·휴업"}])["added"][0]["id"]
        task = self.store.add_manual("기말고사 감독 배정표 제출", "2027-06-10")
        self.events.update(school, start="2027-06-15", end="2027-06-19")
        self.assertEqual([(row["event"], row["task_id"]) for row in pending(self.store)], [("기말고사", task)])
        task2 = self.store.add_manual("개교기념일 안내문 게시", "2027-05-18")
        self.events.update(closure, start="2027-05-21")
        self.assertEqual({row["task_id"] for row in pending(self.store)}, {task})  # the closure queues nothing
        self.assertNotEqual(task2, task)

    def test_ac19_rename_is_refused_while_a_task_uses_the_name_as_its_anchor(self):
        event_id = self.events.add_many([{"title": "개강", "start": "2027-03-02"}])["added"][0]["id"]
        task = self.store.add_manual("교재 준비")
        with self.store._write() as db:
            db.execute("UPDATE task_plan SET anchor_event='개강' WHERE task_id=?", (task,))
        with self.assertRaisesRegex(ValueError, "이름을 바꿀 수 없습니다"):
            self.events.update(event_id, title="1학기 개강")

    def test_ac20_delete_keeps_events_that_tasks_or_rules_depend_on(self):
        from schedule_helper.recurrence_schedule import RecurrenceRule

        free, anchored, ruled = (self.events.add_many([{"title": name, "start": "2027-03-02"}])["added"][0]["id"]
                                 for name in ("자유", "묶음", "규칙"))
        task = self.store.add_manual("준비 업무")
        with self.store._write() as db:
            db.execute("INSERT INTO task_academic_anchors(task_id,event_id) VALUES (?,?)", (task, anchored))
        PlanningStore(self.store).add_repeat("규칙 업무", RecurrenceRule(date(2027, 1, 4), "academic", academic_event=ruled))
        report = self.events.delete([free, anchored, ruled, 9999])
        self.assertEqual([item["id"] for item in report["deleted"]], [free])
        self.assertEqual({item["id"] for item in report["blocked"]}, {anchored, ruled})
        self.assertEqual(report["missing"], [9999])
        self.assertIn("기준으로 삼은 업무 1건", [b for b in report["blocked"] if b["id"] == anchored][0]["reason"])
        self.assertEqual(len(self.rows()), 2)


class UndoTests(Base):
    def test_ac30_undo_of_a_registration_removes_exactly_that_batch(self):
        self.events.add_many([{"title": "먼저 있던 일정", "start": "2027-03-02"}])
        self.agent_add({"title": "동기방학", "start": "2026-12-21", "end": "2027-02-28", "kind": "학기·방학"},
                       {"title": "수강신청", "start": "2027-02-09", "kind": "수강·등록"})
        self.assertEqual(len(self.rows()), 3)
        self.undo_last_batch()
        self.assertEqual(self.rows(), [("먼저 있던 일정", "2027-03-02", None, "기타")])

    def test_ac31_undo_of_an_update_and_a_delete_restores_everything_with_the_same_number(self):
        ident = self.events.add_many([{"title": "동기방학", "start": "2026-12-21", "end": "2027-02-28", "kind": "학기·방학",
                                       "source_url": "https://example.test", "memo": "메모"}])["added"][0]["id"]
        from schedule_helper.reference_notices import set_notice

        set_notice(self.store, "학사", "동기방학", "2026-12-21", "08:30")
        before = ae.snapshot(self.store._connection, ident)
        server_before = self.server._last_transaction(self.store)
        self.events.update(ident, start="2026-12-22", end="2027-03-01", kind="행사", memo="바꿈", actor="agent")
        self.server._commit_batch(self.store, server_before, "AI 앱: 학사 일정 수정")
        self.assertEqual(self.events.get(ident)["start"], "2026-12-22")
        self.undo_last_batch()
        self.assertEqual(ae.snapshot(self.store._connection, ident), before)
        self.assertEqual(self.events.get(ident)["id"], ident)
        server_before = self.server._last_transaction(self.store)
        self.events.delete([ident], actor="agent")
        self.server._commit_batch(self.store, server_before, "AI 앱: 학사 일정 삭제")
        self.assertEqual(self.events.count(), 0)
        self.undo_last_batch()
        self.assertEqual(ae.snapshot(self.store._connection, ident), before)
        self.assertEqual(self.events.get(ident)["title"], "동기방학")
        self.assertFalse(self.store._connection.execute("PRAGMA foreign_key_check").fetchall())

    def test_ac32_undo_of_a_registration_is_refused_while_a_task_is_anchored(self):
        self.agent_add({"title": "개강", "start": "2027-03-02"})
        ident = self.events.events()[0]["id"]
        task = self.store.add_manual("개강 준비")
        with self.store._write() as db:
            db.execute("INSERT INTO task_academic_anchors(task_id,event_id) VALUES (?,?)", (task, ident))
        with self.assertRaisesRegex(ValueError, "묶여 있어 등록을 되돌릴 수 없습니다"):
            self.undo_last_batch()
        self.assertEqual(self.events.count(), 1)  # nothing was half undone

    def test_ac33_a_later_change_blocks_the_older_undo(self):
        self.agent_add({"title": "개강", "start": "2027-03-02"})
        ident = self.events.events()[0]["id"]
        first = self.store._connection.execute("SELECT MAX(id) FROM command_batches").fetchone()[0]
        self.events.update(ident, memo="앱에서 고침")  # not logged: the app's own edit
        with self.assertRaisesRegex(ValueError, "이후 변경"):
            CommandService(self.store).undo(first)

    def test_ac34_a_reused_number_is_not_overwritten_by_the_older_delete_undo(self):
        ident = self.events.add_many([{"title": "A", "start": "2027-03-02"}])["added"][0]["id"]
        before = self.server._last_transaction(self.store)
        self.events.delete([ident], actor="agent")
        self.server._commit_batch(self.store, before, "AI 앱: 삭제")
        delete_batch = self.store._connection.execute("SELECT MAX(id) FROM command_batches").fetchone()[0]
        reused = self.events.add_many([{"title": "B", "start": "2027-04-01"}])["added"][0]["id"]
        self.assertEqual(reused, ident)  # the table reuses the largest number
        with self.assertRaisesRegex(ValueError, "이후 변경"):
            CommandService(self.store).undo(delete_batch)
        self.assertEqual(self.rows(), [("B", "2027-04-01", None, "기타")])

    def test_ac35_the_app_is_told_about_an_event_only_batch(self):
        agent_notice.baseline(self.store)
        self.store.set_setting(agent_notice.TOOL_KEY, json.dumps({"name": "claude-code", "version": "1", "tool": "x", "at": "2026-12-10T00:00:00+00:00"}))
        self.agent_add({"title": "동기방학", "start": "2026-12-21", "end": "2027-02-28", "kind": "학기·방학"},
                       {"title": "수강신청", "start": "2027-02-09", "end": "2027-02-12"})
        found = agent_notice.new_batches(self.store)
        self.assertEqual(len(found), 1)
        batch = found[0]
        self.assertEqual((batch.verb, batch.count, batch.days), ("academic_created", 2, ["2026-12-21", "2027-02-09"]))
        self.assertIn("학사 일정 2건을 추가함", batch.title)
        self.assertIn("동기방학 · 12/21~2/28", batch.detail)
        agent_notice.undo_batch(self.store, batch.id)  # the app's 되돌리기 button
        self.assertEqual(self.events.count(), 0)

    def test_ac36_recent_changes_list(self):
        self.agent_add({"title": "개강", "start": "2027-03-02"})
        ident = self.events.events()[0]["id"]
        self.events.update(ident, memo="x", actor="agent")
        changes = self.events.recent_changes()
        self.assertEqual([c["change"] for c in changes], ["메모·출처 변경", "학사 일정 등록"])
        self.assertTrue(all(c["actor"] == "agent" for c in changes))


class ReachTests(Base):
    def test_ac40_backup_of_old_and_new_files_open_and_validate(self):
        self.agent_add({"title": "동기방학", "start": "2026-12-21", "end": "2027-02-28", "kind": "학기·방학"})
        copy = PlanningStore(self.store).backup(self.root / "backup-new.sqlite3")
        with closing(sqlite3.connect(copy)) as db:
            validate_workspace_snapshot(db, full=True)  # entity kind academic_event and end_day pass the restore checks
        with closing(DesktopStore(copy, product_profile=True)) as restored:
            self.assertEqual(AcademicEvents(restored).events()[0]["end"], "2027-02-28")
        old = self.root / "backup-old.sqlite3"  # a backup made before this version: no new columns
        make_old_database(old)
        with closing(sqlite3.connect(old)) as db:
            validate_workspace_snapshot(db, full=True)
        with closing(DesktopStore(old, product_profile=True)) as restored:
            self.assertEqual([row["title"] for row in AcademicEvents(restored).events()], ["개강"])

    def test_ac41_a_damaged_end_day_fails_the_restore_check_but_is_shown_as_one_day(self):
        self.events.add_many([{"title": "개강", "start": "2027-03-02"}])
        with self.store._write() as db:
            db.execute("UPDATE academic_events SET end_day='2027-03-01'")  # before the start: shown as a one day event
        self.assertIsNone(self.events.events()[0]["end"])
        with self.store._write() as db:
            db.execute("UPDATE academic_events SET end_day='not a day'")
        with self.assertRaises(ValueError):
            validate_workspace_snapshot(self.store._connection)

    def test_ac42_reset_clears_events_with_their_log_rows(self):
        from schedule_helper import workspace_reset

        self.agent_add({"title": "개강", "start": "2027-03-02"})
        scope = workspace_reset.examine(self.store._connection, batch_id=None)
        self.assertEqual(scope["counts"]["academic_events"], 1)
        with self.store._write() as db:
            workspace_reset.clear(db, scope, batch_id=None)
        db = self.store._connection
        self.assertEqual(db.execute("SELECT COUNT(*) FROM academic_events").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM change_log").fetchone()[0], 0)
        self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        self.assertGreater(self.events.add_many([{"title": "개강", "start": "2027-03-02"}])["added"][0]["id"], 1)  # numbers are not reused

    def test_ac43_file_import_records_origin_and_kind_and_keeps_old_behaviour(self):
        planning = PlanningStore(self.store)
        self.assertEqual(planning.import_annual("개강\t2027-03-02\n기말고사\t2027-06-14", academic=True), 2)
        rows = {row["title"]: row for row in self.events.events()}
        self.assertEqual((rows["개강"]["kind"], rows["개강"]["origin"]), ("학기·방학", "file"))
        self.assertEqual(rows["기말고사"]["kind"], "성적·시험")
        self.assertEqual(planning.import_annual("개강\t2027-03-02", academic=True), 1)  # again: nothing doubles
        self.assertEqual(self.events.count(), 2)
        self.assertTrue(all(row["id"] for row in rows.values()))
