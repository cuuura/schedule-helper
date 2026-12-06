import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QSignalBlocker, Qt
    from PySide6.QtWidgets import QApplication
    from schedule_helper.desktop import Workspace
except ImportError:
    QApplication = None

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class AnnualReviewWindowTests(TestCase):
    def test_inbox_reopens_current_basis_and_exact_target_with_anchor_and_prior_answer(self):
        app = QApplication.instance() or QApplication([])
        current = date(2026, 1, 8)
        with TemporaryDirectory() as temp, DesktopStore(Path(temp) / "annual.db") as store, \
                mock.patch("schedule_helper.planning.today", return_value=current), \
                mock.patch("schedule_helper.desktop.today", return_value=current):
            planning = PlanningStore(store)
            store.set_setting("annual_year_basis", "fiscal")
            planning.set_annual_start_month("fiscal", 10)
            planning.import_annual("입학 자료 안내\t2024-01-10\t학사\t입학식\n")
            planning.import_annual("입학식\t2024-01-14\n입학식\t2025-01-20\n입학식\t2026-01-24\n", True)
            task_id = planning.decide_annual(planning.annual_candidates(2025)[0], "올해도 진행")
            planning.archive_task(task_id, cancel=True)
            planning.resolve_annual_cancellation(task_id, True)

            window = Workspace(store)
            window.clock.stop()
            try:
                window.show()
                panel = window.plan_panel
                with QSignalBlocker(panel.year_basis), QSignalBlocker(panel.year):
                    panel.year_basis.setCurrentIndex(panel.year_basis.findData("calendar"))
                    panel.year.setValue(2023)
                panel.show_tab("repeat")
                window.navigate("확인함")
                app.processEvents()
                review = window.review_items[0]
                self.assertEqual((review["year"], review["period_year"], review["basis"]), (2026, 2025, "fiscal"))
                window.open_row(window.entries.item(0))
                selected = panel.annual.item(panel.annual.currentRow(), 0).data(Qt.ItemDataRole.UserRole)
                self.assertEqual(window.section, "연간 업무")
                self.assertEqual((panel.year.value(), panel.year_basis.currentData()), (2025, "fiscal"))
                self.assertEqual((selected["title"], selected["year"]), ("입학 자료 안내", 2026))
                self.assertIn("1/20(화) · 12일 남음 · D-4", panel.annual.item(panel.annual.currentRow(), 3).text())
                for value in ("2024-01-10", "2024-01-14", "2026-01-24", "2025", "다시 올 수 있음"):
                    self.assertIn(value, panel.annual_evidence.text())
                panel.refresh()
                self.assertIn("예상 착수 1/20(화)", panel.annual_evidence.text())
            finally:
                window.close()
