from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest import TestCase, mock, skipIf

from schedule_helper.desktop_store import DesktopStore

try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QTextEdit
    from schedule_helper.desktop import Workspace
except ImportError:
    QApplication = None


@skipIf(QApplication is None, "Qt requires PySide6")
class MaterialsInboxTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["schedule-materials-inbox", "-platform", "offscreen"])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "workspace.sqlite3"
        self.store = DesktopStore(self.database)
        self.addCleanup(self.store.close)

    def open_inbox(self):
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        window.navigate("미처리 자료함")
        window.show()
        self.app.processEvents()
        return window

    def wait_for_analysis(self, predicate):
        finish = monotonic() + 5
        while not predicate() and monotonic() < finish:
            QTest.qWait(10)
        self.assertTrue(predicate(), "The analysis did not reach the expected state.")

    def test_excluded_source_can_be_read_after_restart_without_opening_processing(self):
        ordinary = self.store.create_source("새로 붙여넣은 자료")
        document = {"file_name": "운영 계획.pdf", "data": b"sample", "status": "partial",
                    "extracted_text": "읽을 수 있는 본문", "detail": "마지막 페이지 판독 불가"}
        excluded = self.store.create_source(documents=[document], memo="확인 메모")
        self.assertTrue(self.store.dismiss_source(excluded))
        deleted = self.store.create_source("영구 삭제된 자료")
        self.assertTrue(self.store.dismiss_source(deleted))
        self.store._connection.execute(
            "INSERT INTO ai_deleted_sources(request_id,deleted_utc) VALUES (?,?)",
            (deleted, "2026-12-05T09:00:00+00:00"),
        )

        self.assertEqual([row["id"] for row in self.store.sources()], [ordinary])
        self.store.close()
        self.store = DesktopStore(self.database)
        self.addCleanup(self.store.close)
        window = self.open_inbox()
        inbox = window.inbox
        self.assertEqual(inbox.filters.tabText(0), "미처리 1")
        self.assertEqual(inbox.filters.tabText(3), "제외함 1")
        inbox.filters.setCurrentIndex(3)
        self.assertEqual(inbox.rows.count(), 1)
        item = inbox.rows.item(0)
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), excluded)
        self.assertTrue(item.text().startswith("운영 계획.pdf"))
        inbox.rows.setCurrentItem(item)
        window.refresh()
        self.assertEqual(inbox.selected_id(), excluded)
        self.assertTrue(inbox.read.isEnabled())
        self.assertFalse(inbox.process.isVisible())

        preview = {}

        def close_preview():
            dialog = QApplication.activeModalWidget()
            if dialog is not None:
                try:
                    edit = dialog.findChild(QTextEdit)
                    preview.update(title=dialog.windowTitle(), readonly=edit.isReadOnly(), text=edit.toPlainText())
                finally:
                    dialog.reject()

        with mock.patch.object(window, "open_input") as open_input:
            QTimer.singleShot(0, close_preview)
            inbox.read.click()
            open_input.assert_not_called()
        self.assertEqual(preview["title"], "제외한 자료 원본")
        self.assertTrue(preview["readonly"])
        for value in ("확인 메모", "운영 계획.pdf", "읽을 수 있는 본문", "마지막 페이지 판독 불가"):
            self.assertIn(value, preview["text"])
        self.assertEqual(self.store.source(excluded)["state"], "dismissed")
        self.assertEqual(self.store.tasks(), [])

        inbox.filters.setCurrentIndex(0)
        inbox.rows.setCurrentRow(0)
        QTest.keyClick(inbox.rows, Qt.Key.Key_Return)
        self.addCleanup(window.dialog.close)
        self.assertEqual(window.dialog.source_id, ordinary)
        self.assertEqual(window.dialog.original.toPlainText(), "새로 붙여넣은 자료")
        self.assertIsNone(window.dialog.attempt)

    def test_running_and_retry_filters_follow_real_analysis_and_keep_selection(self):
        ident = self.store.create_source("재시도할 공문")
        self.store.create_source("다른 자료")
        window = self.open_inbox()
        inbox = window.inbox
        inbox.rows.setCurrentRow(1)
        inbox.process.click()
        quick = window.dialog
        self.addCleanup(quick.close)
        self.assertEqual(quick.source_id, ident)
        self.assertEqual(inbox.filters.tabText(1), "분석 중 0")
        started, release = Event(), Event()

        def engine(text, images, *, cancel):
            started.set()
            release.wait(5)
            raise ValueError("분석 실패")

        quick.engine = engine
        with mock.patch("schedule_helper.qt_input.session_block_reason", return_value=None):
            try:
                quick.analyze_button.click()
                self.wait_for_analysis(started.is_set)
                self.assertEqual(inbox.filters.tabText(0), "미처리 2")
                self.assertEqual(inbox.filters.tabText(1), "분석 중 1")
                self.assertEqual(inbox.selected_id(), ident)
                inbox.filters.setCurrentIndex(1)
                self.assertEqual(inbox.rows.count(), 1)
                self.assertEqual(inbox.selected_id(), ident)
                self.assertIn("분석 중", inbox.rows.currentItem().text())
            finally:
                release.set()
            self.wait_for_analysis(lambda: quick.attempt is None)

            self.assertEqual(inbox.filters.tabText(1), "분석 중 0")
            self.assertEqual(inbox.filters.tabText(2), "재시도 대기 1")
            self.assertEqual(inbox.rows.count(), 0)
            inbox.filters.setCurrentIndex(2)
            self.assertEqual(inbox.rows.count(), 1)
            self.assertEqual(inbox.rows.item(0).data(Qt.ItemDataRole.UserRole), ident)

            started.clear()
            release.clear()
            try:
                quick.analyze_button.click()
                self.wait_for_analysis(started.is_set)
                self.assertEqual(inbox.filters.tabText(1), "분석 중 1")
                self.assertEqual(inbox.filters.tabText(2), "재시도 대기 0")
                quick.cancel_button.click()
                self.assertEqual(inbox.filters.tabText(1), "분석 중 1")
            finally:
                release.set()
            self.wait_for_analysis(lambda: quick.attempt is None)

        self.assertEqual(inbox.filters.tabText(1), "분석 중 0")
        self.assertEqual(inbox.filters.tabText(2), "재시도 대기 1")
        self.assertEqual(self.store.source(ident)["state"], "pending")
        self.assertEqual(self.store.tasks(), [])
