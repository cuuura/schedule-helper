from datetime import date, datetime, timedelta
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import calendar_entries, save_details
from schedule_helper.planning import PlanningStore
from schedule_helper.recurrence_schedule import RecurrenceRule


class RecurrenceScheduleTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "repeat.sqlite3")
        self.addCleanup(self.store.close)
        self.planning = PlanningStore(self.store)

    def test_at20_preview_monthly_and_keep_preceding_open_occurrence(self):
        self.planning.add_repeat("월별 정산", RecurrenceRule(date(2032, 1, 31), "monthly", lead_days=2),
                                 through=date(2032, 1, 1))
        preview = self.planning.preview_recurrences(date(2032, 1, 1), date(2032, 3, 31))
        self.assertEqual([occ.due for occ in preview], [date(2032, 1, 31), date(2032, 2, 29), date(2032, 3, 31)])
        self.assertEqual(self.store.tasks(), [])
        events = calendar_entries(self.store, self.planning, 2032, [], date(2032, 1, 1), preview_month=3)
        self.assertEqual(events["2032-03-31"], [("반복 예정", "월별 정산", None)])
        self.assertEqual(self.planning.refresh_today(datetime(2032, 2, 29))[0], 2)
        self.assertEqual(self.planning.refresh_today(datetime(2032, 2, 29))[0], 0)
        self.assertCountEqual([t["due"] for t in self.store.tasks()], ["2032-01-31", "2032-02-29"])
        self.assertTrue(all(t["status"] == "할 일" for t in self.store.tasks()))
        self.assertEqual(self.planning.preview_recurrences(date(2032, 2, 1), date(2032, 3, 31))[0].due,
                         date(2032, 3, 31))

    def test_at20_individual_skip_edit_and_stop_keep_legacy_history(self):
        first = date(2032, 1, 15)
        through = date(2032, 1, 1)
        rule_id = self.planning.add_repeat("월별 결과", RecurrenceRule(first, "monthly"), through=through)
        start, end = first, date(2032, 4, 30)
        january, february, march, _ = self.planning.preview_recurrences(start, end)
        self.assertTrue(self.planning.skip_repeat_occurrence(february))
        self.assertFalse(self.planning.skip_repeat_occurrence(february))
        self.assertTrue(self.planning.update_repeat_occurrence(march, "3월 조정", date(2032, 3, 21)))
        self.assertEqual(self.planning.refresh_today(datetime(2032, 1, 15))[0], 1)
        self.assertTrue(self.store.set_status(self.store.tasks()[0]["id"], "끝남"))
        self.assertEqual(self.planning.refresh_today(datetime(2032, 3, 21))[0], 1)
        self.assertTrue(self.planning.stop_recurrence(rule_id, through=date(2032, 3, 21)))
        self.assertEqual(self.planning.preview_recurrences(start, end), [])
        self.assertEqual(self.planning.refresh_today(datetime(2032, 4, 30))[0], 0)
        self.assertCountEqual([(t["title"], t["due"], t["status"]) for t in self.store.tasks()],
                              [(january.title, january.due.isoformat(), "끝남"),
                               ("3월 조정", "2032-03-21", "할 일")])

    def test_at22_stable_academic_reference_moves_only_linked_future_occurrence(self):
        self.planning.import_annual("학기 시작\t2032-03-08\n학기 시작\t2032-09-06", academic=True)
        event, other = self.planning.repeat_academic_events()
        independent = self.store.add_manual("독립 공문 마감", "2032-03-08")
        rule = RecurrenceRule(date(2032, 1, 1), "academic", academic_event=event["id"], academic_offset=-2)
        self.planning.add_repeat("학사 준비", rule, through=date(2032, 1, 1))
        self.assertEqual(self.planning.preview_recurrences(date(2032, 3, 1), date(2032, 3, 31))[0].due,
                         date(2032, 3, 6))
        self.assertTrue(self.planning.move_academic_event(event["id"], date(2032, 3, 8), date(2032, 3, 15)))
        events = self.planning.repeat_academic_events()
        self.assertEqual((events[0]["id"], events[0]["day"]), (event["id"], "2032-03-15"))
        self.assertEqual(events[1], other)
        self.assertEqual(self.planning.preview_recurrences(date(2032, 3, 1), date(2032, 3, 31))[0].due,
                         date(2032, 3, 13))
        self.assertEqual(self.planning.refresh_today(datetime(2032, 3, 13))[0], 1)
        task = next(item for item in self.store.tasks() if item["title"] == "학사 준비")
        self.assertTrue(self.store.set_status(task["id"], "끝남"))
        self.assertTrue(self.planning.move_academic_event(event["id"], date(2032, 3, 15), date(2032, 3, 22)))
        self.assertEqual(self.planning.refresh_today(datetime(2032, 3, 31))[0], 0)
        self.assertEqual({item["id"]: item["due"] for item in self.store.tasks()},
                         {independent: "2032-03-08", task["id"]: "2032-03-13"})

    def test_at22_explicit_task_link_recalculates_prepare_only_for_open_task(self):
        self.planning.import_annual("학기 시작\t2032-03-08", academic=True)
        event = self.planning.repeat_academic_events()[0]
        open_task = self.store.add_manual("열린 연동 업무", "2032-03-15")
        historical = self.store.add_manual("완료한 연동 업무", "2032-03-15")
        independent = self.store.add_manual("독립 마감", "2032-03-15")
        for task in self.store.tasks():
            if task["id"] != independent:
                save_details(self.store, task, task["title"], task["due"], {
                    "condition": "", "completion_check": "", "priority": 0,
                    "lead_days": 1, "anchor_event_id": event["id"],
                }, "")
        self.assertTrue(self.store.set_status(historical, "끝남"))
        self.assertTrue(self.planning.move_academic_event(event["id"], date(2032, 3, 8), date(2032, 3, 15)))
        dates = calendar_entries(self.store, self.planning, 2032, self.store.tasks(), date(2032, 3, 1))
        self.assertIn(("권장 착수", "열린 연동 업무", open_task), dates["2032-03-12"])
        self.assertIn(("권장 착수", "완료한 연동 업무", historical), dates["2032-03-05"])
        self.assertEqual([entry[2] for entry in dates["2032-03-15"] if entry[0] == "마감"],
                         [task["id"] for task in self.store.tasks()])

    def test_previous_policy_retains_two_distinct_nominal_weekend_occurrences(self):
        self.planning.add_repeat("주말 포함", RecurrenceRule(date(2032, 1, 31), "daily",
                                 end=date(2032, 2, 1), holiday="previous"), through=date(2032, 1, 1))
        forecast = self.planning.preview_recurrences(date(2032, 1, 30), date(2032, 1, 30))
        self.assertEqual([(entry.slot, entry.due) for entry in forecast],
                         [("2032-01-31", date(2032, 1, 30)), ("2032-02-01", date(2032, 1, 30))])
        self.assertEqual(self.planning.refresh_today(datetime(2032, 1, 30))[0], 2)
        self.assertEqual(self.planning.refresh_today(datetime(2032, 2, 3))[0], 0)

    def test_copy_migration_keeps_legacy_ids_and_relaxes_old_interval_constraint(self):
        rule = self.planning.add_recurrence("기존 회차", date(2032, 1, 1), 7)
        self.assertEqual(self.planning.refresh_today(datetime(2032, 1, 15))[0], 3)
        ids = [item["id"] for item in self.store.tasks()]
        path = self.store.path.with_name("copy.sqlite3")
        self.planning.copy_database(self.store.path, path)
        with DesktopStore(path, product_profile=True) as migrated:
            self.assertEqual([item["id"] for item in migrated.tasks()], ids)
            self.assertEqual(migrated._connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            migrated._connection.execute("UPDATE recurrence_rules SET interval_days=31 WHERE id=?", (rule,))
        with DesktopStore(self.store.path) as previous:
            self.assertEqual(previous._connection.execute(
                "SELECT interval_days FROM recurrence_rules WHERE id=?", (rule,),
            ).fetchone()[0], 7)

    def test_extended_recurrence_process_interruption_keeps_backup_and_retry_whole(self):
        first = date(2032, 1, 2)
        final = first + timedelta(days=499)
        self.planning.add_repeat("정기 점검", RecurrenceRule(first, "daily", end=final), through=date(2032, 1, 1))
        child = """
from datetime import datetime
import os, sys
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore
with DesktopStore(sys.argv[1]) as store:
    insert = store._insert_task
    count = 0
    def interrupted(db, title, due):
        global count
        result = insert(db, title, due)
        count += 1
        if count == 251:
            os._exit(86)
        return result
    store._insert_task = interrupted
    PlanningStore(store).refresh_today(datetime.fromisoformat(sys.argv[2]))
"""
        interrupted = subprocess.run([sys.executable, "-c", child, str(self.store.path), final.isoformat()],
                                     check=False, timeout=20)
        self.assertEqual(interrupted.returncode, 86)
        self.assertEqual(self.store.tasks(), [])
        self.assertEqual(self.planning.refresh_today(datetime.combine(final, datetime.min.time()))[0], 500)
        self.assertEqual(self.planning.refresh_today(datetime.combine(final, datetime.min.time()))[0], 0)
        saved = self.store.path.with_name("recovered.sqlite3")
        self.planning.copy_database(self.store.path, saved)
        with DesktopStore(saved) as reopened:
            self.assertEqual(len(reopened.tasks()), 500)
            self.assertEqual([item["id"] for item in reopened.tasks()], [item["id"] for item in self.store.tasks()])

    def test_native_repeat_edit_dialog_preserves_unmaterialized_selection(self):
        try:
            from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit
            from schedule_helper.qt_recurrence import RepeatOccurrenceDialog, RepeatRuleDialog
        except ModuleNotFoundError:
            self.skipTest("PySide6가 설치되어 있지 않습니다.")
        app = QApplication.instance() or QApplication([])
        first = date(2032, 10, 10)
        rule = RecurrenceRule(first, "monthly")
        dialog = RepeatRuleDialog(None, [], title="월별 파일 정리", initial=rule)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
        self.assertEqual(dialog.result_rule, ("월별 파일 정리", rule, "future"))
        self.planning.add_repeat("월별 파일 정리", rule, through=date(2032, 1, 1))
        preview = self.planning.preview_recurrences(first, date(2032, 12, 31))
        occurrence = RepeatOccurrenceDialog(None, preview)
        occurrence.findChild(QLineEdit).setText("10월 파일 정리")
        occurrence.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
        self.assertEqual(occurrence.result_occurrence, (preview[0], "edit", "10월 파일 정리", first))
        app.processEvents()
