"""Data and apply side of the role presets (docs/qa/ROLE-PRESETS.md RP-01, 03, 04, 06)."""
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from schedule_helper import role_presets as rp
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore
from schedule_helper.recurrence_schedule import RecurrenceRule
from schedule_helper.workspace_metadata import SEED_CATEGORIES

TODAY = date(2026, 12, 13)


class RolePresetTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "test.db", product_profile=True)
        self.addCleanup(self.store.close)
        self.planner = PlanningStore(self.store)

    def apply(self, preset_id, choices=(), *, first_run=True, today=TODAY):
        with self.store._write() as db:
            return rp.apply_preset(db, self.planner, preset_id, choices, first_run=first_run, today=today)

    def categories(self, archived=False):
        with self.store._write() as db:
            return [tuple(row) for row in db.execute(
                "SELECT id,name,color FROM work_categories WHERE archived=? ORDER BY sort_order,id", (int(archived),))]

    def count(self, sql):
        return self.store._connection.execute(sql).fetchone()[0]

    def add_academic(self, name, day):
        with self.store._write() as db:
            db.execute("INSERT INTO academic_events(name,day) VALUES (?,?)", (name, day))
            db.execute("INSERT OR IGNORE INTO academic_event_ids(name,day) VALUES (?,?)", (name, day))

    def test_data_shape(self):
        self.assertEqual([item.id for item in rp.PRESETS],
                         ["univ", "teacher", "school_admin", "office", "public", "dev", "custom"])
        with self.assertRaises(ValueError):
            rp.preset("nope")
        self.assertEqual(rp.preset("teacher").work_end, "16:40")

    def test_rp01_teacher_on_new_database(self):
        before = self.categories()
        plan = self.apply("teacher", [rp.RoutineChoice("attendance_close")])
        after = self.categories()
        self.assertEqual([row[0] for row in after], [row[0] for row in before])
        self.assertEqual([row[1] for row in after], ["수업·평가", "담임·학생", "업무분장·공문"])
        self.assertEqual(len(plan.rename), 3)
        self.assertEqual(self.store.get_setting("setup_preset"), "teacher")
        self.assertEqual(self.store.get_setting("show_academic"), "1")
        self.assertEqual(self.count("SELECT count(*) FROM recurrence_rules WHERE is_active=1"), 1)
        self.assertEqual(self.count("SELECT count(*) FROM tasks"), 0)
        self.assertEqual(plan.routines, ("출결 마감 확인",))

    def test_rp03_used_seed_is_kept_and_categories_added(self):
        category = self.categories()[1][0]
        with self.store._write() as db:
            task = self.store._insert_task(db, "예산 정리", "2026-12-20")
            db.execute("INSERT INTO work_category_tasks(task_id,category_id) VALUES (?,?)", (task, category))
        self.apply("office")
        names = [row[1] for row in self.categories()]
        self.assertEqual(names[:3], [name for name, _ in SEED_CATEGORIES])
        self.assertEqual(names[3:], ["회의·보고", "프로젝트", "행정·경비"])
        self.assertEqual(self.count("SELECT count(*) FROM work_category_tasks"), 1)

    def test_rp04_reopen_adds_only_and_is_idempotent(self):
        self.apply("univ")
        self.assertEqual(self.categories(), [(i + 1, *seed) for i, seed in enumerate(SEED_CATEGORIES)])
        self.apply("dev", [rp.RoutineChoice("standup")], first_run=False)
        self.apply("dev", [rp.RoutineChoice("standup")], first_run=False)
        names = [row[1] for row in self.categories()]
        self.assertEqual(names, [name for name, _ in SEED_CATEGORIES] + ["개발·배포", "리뷰·회의", "운영·문서"])
        self.assertEqual(self.count("SELECT count(*) FROM recurrence_rules WHERE is_active=1"), 1)
        self.assertEqual(self.store.get_setting("setup_preset"), "dev")
        self.assertEqual(self.store.get_setting("show_academic"), "1")  # reopen leaves it
        self.assertEqual(self.count("SELECT count(*) FROM tasks"), 0)

    def test_first_run_dev_hides_academic(self):
        self.apply("dev")
        self.assertEqual(self.store.get_setting("show_academic"), "0")

    def test_rp06_academic_rule_uses_matching_event(self):
        self.add_academic("1학기 수강신청", "2027-02-20")
        self.add_academic("2학기 수강신청", "2026-08-20")
        self.apply("univ", [rp.RoutineChoice("enrolment_notice")])
        with self.store._write() as db:
            event = db.execute("SELECT id FROM academic_event_ids WHERE name='1학기 수강신청'").fetchone()[0]
            raw = db.execute("SELECT schedule FROM recurrence_schedules").fetchone()[0]
        rule = RecurrenceRule.decode(raw)
        self.assertEqual((rule.frequency, rule.academic_event, rule.academic_offset), ("academic", event, -14))
        routine = rp.preset("univ").routines[1]
        with self.store._write() as db:
            self.assertEqual(rp.academic_match(db, routine, TODAY), (event, "1학기 수강신청"))

    def test_academic_match_falls_back_to_latest_past_event(self):
        self.add_academic("수강신청", "2026-02-01")
        self.add_academic("수강신청 2차", "2026-08-01")
        with self.store._write() as db:
            found = rp.academic_match(db, rp.preset("univ").routines[1], TODAY)
        self.assertEqual(found[1], "수강신청 2차")

    def test_unmatched_academic_and_missing_date_are_refused(self):
        with self.assertRaises(ValueError):
            self.apply("univ", [rp.RoutineChoice("grade_deadline")])
        with self.assertRaises(ValueError):
            self.apply("public", [rp.RoutineChoice("budget_request")])
        with self.assertRaises(ValueError):
            self.apply("public", [rp.RoutineChoice("nope")])
        self.assertEqual(self.store.get_setting("setup_preset"), None)
        self.assertEqual(self.categories()[0][1], SEED_CATEGORIES[0][0])
        self.apply("public", [rp.RoutineChoice("budget_request", first=date(2027, 3, 2), lead_days=7)])
        self.assertEqual(self.count("SELECT count(*) FROM recurrence_rules"), 1)

    def test_custom_archives_leftover_seeds(self):
        plan = self.apply("custom")
        self.assertEqual([row[1] for row in self.categories()], ["업무"])
        self.assertEqual(len(plan.archive), 2)
        self.assertEqual(len(self.categories(archived=True)), 2)

    def test_univ_changes_no_categories(self):
        plan = self.apply("univ")
        self.assertEqual((plan.rename, plan.add, plan.archive), ((), (), ()))
        self.assertEqual([row[1:] for row in self.categories()], list(SEED_CATEGORIES))

    def test_plan_preset_does_not_write(self):
        with self.store._write() as db:
            plan = rp.plan_preset(db, "teacher", [rp.RoutineChoice("attendance_close")], first_run=True)
        self.assertEqual(len(plan.rename), 3)
        self.assertEqual(self.categories()[0][1], SEED_CATEGORIES[0][0])
        self.assertIsNone(self.store.get_setting("setup_preset"))

    def test_every_plain_routine_builds_a_valid_rule(self):
        for role in rp.PRESETS:
            for routine in role.routines:
                first = rp.default_first_date(routine, TODAY)
                if routine.kind != "rule":
                    self.assertIsNone(first)
                    continue
                self.assertGreaterEqual(first, TODAY.replace(day=1))
                with self.store._write() as db:
                    rule = rp._build_rule(db, routine, rp.RoutineChoice(routine.key), TODAY)
                self.assertEqual(rule.units, "workday")
                self.assertEqual(rule.lead_days, routine.lead_days)

    def test_default_first_dates(self):
        by_key = {item.key: item for role in rp.PRESETS for item in role.routines}
        self.assertEqual(rp.default_first_date(by_key["year_settlement"], TODAY), date(2027, 2, 1))
        self.assertEqual(rp.default_first_date(by_key["supply_check"], date(2026, 11, 5)), date(2026, 12, 1))
        self.assertEqual(rp.default_first_date(by_key["supply_check"], date(2026, 12, 5)), date(2026, 12, 5))
        self.assertEqual(rp.default_first_date(by_key["standup"], TODAY), TODAY)


if __name__ == "__main__":
    unittest.main()
