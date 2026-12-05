import csv
import tempfile
import unittest
import zipfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import KST, PlanningStore, parse_annual_tsv, today


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "planning.sqlite3"
        self.store = DesktopStore(self.path)
        self.addCleanup(self.store.close)
        self.planner = PlanningStore(self.store)

    def test_annual_two_imports_forecast_idempotent_conversion_and_cancellation(self):
        self.assertEqual(parse_annual_tsv(
            "\ufeff업무명\t관측일\t구분\t기준 학사일정\r\n\"시설\n점검\"\t2025-03-06\t교무\t개강\r\n"), [
                ("시설\n점검", "2025-03-06", "교무", "개강")
            ])
        self.planner.import_annual("장학금 안내\t2024-03-04\t학생 지원\t개강\n"
                                   "장학금 안내\t2025-03-06\t학생 지원\t개강\n")
        self.planner.import_annual("개강\t2025-03-03\n개강\t2026-03-02\n", True)
        candidate = self.planner.annual_candidates(2026)[0]
        self.assertEqual(candidate["preparation"], "2026-03-05")
        self.assertEqual(candidate["evidence_years"], 2)
        task = self.planner.decide_annual(candidate, "올해도 진행")
        self.assertIsNone(self.store.tasks()[0]["due"])
        with self.assertRaises(ValueError):
            self.planner.decide_annual(candidate, "올해도 진행")
        self.assertTrue(self.planner.archive_task(task, cancel=True))
        self.assertFalse(self.planner.restore_task(task))
        self.assertEqual(self.planner.annual_cancellations()[0]["id"], task)
        self.assertTrue(self.planner.resolve_annual_cancellation(task, False))
        self.assertFalse(self.planner.resolve_annual_cancellation(task, True))
        self.assertEqual(self.planner.annual_candidates(2026)[0]["state"], "올해 해당 없음")

    def test_waiting_recheck_rejects_stale_and_restores_previous_state(self):
        task = self.store.add_manual("결재 대기")
        self.store.set_status(task, "하는 중")
        self.assertTrue(self.planner.set_waiting(task, today()))
        original = self.planner.waiting_reviews()[0]
        self.assertEqual(original["waiting_prior_state"], "하는 중")
        tomorrow = today() + timedelta(days=1)
        self.assertTrue(self.planner.resolve_waiting(original, "계속 대기", tomorrow))
        self.assertFalse(self.planner.resolve_waiting(original, "완료", as_of=tomorrow))
        current = self.planner.waiting_reviews(tomorrow)[0]
        self.assertTrue(self.planner.resolve_waiting(current, "이전 상태 복귀", as_of=tomorrow))
        self.assertEqual(self.store.tasks()[0]["status"], "하는 중")

    def test_repeat_materializes_every_occurrence_and_keeps_archived_identity(self):
        start = today() + timedelta(days=2)
        rule = self.planner.add_recurrence("주간 시설 확인", start, 7)
        horizon = start + timedelta(days=14)
        self.assertEqual(self.planner.refresh_today(datetime.combine(horizon, time.min)), (3, 0))
        self.assertEqual(self.planner.refresh_today(datetime.combine(horizon, time.max)), (0, 0))
        occurrence = self.store.tasks()[0]["id"]
        self.assertTrue(self.planner.archive_task(occurrence))
        self.assertEqual(self.planner.refresh_today(datetime.combine(horizon, time.min)), (0, 0))
        self.assertTrue(self.planner.restore_task(occurrence))
        self.assertEqual(self.store.tasks()[0]["id"], occurrence)
        self.assertTrue(self.planner.stop_recurrence(rule, horizon))
        self.assertEqual(self.planner.refresh_today(datetime.combine(horizon + timedelta(days=30), time.min)), (0, 0))

    def test_habit_requires_three_dated_completions_and_explicit_timed_approval(self):
        for offset in (3, 10, 17):
            task = self.store.add_manual("실제 처리 기록")
            completed = datetime.combine(today() - timedelta(days=offset), time(12), KST).astimezone(timezone.utc)
            with self.store._write() as db:
                db.execute("UPDATE tasks SET completed_at=? WHERE id=?", (completed.isoformat(), task))
        self.assertEqual(self.planner.refresh_habits(), 1)
        self.assertEqual(self.planner.refresh_habits(), 0)
        habit = self.planner.list_habits()[0]
        self.assertEqual(habit["interval_days"], 7)
        self.assertEqual(len(habit["evidence"]), 3)
        self.assertEqual(len(self.store.tasks()), 3)
        first = datetime.combine(today() + timedelta(days=1), time(9))
        self.assertTrue(self.planner.resolve_habit(habit["id"], first))
        tasks = self.store.tasks()
        self.assertEqual(len(tasks), 4)
        self.assertIsNone(tasks[-1]["due"])
        self.assertEqual(tasks[-1]["reminder_utc"], first.replace(tzinfo=KST).astimezone(timezone.utc).isoformat(timespec="microseconds"))
        self.assertTrue(self.planner.stop_habit(habit["id"]))
        self.assertIsNone(self.store.tasks()[-1]["reminder_utc"])

    def test_archive_shared_original_then_delete_last_link(self):
        marker = "실제 삭제 대상 합성 자료"
        source = self.store.create_source(marker)
        self.store.save_proposals(source, [{"title": f"업무 {i}", "due_date": None, "date_status": "none",
                                            "date_evidence": None} for i in range(2)])
        self.assertEqual(self.store.approve(source, [0, 1]), 2)
        first, second = [item["id"] for item in self.store.tasks()]
        self.planner.archive_task(first)
        self.assertEqual(self.planner.archive_source_counts(first), (0, 1))
        self.assertEqual(self.planner.delete_archive_sources(first, (0, 1)), (0, 1))
        self.assertEqual(self.store.source(source)["input"], marker)
        self.planner.archive_task(second)
        self.assertEqual(self.planner.delete_archive_sources(second, (1, 0)), (1, 0))
        self.assertIsNone(self.store.source(source))
        self.assertNotIn(marker.encode(), self.path.read_bytes())

    def test_search_report_safe_exports_and_backup_restore(self):
        self.store.add_manual("=1+1")
        self.store.add_manual("한국어 보고")
        self.store.create_source("보고 원본")
        self.assertEqual({result["kind"] for result in self.planner.search("보고")}, {"업무", "기록", "원본"})
        self.assertEqual(self.planner.report(today(), today())[0]["등록"], 2)
        root = self.path.parent
        csv_file = self.planner.export_tasks(root / "업무.csv")
        with csv_file.open(encoding="utf-8-sig", newline="") as source:
            records = list(csv.reader(source))
        self.assertEqual(records[1][1], "'=1+1")
        workbook = self.planner.export_tasks(root / "업무.xlsx")
        with zipfile.ZipFile(workbook) as book:
            content = book.read("xl/worksheets/sheet1.xml").decode()
        self.assertIn('t="inlineStr"', content)
        self.assertIn(">한국어 보고<", content)
        self.assertNotIn("<f>", content)
        backup = self.planner.backup(root / "backup.sqlite3")
        restored = self.planner.copy_database(backup, root / "restore.sqlite3")
        with DesktopStore(restored) as new_store:
            self.assertEqual(new_store.tasks(), self.store.tasks())
        with self.assertRaises(FileExistsError):
            self.planner.copy_database(backup, self.path)


if __name__ == "__main__":
    unittest.main()
