"""Bundle B: 날짜 바꿔 등록 (decide_annual start/due), the 확인함 annual action area, the import menu wording."""
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QToolButton, QWidget

from schedule_helper import planning_ui
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import _signals, read_workday_calendar
from schedule_helper.planning import PlanningStore, annual_start_choices

from ui_ids import button, nav_action


def yes():
    return mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)


class AnnualDateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "dates.sqlite3")
        self.addCleanup(self.store.close)
        self.planner = PlanningStore(self.store)
        self.planner.import_annual("장학금 안내\t2024-03-04\t학생 지원\t개강\n"
                                   "장학금 안내\t2025-03-06\t학생 지원\t개강\n")
        self.planner.import_annual("개강\t2025-03-03\n개강\t2026-03-02\n", True)
        self.candidate = self.planner.annual_candidates(2026)[0]

    def test_registering_with_dates_keeps_the_forecast_and_records_one_decision(self):
        task = self.planner.decide_annual(self.candidate, "올해도 진행", date(2026, 3, 9), date(2026, 3, 20))
        row = next(item for item in self.store.tasks() if item["id"] == task)
        self.assertEqual(row["due"], "2026-03-20")
        self.assertEqual(self.planner.rows("SELECT preparation_date FROM annual_preparations WHERE task_id=?", (task,)),
                         [{"preparation_date": "2026-03-09"}])
        self.assertEqual(self.planner.rows("SELECT state,task_id FROM annual_decisions"),
                         [{"state": "올해도 진행", "task_id": task}])
        after = self.planner.annual_candidates(2026)[0]
        self.assertEqual((after["state"], after["preparation"]), ("올해도 진행", "2026-03-09"))

    def test_start_only_leaves_the_task_without_a_deadline_and_bad_input_is_refused(self):
        with self.assertRaises(ValueError):
            self.planner.decide_annual(self.candidate, "올해도 진행", date(2026, 3, 9), date(2026, 3, 8))
        with self.assertRaises(ValueError):
            self.planner.decide_annual(self.candidate, "아직 모름", date(2026, 3, 9))
        self.assertEqual(self.planner.rows("SELECT * FROM annual_decisions"), [])
        task = self.planner.decide_annual(self.candidate, "올해도 진행", date(2026, 3, 9))
        self.assertIsNone(next(item for item in self.store.tasks() if item["id"] == task)["due"])

    def test_stale_candidate_is_still_refused_with_dates(self):
        stale = dict(self.candidate, observed="2020-01-01")
        with self.assertRaises(ValueError):
            self.planner.decide_annual(stale, "올해도 진행", date(2026, 3, 9))

    def test_quick_choices(self):
        choices = dict(annual_start_choices(self.candidate))
        self.assertEqual(choices["작년 같은 날짜"], date(2026, 3, 6))
        weekday = date(2025, 3, 6).weekday()
        self.assertEqual(choices["작년 같은 요일"].weekday(), weekday)
        self.assertLessEqual(abs((choices["작년 같은 요일"] - date(2026, 3, 6)).days), 3)
        self.assertEqual(choices["학사 기준 간격 (개강 D+3)"], date(2026, 3, 5))
        plain = PlanningStore(self.store)
        self.assertEqual(len(annual_start_choices(dict(self.candidate, anchor="", anchor_offset=None))), 2)
        self.assertIsNotNone(plain)

    def test_no_start_cue_for_a_task_converted_after_its_start_day(self):
        task = self.planner.decide_annual(self.candidate, "올해도 진행")
        with self.store._write() as db:
            db.execute("UPDATE tasks SET created_at='2026-03-10T01:00:00+00:00' WHERE id=?", (task,))
        row = next(item for item in self.store.tasks() if item["id"] == task)
        calendar = read_workday_calendar(self.store)
        self.assertEqual([s for s in _signals(row, "normal", calendar) if s.detail == "권장 착수일 도래"], [])
        with self.store._write() as db:
            db.execute("UPDATE tasks SET created_at='2026-03-01T01:00:00+00:00' WHERE id=?", (task,))
        row = next(item for item in self.store.tasks() if item["id"] == task)
        self.assertEqual(len([s for s in _signals(row, "normal", calendar) if s.detail == "권장 착수일 도래"]), 1)


class AnnualUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "ui.sqlite3")
        self.planner = PlanningStore(self.store)
        year = date.today().year
        for title in ("장학금 안내", "시설 점검"):
            self.planner.import_annual(f"{title}\t{year - 1}-01-05\t교무\t\n")
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.window.resize(1400, 820)
        self.window.show()
        self.addCleanup(self.store.close)
        self.addCleanup(self.window.close)

    def test_import_menu_label_and_tips(self):
        self.window.navigate("연간 업무")
        menu = self.window.plan_panel.findChild(QToolButton, "plan.annual.transfer").menu()
        self.assertEqual([a.text() for a in menu.actions()],
                         ["학사일정 가져오기", "문서에서 일지 가져오기(직접 확인하며)…", "TSV 양식 저장"])
        self.assertTrue(menu.toolTipsVisible())
        self.assertIn("한글·Word·PDF·엑셀", menu.actions()[1].toolTip())
        self.assertTrue(all(a.toolTip() and a.statusTip() for a in menu.actions()))

    def test_annual_tab_dates_button_and_bulk(self):
        self.window.navigate("연간 업무")
        panel = self.window.plan_panel
        dates = button(panel, "plan.annual.dates")
        panel.annual.selectRow(0)
        self.assertTrue(dates.isEnabled())
        panel.annual.selectAll()
        self.app.processEvents()
        self.assertFalse(dates.isEnabled())
        self.assertEqual(len(panel._selected_annuals()), 2)
        with yes():
            panel._annual_decision("올해도 진행")
        self.assertIn("2건 전환", panel.feedback.text())
        self.assertEqual(len(self.store.tasks()), 2)

    def test_annual_tab_dates_dialog_registers_with_the_chosen_dates(self):
        self.window.navigate("연간 업무")
        panel = self.window.plan_panel
        panel.annual.selectRow(0)
        item = panel._selected_annuals()[0]
        start = date.fromisoformat(item["preparation"]) + timedelta(days=1)
        due = start + timedelta(days=5)
        with mock.patch.object(planning_ui, "ask_annual_dates", return_value=(start, due)):
            panel._annual_decision("날짜 바꿔 등록")
        task = next(t for t in self.store.tasks() if t["title"] == item["title"])
        self.assertEqual(task["due"], due.isoformat())

    def test_dialog_quick_choice_and_past_date(self):
        item = self.planner.annual_candidates(date.today().year)[0]
        seen = {}

        def run(dialog):
            seen["quick"] = [b.text() for b in dialog.findChildren(QPushButton) if b.objectName() == "annual.dates.quick"]
            seen["start"] = dialog.findChild(QWidget, "annual.dates.start")
            dialog.findChildren(QPushButton, "annual.dates.quick")[0].click()
            seen["start"].setDate(QDate(2000, 1, 3))  # past: confirmed to become today
            return 0

        from PySide6.QtWidgets import QDialog, QDialogButtonBox
        with mock.patch.object(QDialog, "exec", lambda d: (
                run(d), d.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click(),
                d.result())[-1]), yes():
            result = planning_ui.ask_annual_dates(self.window, item)
        self.assertGreaterEqual(len(seen["quick"]), 2)
        self.assertEqual(result, (planning_ui._today(), None))

    def test_review_row_opens_annual_area_and_acts(self):
        nav_action(self.window, "review").trigger()
        self.app.processEvents()
        rows = [i for i, r in enumerate(self.window.review_items) if r["kind"] == "annual"]
        self.assertEqual(len(rows), 2)
        self.window.entries.setCurrentRow(rows[0])
        self.app.processEvents()
        area = self.window.review_actions
        self.assertTrue(area.body.isVisibleTo(area))
        for name in ("proceed", "dates", "later", "skip", "open"):
            self.assertTrue(button(area, f"review.annual.{name}").isVisibleTo(area), name)
        title = self.window.review_items[rows[0]]["title"]
        with yes():
            button(area, "review.annual.proceed").click()
        self.assertTrue(any(t["title"] == title for t in self.store.tasks()))
        self.assertEqual(len([r for r in self.window.review_items if r["kind"] == "annual"]), 1)

    def test_review_annual_stale_and_open_link_and_menu(self):
        nav_action(self.window, "review").trigger()
        self.app.processEvents()
        row = next(i for i, r in enumerate(self.window.review_items) if r["kind"] == "annual")
        self.window.entries.setCurrentRow(row)
        self.app.processEvents()
        review = self.window.review_items[row]
        # decided elsewhere (the 연간 업무 tab) after the area opened: the expected evidence is stale
        item = next(c for c in self.planner.annual_candidates(review["year"]) if c["title"] == review["title"])
        self.planner.decide_annual(item, "올해 해당 없음")
        area = self.window.review_actions
        button(area, "review.annual.later").click()
        self.app.processEvents()
        self.assertIn("변경되었습니다", self.window.findChild(QWidget, "review.actions.status").text())
        self.assertEqual(self.planner.rows("SELECT state FROM annual_decisions"), [{"state": "올해 해당 없음"}])
        self.window.refresh()
        self.app.processEvents()
        self.assertNotIn(review["title"], [r["title"] for r in self.window.review_items])
        # link and context menu
        row = next(i for i, r in enumerate(self.window.review_items) if r["kind"] == "annual")
        self.window.entries.setCurrentRow(row)
        self.app.processEvents()
        from schedule_helper.qt_list_menu import build_review_menu, review_ident
        ident = self.window.entries.item(row).data(Qt.ItemDataRole.UserRole)
        menu = build_review_menu(self.window, ident)
        self.assertEqual([a.text() for a in menu.actions() if a.text()],
                         ["올해도 진행", "날짜 바꿔 등록…", "나중에", "올해 해당 없음", "연간 업무 탭에서 보기"])
        button(self.window.review_actions, "review.annual.open").click()
        self.assertEqual(self.window.section, "연간 업무")


if __name__ == "__main__":
    unittest.main()
