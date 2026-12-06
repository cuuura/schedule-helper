import os
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from schedule_helper.desktop import Workspace
except ImportError:
    QApplication = None

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import today


from ui_ids import plan_tab


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class WaitingReviewWindowTests(TestCase):
    def test_dashboard_waiting_action_shows_local_time_on_board_and_opens_review(self):
        app = QApplication.instance() or QApplication([])
        due = today() - timedelta(days=1)
        with TemporaryDirectory() as temp, DesktopStore(Path(temp) / "waiting.db") as store:
            ident = store.add_manual("수업 결재 확인")
            window = Workspace(store)
            window.clock.stop()
            try:
                window.show()
                with mock.patch("PySide6.QtWidgets.QInputDialog.getText",
                                return_value=(f"{due.isoformat()} 09:00", True)):
                    window.wait_task(ident)
                app.processEvents()
                active = window._dashboard_board_rows["기다리는 중"].item(0)
                self.assertIn("09:00 재확인", active.data(Qt.ItemDataRole.AccessibleDescriptionRole))
                window.navigate("확인함")
                app.processEvents()
                self.assertEqual(window.review_items[0]["kind"], "waiting")
                self.assertIn("09:00", window.review_items[0]["caption"])
                window.open_row(window.entries.item(0))
                table = window.plan_panel.waiting
                self.assertEqual(plan_tab(window), "waiting")
                self.assertEqual(table.item(table.currentRow(), 1).text(), f"{due.isoformat()} 09:00")
            finally:
                window.close()
