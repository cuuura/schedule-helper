"""PHASE 4 (SN-21, SN-24): archive actions live in the records view 보관된 업무; 업무 기록 has no sub-tabs."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore

from ui_ids import PLAN_TABS, nav_action, plan_tab

ARCHIVED = "보관된 업무"


class RecordsArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "archive.db")
        self.addCleanup(self.store.close)
        self.planner = PlanningStore(self.store)
        self.marker = "보관 시험 원본 자료"
        source = self.store.create_source(self.marker)
        self.store.save_proposals(source, [{"title": "보관 시험 업무", "due_date": None, "date_status": "none",
                                            "date_evidence": None}])
        self.assertEqual(self.store.approve(source, [0]), 1)
        self.task = self.store.tasks()[0]["id"]
        self.source = source
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.window.resize(1240, 820)
        self.window.show()
        self.addCleanup(self.delete, self.window)
        nav_action(self.window, "records").trigger()
        self.panel = self.window.plan_panel
        self.app.processEvents()

    def delete(self, widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def button(self, name):
        found = self.window.findChildren(QPushButton, name)
        self.assertEqual(len(found), 1, name)
        return found[0]

    def open_archive(self):
        self.panel.record_kind.setCurrentText(ARCHIVED)
        self.app.processEvents()

    def test_records_has_no_subtabs_and_archive_tab_is_gone(self):
        self.assertNotIn("archive", PLAN_TABS)
        self.assertEqual(self.window.findChildren(QWidget, "planTab.archive"), [])
        self.assertEqual(plan_tab(self.window), "records")
        self.assertFalse(self.panel.tabs.tabBar().isVisible())
        nav_action(self.window, "annual").trigger()
        self.app.processEvents()
        self.assertTrue(self.panel.tabs.tabBar().isVisible())
        nav_action(self.window, "records").trigger()
        self.assertFalse(self.panel.tabs.tabBar().isVisible())

    def test_view_selector_offers_archived_tasks_after_the_existing_views(self):
        items = [self.panel.record_kind.itemText(i) for i in range(self.panel.record_kind.count())]
        self.assertEqual(items, ["업무 기록", "변경 이력", "업무 자료 검색", "기간 보고", ARCHIVED])

    def test_archive_time_is_shown_as_korean_local_time(self):
        from schedule_helper.planning_ui import kst_minutes
        self.assertEqual(kst_minutes("2026-12-06T05:30:12.1234560Z"), "2026-12-06 14:30")
        self.assertEqual(kst_minutes("2026-12-06T16:30:00Z"), "2026-12-07 01:30")  # UTC+9 crosses midnight
        self.assertEqual(kst_minutes(None), "")
        self.assertEqual(kst_minutes("not a time"), "not a time")
        self.assertTrue(self.planner.archive_task(self.task))
        self.open_archive()
        shown = self.panel.archive.item(0, 1).text()
        self.assertRegex(shown, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
        self.assertEqual(shown, kst_minutes(self.planner.archived()[0]["archived_utc"]))

    def test_archive_view_shows_the_table_and_only_its_actions(self):
        self.assertTrue(self.planner.archive_task(self.task))
        self.open_archive()
        self.assertTrue(self.panel.archive.isVisible())
        self.assertFalse(self.panel.records.isVisible())
        self.assertEqual(self.panel.archive.rowCount(), 1)
        self.assertEqual(self.panel.archive.item(0, 0).text(), "보관 시험 업무")
        for name in ("records.archiveTask", "records.archiveRestore", "records.archiveDeleteSources"):
            self.assertTrue(self.button(name).isVisible(), name)
        self.assertFalse(self.panel.term.isVisible())
        self.panel.record_kind.setCurrentText("업무 기록")
        self.assertTrue(self.panel.records.isVisible())
        self.assertFalse(self.panel.archive.isVisible())
        self.assertFalse(self.button("records.archiveRestore").isVisible())

    def test_archive_restore_returns_the_task_to_the_active_list(self):
        self.assertTrue(self.planner.archive_task(self.task))
        self.assertEqual(self.store.tasks(), [])
        self.open_archive()
        self.button("records.archiveRestore").click()  # nothing selected: no change
        self.assertEqual(self.panel.archive.rowCount(), 1)
        self.panel.archive.selectRow(0)
        self.button("records.archiveRestore").click()
        self.assertEqual(self.panel.archive.rowCount(), 0)
        self.assertEqual([t["id"] for t in self.store.tasks()], [self.task])

    def test_archiving_from_the_view_uses_the_task_chooser_and_refreshes_the_table(self):
        self.open_archive()
        with patch.object(self.panel, "_choose_task", return_value=(self.task, None, None, None)):
            self.button("records.archiveTask").click()
        self.assertEqual(self.panel.archive.rowCount(), 1)
        self.assertEqual(self.store.tasks(), [])

    def test_delete_sources_asks_first_and_cancel_keeps_the_original(self):
        self.assertTrue(self.planner.archive_task(self.task))
        self.open_archive()
        self.panel.archive.selectRow(0)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as ask:
            self.button("records.archiveDeleteSources").click()
            ask.assert_called_once()
            self.assertIn("원본 1건을 삭제", ask.call_args.args[2])
        self.assertIsNotNone(self.store.source(self.source))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.button("records.archiveDeleteSources").click()
        self.assertIsNone(self.store.source(self.source))
        self.assertEqual(self.panel.feedback.text(), "선택한 원본을 정리했습니다.")

    def test_archive_table_is_current_when_the_view_is_opened_after_a_background_change(self):
        self.open_archive()
        self.assertEqual(self.panel.archive.rowCount(), 0)
        self.panel.record_kind.setCurrentText("업무 기록")
        self.assertTrue(self.planner.archive_task(self.task))
        self.open_archive()
        self.assertEqual(self.panel.archive.rowCount(), 1)

    def test_selected_view_survives_leaving_and_returning_to_records(self):
        self.open_archive()
        nav_action(self.window, "annual").trigger()
        nav_action(self.window, "records").trigger()
        self.app.processEvents()
        self.assertEqual(self.panel.record_kind.currentText(), ARCHIVED)
        self.assertTrue(self.panel.archive.isVisible())


if __name__ == "__main__":
    unittest.main()
