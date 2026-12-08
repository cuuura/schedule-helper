from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from schedule_helper.annual_intake import options
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, ReminderRuntime, _signals, read_workday_calendar
from schedule_helper.operations import save_details
from schedule_helper.planning import PlanningStore


class AnnualIntakeTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "annual.sqlite3")
        self.addCleanup(self.store.close)
        self.planning = PlanningStore(self.store)

    def material(self, title):
        source = self.store.create_source(f"공문번호: 교무-512\n발신처: 교무실\n시행일: 2026-12-05\n{title}")
        self.store.save_proposals(source, [{"title": title, "due_date": None, "date_status": "none", "date_evidence": None}])
        return source

    def test_a_clear_official_input_reuses_an_already_converted_annual_task(self):
        title = "교육과정 변경안 제출"
        self.planning.import_annual(f"{title}\t2025-12-07\t학사\t")
        candidate = self.planning.annual_candidates(2026)[0]
        task = self.planning.decide_annual(candidate, "올해도 진행")
        self.assertIsNotNone(self.store.tasks()[0]["annual_preparation"])
        source = self.material(title)
        self.assertEqual(self.store.approve(source, [0], {0: "2026-12-20"}), 1)
        actual = self.store.tasks()
        self.assertEqual(len(actual), 1)
        self.assertEqual(actual[0]["id"], task)
        self.assertEqual(actual[0]["due"], "2026-12-20")
        self.assertIsNone(actual[0]["annual_preparation"])
        self.assertEqual([item["id"] for item in self.store.linked_sources(task)], [source])

    def test_confirmed_input_moves_unconverted_forecast_and_suppresses_recovery_signal(self):
        title = "교재 결과보고"
        self.planning.import_annual(f"{title}\t2025-12-18\t학사\t")
        source = self.material(title)
        self.assertEqual(self.store.approve(source, [0], {0: "2026-12-20"}), 1)
        self.planning.refresh_today(datetime(2026, 12, 8, 9))
        task = self.store.tasks()[0]
        self.assertEqual(task["due"], "2026-12-20")
        self.assertIsNone(task["annual_preparation"])
        candidate = self.planning.annual_candidates(2026)[0]
        self.assertEqual((candidate["state"], candidate["task_id"]), ("올해도 진행", task["id"]))
        signal_names = [item.detail for item in _signals(task, "normal", read_workday_calendar(self.store))]
        self.assertEqual(signal_names, ["12/20(일) 마감 · 시각 미명시"])  # AL-12: a Sunday deadline is announced on the Friday before

    def test_existing_actual_deadline_change_requires_explicit_forecast_selection(self):
        title = "학사 계획 제출"
        self.planning.import_annual(f"{title}\t2025-12-18\t학사\t")
        identifier = self.planning.decide_annual(self.planning.annual_candidates(2026)[0], "올해도 진행")
        task = self.store.tasks()[0]
        save_details(self.store, task, title, "2026-12-18", {
            "condition": "", "completion_check": "", "priority": 0, "lead_days": 0,
        }, "학사")
        source = self.material(title)
        with self.assertRaisesRegex(ValueError, "후보"):
            self.store.approve(source, [0], {0: "2026-12-20"})
        self.assertEqual(self.store.tasks()[0]["due"], "2026-12-18")
        choice = options(self.store, source, title, "2026-12-20", position=0)[0]
        self.assertFalse(choice["clear"])
        self.assertEqual(self.store.approve(source, [0], {0: "2026-12-20"},
                                           annual_choices={0: choice["token"]}), 1)
        self.assertEqual([(row["id"], row["due"]) for row in self.store.tasks()], [(identifier, "2026-12-20")])

    def test_converting_forecast_removes_its_snooze_but_keeps_personal_snooze(self):
        for category, annual_snoozed in (("학사", True), ("사업", False)):
            title = category + " 공문 결과 제출"
            self.planning.import_annual(f"{title}\t2025-12-07\t{category}\t")
            candidate = next(item for item in self.planning.annual_candidates(2026) if item["title"] == title)
            task = self.planning.decide_annual(candidate, "올해도 진행")
            runtime = ReminderRuntime(self.store, object(), clock=lambda: datetime(2026, 12, 7, 9, tzinfo=KST))
            runtime.snooze(task, annual_preparation=annual_snoozed)
            self.assertEqual(self.store.approve(self.material(title), [0]), 1)
            saved = self.store._connection.execute("SELECT 1 FROM notification_snoozes WHERE task_id=?", (task,)).fetchone()
            self.assertEqual(saved is not None, not annual_snoozed)

    def test_two_candidates_in_native_review_require_selection_and_preserve_unselected_forecast(self):
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QApplication
            from schedule_helper.qt_input import QuickInput
        except ModuleNotFoundError:
            self.skipTest("PySide6가 설치되어 있지 않습니다.")
        app = QApplication.instance() or QApplication([])
        title = "접수 결과 검토"
        self.planning.import_annual(f"{title}\t2025-12-07\t학사\t\n{title}\t2025-12-08\t사업\t")
        source = self.material(title)
        self.assertEqual(len(options(self.store, source, title, None, position=0)), 2)
        with self.assertRaisesRegex(ValueError, "후보"):
            self.store.approve(source, [0])
        self.assertEqual(self.store.tasks(), [])
        from schedule_helper.qt_common import ManualFields
        popup = QuickInput(self.store, source_id=source)
        fields = ManualFields((title, None))
        fields.extra = {"due_time": None, "category": None, "importance": 0}
        with patch("schedule_helper.qt_input.manual_fields", return_value=fields), \
                patch.object(popup, "_confirm_registration", return_value=True):
            with patch("PySide6.QtWidgets.QInputDialog.getItem", return_value=("", False)):
                popup.manual_task()
            self.assertEqual(self.store.tasks(), [])
            self.assertEqual(self.store.source(source)["state"], "ready")

            def select(*arguments):
                return arguments[3][2], True

            with patch("PySide6.QtWidgets.QInputDialog.getItem", side_effect=select):
                popup.manual_task()
        self.assertEqual(len(self.store.tasks()), 1)
        states = {item["state"] for item in self.planning.annual_candidates(2026)}
        self.assertEqual(states, {"올해도 진행", "확인 대기"})
        popup.deleteLater()
        app.processEvents()
