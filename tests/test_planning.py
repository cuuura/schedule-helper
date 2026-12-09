import csv
import errno
import tempfile
import unittest
import zipfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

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
        self.store.set_setting("completion_learning", "1")  # PL-10: the suggestion switch is off by default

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

    def test_annual_basis_spans_two_calendar_years_using_separate_start_months(self):
        self.planner.import_annual("겨울 업무\t2024-01-10\t시설\t\n봄 업무\t2024-04-15\t시설\t\n")
        calendar = self.planner.annual_period_candidates(2025, "calendar")
        academic = self.planner.annual_period_candidates(2025, "academic")
        self.assertEqual([item["preparation"] for item in calendar], ["2025-01-10", "2025-04-15"])
        self.assertEqual([item["preparation"] for item in academic], ["2025-04-15", "2026-01-10"])
        self.planner.set_annual_start_month("fiscal", 10)
        self.assertEqual(self.store.get_setting("회계_start_month"), "10")
        self.assertEqual(self.planner.annual_period(2025, "fiscal"), (date(2025, 10, 1), date(2026, 10, 1)))
        self.assertEqual([item["preparation"] for item in self.planner.annual_period_candidates(2025, "fiscal")],
                         ["2026-01-10", "2026-04-15"])
        self.assertEqual(self.planner.annual_start_month("academic"), 3)
        with self.assertRaises(ValueError):
            self.planner.set_annual_start_month("calendar", 3)

    def test_annual_conversion_and_restore_keep_preparation_separate_from_deadline(self):
        from schedule_helper.operations import calendar_entries

        self.planner.import_annual("교재 계획\t2025-04-04\t학사\t개강\n")
        self.planner.import_annual("개강\t2025-04-02\n개강\t2027-04-02\n", True)
        candidate = self.planner.annual_candidates(2027)[0]
        self.assertEqual(candidate["preparation"], "2027-04-04")  # Sunday.
        task = self.planner.decide_annual(candidate, "올해도 진행")
        self.planner.import_annual("교재 계획\t2026-04-20\t학사\t\n")
        self.store.set_setting("workday_override:2027-04-05", "holiday")
        self.assertEqual(self.planner.annual_candidates(2027)[0]["preparation"], "2027-04-04")

        backed_up = self.planner.backup(self.path.parent / "annual-backup.sqlite3")
        restored = self.planner.copy_database(backed_up, self.path.parent / "annual-restore.sqlite3")
        with DesktopStore(restored) as reopened:
            entry = reopened.tasks()[0]
            self.assertIsNone(entry["due"])
            self.assertIsNone(entry["reminder_utc"])
            self.assertEqual(entry["annual_preparation"], "2027-04-04")
            events = calendar_entries(reopened, PlanningStore(reopened), 2027, [entry], date(2027, 4, 1))
            academic_id = reopened._connection.execute("SELECT id FROM academic_event_ids WHERE name=? AND day=?", ("개강", "2027-04-02")).fetchone()[0]
            self.assertEqual(events["2027-04-02"], [("학사", "개강", f"academic:{academic_id}"), ("권장 착수", "교재 계획 · 기준 2027-04-04", task)])
            self.assertFalse(any(kind in ("마감", "예상") for items in events.values() for kind, _, _ in items))

    def test_legacy_annual_conversion_uses_current_evidence_for_missing_preparation_once(self):
        self.planner.import_annual("교재 계획\t2025-04-04\t학사\t\n")
        task = self.planner.decide_annual(self.planner.annual_candidates(2027)[0], "올해도 진행")
        self.store._connection.execute("DROP TABLE annual_preparations")  # Legacy releases stored only the link.
        self.assertIsNone(self.store.tasks()[0]["annual_preparation"])
        self.planner.refresh_today(datetime(2027, 4, 1, 9, tzinfo=KST))
        self.assertEqual(self.store.tasks()[0]["annual_preparation"], "2027-04-04")
        self.planner.import_annual("교재 계획\t2026-04-20\t학사\t\n")
        self.planner.refresh_today(datetime(2027, 4, 1, 10, tzinfo=KST))
        self.assertEqual(self.store.tasks()[0]["id"], task)
        self.assertEqual(self.store.tasks()[0]["annual_preparation"], "2027-04-04")

    def test_cancel_answers_are_retained_as_next_year_evidence_without_suppressing_forecast(self):
        self.planner.import_annual("장학 안내\t2025-03-04\t학사\t개강\n"
                                   "교재 신청\t2025-03-05\t교무\t개강\n")
        self.planner.import_annual("개강\t2025-03-07\n개강\t2026-03-13\n개강\t2027-03-10\n개강\t2027-03-02\n", True)
        answers = {"장학 안내": "올해 해당 없음", "교재 신청": "다시 올 수 있음"}
        unanswered = self.planner.annual_candidates(2027)[0]
        for candidate in self.planner.annual_candidates(2026):
            task = self.planner.decide_annual(candidate, "올해도 진행")
            self.assertTrue(self.planner.archive_task(task, cancel=True))
            self.assertTrue(self.planner.resolve_annual_cancellation(task, candidate["title"] == "교재 신청"))
        next_items = {item["title"]: item for item in self.planner.annual_candidates(2027)}
        self.assertEqual({item["title"]: item["state"] for item in self.planner.annual_candidates(2026)}, answers)
        self.assertEqual({title: item["prior_decision"] for title, item in next_items.items()}, answers)
        self.assertEqual({item["state"] for item in next_items.values()}, {"확인 대기"})
        self.assertEqual({item["evidence_years"] for item in next_items.values()}, {1})
        anchor = next_items["장학 안내"]
        self.assertEqual((anchor["observed_anchor"], anchor["target_anchor"], anchor["anchor_offset"], anchor["preparation"]),
                         ("2025-03-07", "2027-03-10", -3, "2027-03-07"))
        with self.assertRaisesRegex(ValueError, "연간 업무 상태가 변경"):
            self.planner.decide_annual(unanswered, "올해도 진행")

    def test_annual_inbox_matches_the_current_academic_period_and_candidate_year(self):
        from schedule_helper.confirmations import entries, install

        self.store.set_setting("annual_year_basis", "academic")
        self.planner.import_annual("겨울 업무\t2024-01-10\t시설\t\n봄 업무\t2024-04-15\t시설\t\n")
        install(self.store)
        row = next(item for item in self.planner.annual_candidates(2026) if item["title"] == "봄 업무")
        self.planner.decide_annual(row, "올해 해당 없음")
        annual = [item for item in entries(self.store, current=date(2026, 1, 5)) if item["kind"] == "annual"]
        self.assertEqual([(item["title"], item["year"], item["period_year"], item["basis"]) for item in annual],
                         [("겨울 업무", 2026, 2025, "academic"), ("봄 업무", 2025, 2025, "academic")])
        pending = next(item for item in self.planner.annual_candidates(2026) if item["title"] == "겨울 업무")
        self.planner.decide_annual(pending, "아직 모름")
        annual = [item for item in entries(self.store, current=date(2026, 1, 5)) if item["kind"] == "annual"]
        self.assertEqual([item["title"] for item in annual], ["봄 업무"])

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

    def test_500_daily_dates_and_weekly_dates_survive_utc_boundary_backward_clock_and_restore(self):
        start = date(2028, 2, 27)
        end = start + timedelta(days=499)
        expected = {
            "매일 회차": [start + timedelta(days=step) for step in range(500)],
            "매주 회차": [start + timedelta(days=step) for step in range(0, 500, 7)],
        }
        with patch("schedule_helper.planning.today", return_value=start - timedelta(days=1)):
            self.planner.add_recurrence("매일 회차", start, 1)
            self.planner.add_recurrence("매주 회차", start, 7)
        midnight = datetime.combine(end, time.min, KST).astimezone(timezone.utc)
        self.assertEqual(self.planner.refresh_today(midnight - timedelta(microseconds=1)), (571, 0))
        self.assertEqual(self.planner.refresh_today(midnight), (1, 0))
        original = self.store.tasks()
        for title, days in expected.items():
            self.assertEqual([task["due"] for task in original if task["title"] == title],
                             [value.isoformat() for value in days])
        backup = self.planner.backup(self.path.with_name("recurrence-snapshot.sqlite3"))
        with DesktopStore(backup) as restored:
            planner = PlanningStore(restored)
            for offset in (-365, -1, 0):
                self.assertEqual(planner.refresh_today(midnight + timedelta(days=offset)), (0, 0))
                self.assertEqual(restored.tasks(), original)
            self.assertEqual(planner.refresh_today(midnight + timedelta(days=7)), (8, 0))
            self.assertEqual(restored.tasks()[:len(original)], original)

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

    def test_daily_backup_keeps_thirty_calendar_days_and_preserves_manual_snapshots(self):
        start = date(2030, 1, 1)
        self.store.add_manual("백업 전")
        original = self.planner.daily_backup(start)
        self.store.add_manual("같은 날 백업 후")
        self.assertEqual(self.planner.daily_backup(start), original)  # one file per day, replaced with the latest state
        with DesktopStore(original, read_only=True) as snapshot:
            self.assertEqual(len(snapshot.tasks()), 2)
        self.assertEqual(self.planner.daily_backup(start, refresh=False), original)
        manual = self.planner.backup(self.planner.backup_directory / "직접 백업.sqlite3")
        kept = self.planner.daily_backup(start + timedelta(days=1))
        current = self.planner.daily_backup(start + timedelta(days=30))
        self.assertFalse(original.exists())
        self.assertTrue(kept.exists())
        self.assertTrue(manual.exists())
        self.assertTrue(current.exists())
        self.store.set_setting("automatic_backup", "off")
        self.assertIsNone(self.planner.daily_backup(start + timedelta(days=31)))
        self.assertFalse(kept.exists())
        self.assertTrue(manual.exists())

    def test_daily_backup_preserves_last_good_snapshot_if_new_snapshot_runs_out_of_space(self):
        old = self.planner.daily_backup(date(2026, 10, 1))
        original = old.read_bytes()
        with patch.object(self.planner, "backup", side_effect=OSError(errno.ENOSPC, "test disk full")):
            with self.assertRaises(OSError) as caught:
                self.planner.daily_backup(date(2026, 12, 5))
        self.assertEqual(caught.exception.errno, errno.ENOSPC)
        self.assertEqual(old.read_bytes(), original)
        self.assertFalse((self.planner.backup_directory / "automatic-2026-12-05.sqlite3").exists())

    def test_additional_backup_failure_keeps_local_and_previous_extra_snapshot(self):
        root = self.path.parent / "removable"
        root.mkdir()
        root = root.resolve()
        self.planner.set_additional_backup(root)
        first_date = date(2026, 10, 1)
        today = date(2026, 12, 5)
        self.planner.daily_backup(first_date)
        previous = self.planner.additional_backup_directory / "automatic-2026-10-01.sqlite3"
        old_bytes = previous.read_bytes()
        real_copy = self.planner.copy_database

        def copy(source, target):
            if root in target.parents:
                raise OSError(errno.ENOSPC, "test extra disk full")
            return real_copy(source, target)

        with patch.object(self.planner, "copy_database", side_effect=copy):
            with self.assertRaisesRegex(OSError, "추가 자동 백업"):
                self.planner.daily_backup(today)
        self.assertEqual(previous.read_bytes(), old_bytes)
        self.assertTrue((self.planner.backup_directory / "automatic-2026-12-05.sqlite3").is_file())
        self.planner.daily_backup(today)
        self.assertFalse(previous.exists())
        self.assertTrue((self.planner.additional_backup_directory / "automatic-2026-12-05.sqlite3").is_file())

    def test_extraction_only_preserves_evidence_and_unprocessed_drafts_keep_original(self):
        self.store.set_setting("source_retention", "extracted")
        marker = "처리 후 지울 원문"
        evidence = "안내 자료 제출 마감 2030-03-01"
        source = self.store.create_source(marker + "\n" + evidence)
        draft = self.store.create_source("아직 처리하지 않은 원문")
        self.assertTrue(self.store.save_proposals(source, [
            {"title": "안내 자료 제출", "due_date": "2030-03-01", "date_status": "explicit", "date_evidence": evidence}
        ]))
        self.assertEqual(self.store.approve(source, [0]), 1)
        saved = self.store.source(source)
        self.assertIn("추출 결과만", saved["input"])
        self.assertEqual(saved["proposals"][0]["date_evidence"], evidence)
        self.assertEqual(self.store.source(draft)["input"], "아직 처리하지 않은 원문")
        self.assertNotIn(marker.encode(), self.path.read_bytes())

    def test_mixed_history_draft_requires_saved_review_and_applies_once(self):
        key = self.planner.start_history_draft("임의로 작성한 가상 업무 기록입니다.")
        valid = "가상 정산\t2025-05-20\t예산\t\n"
        self.assertTrue(self.planner.save_history_draft(key, valid))
        with self.assertRaises(ValueError):
            self.planner.apply_history_draft(key, valid.replace("정산", "변경된 제목"))
        self.assertEqual(self.planner.annual_candidates(2026), [])
        self.assertEqual(self.planner.apply_history_draft(key, valid), 1)
        self.assertEqual(self.planner.annual_candidates(2026)[0]["title"], "가상 정산")
        with self.assertRaises(ValueError):
            self.planner.apply_history_draft(key, valid)
        self.assertEqual(self.planner.history_drafts(), [])


if __name__ == "__main__":
    unittest.main()
