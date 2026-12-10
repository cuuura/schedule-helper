from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from schedule_helper.academic_impact import acknowledge, pending, review
from schedule_helper.confirmations import entries, install
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import calendar_entries, save_details
from schedule_helper.planning import PlanningStore


class AcademicImpactTests(TestCase):
    def test_at22_move_proposes_related_independent_work_without_mutating_any_actual_deadline(self):
        with TemporaryDirectory() as folder:
            with DesktopStore(Path(folder) / "academic.sqlite3") as store:
                planning = PlanningStore(store)
                install(store)
                old, new = date(2032, 3, 8), date(2032, 3, 15)
                planning.import_annual(f"학기 시작\t{old}", academic=True)
                event = planning.repeat_academic_events()[0]
                linked = store.add_manual("학기 시작 연동 안내", "2032-03-18")
                related = store.add_manual("학기 시작 안내문 검토", "2032-03-18")
                independent = store.add_manual("연구비 정산", "2032-03-18")
                closed = store.add_manual("학기 시작 기록 작성", "2032-03-18")
                row = next(task for task in store.tasks() if task["id"] == linked)
                save_details(store, row, row["title"], row["due"], {
                    "condition": "", "completion_check": "", "priority": 0,
                    "lead_days": 1, "anchor_event_id": event["id"],
                }, "")
                self.assertTrue(store.set_status(closed, "끝남"))
                self.assertTrue(planning.move_academic_event(event["id"], old, new))
                proposed = [item for item in entries(store, current=new) if item["kind"] == "academic_impact"]
                # P6: a task tied to the event keeps following its start day, and its deadline is now proposed (never moved) too
                self.assertEqual(sorted(item["task_id"] for item in proposed), sorted([related, linked]))
                from schedule_helper.academic_impact import review
                shifted = review(store, next(item["target"] for item in proposed if item["task_id"] == linked))
                self.assertEqual((shifted["due"], shifted["proposed_due"]), ("2032-03-18", "2032-03-25"))
                self.assertIsNone(review(store, next(item["target"] for item in proposed if item["task_id"] == related))["proposed_due"])
                actuals = {task["id"]: (task["due"], task["status"]) for task in store.tasks()}
                self.assertEqual(actuals, {linked: ("2032-03-18", "할 일"), related: ("2032-03-18", "할 일"),
                                           independent: ("2032-03-18", "할 일"), closed: ("2032-03-18", "끝남")})
                calendar = calendar_entries(store, planning, 2032, store.tasks(), new)
                self.assertIn(("권장 착수", row["title"], linked), calendar["2032-03-12"])

    def test_saved_condition_review_persists_and_new_move_supersedes_the_old_proposal(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "academic.sqlite3"
            old, new, latest = date(2032, 3, 8), date(2032, 3, 15), date(2032, 3, 22)
            with DesktopStore(path) as store:
                planning = PlanningStore(store)
                planning.import_annual(f"학생 등록\t{old}", academic=True)
                event = planning.repeat_academic_events()[0]
                task_id = store.add_manual("명단 전달", "2032-03-30")
                task = store.tasks()[0]
                save_details(store, task, task["title"], task["due"], {
                    "condition": "학생 등록 전에 명단 승인", "completion_check": "", "priority": 0, "lead_days": 0,
                }, "")
                self.assertTrue(planning.move_academic_event(event["id"], old, new))
                original_review = pending(store)[0]["id"]
            with DesktopStore(path) as store:
                self.assertEqual(review(store, original_review)["evidence"], "condition")
                planning = PlanningStore(store)
                self.assertFalse(planning.move_academic_event(event["id"], old, latest))
                self.assertTrue(planning.move_academic_event(event["id"], new, latest))
                self.assertFalse(acknowledge(store, original_review))
                renewed = pending(store)
                self.assertEqual([(item["task_id"], item["old_day"], item["new_day"]) for item in renewed],
                                 [(task_id, "2032-03-15", "2032-03-22")])
                self.assertTrue(acknowledge(store, renewed[0]["id"]))
                self.assertEqual(pending(store), [])
                self.assertEqual(store.tasks()[0]["due"], "2032-03-30")

    def test_dashboard_review_opens_task_without_automatically_applying_or_dismissing_the_suggestion(self):
        try:
            from PySide6.QtCore import QTimer, Qt
            from PySide6.QtWidgets import QApplication, QMessageBox
            from schedule_helper.desktop import Workspace
        except ModuleNotFoundError:
            self.skipTest("PySide6가 설치되어 있지 않습니다.")
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "academic.sqlite3") as store:
            plan = PlanningStore(store)
            old, new = date(2032, 3, 8), date(2032, 3, 15)
            plan.import_annual(f"학기 시작\t{old}", academic=True)
            event = plan.repeat_academic_events()[0]
            task_id = store.add_manual("학기 시작 준비물 확인", "2032-03-18")
            self.assertTrue(plan.move_academic_event(event["id"], old, new))
            window = Workspace(store)
            self.addCleanup(window.close)
            window.navigate("확인함")
            window.refresh()
            label = next(index for index, item in enumerate(window.review_items) if item["kind"] == "academic_impact")
            row = next(window.entries.item(index) for index in range(window.entries.count())
                       if window.entries.item(index).data(Qt.UserRole) == f"review/{label}")

            observed = []
            def click(caption):
                box = app.activeModalWidget()
                if isinstance(box, QMessageBox):
                    observed.append(box.informativeText())
                    button = next((button for button in box.buttons() if button.text() == caption), None)
                    if button:
                        button.click()
                    else:
                        box.reject()

            with patch.object(window, "detail") as detail:
                QTimer.singleShot(0, lambda: click("업무 상세…"))
                window.open_row(row)
                detail.assert_called_once_with(task_id)
            self.assertIn("현재 실제 마감 2032/3/18(목)", observed[0])
            self.assertEqual(len(pending(store)), 1)
            QTimer.singleShot(0, lambda: click("검토 완료"))
            window.open_row(row)
            self.assertEqual(pending(store), [])
            self.assertEqual(store.tasks()[0]["due"], "2032-03-18")
            window.close()
