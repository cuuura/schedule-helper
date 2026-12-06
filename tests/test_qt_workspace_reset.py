"""Workspace reset follows one native approval in the confirmation inbox."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit, QPushButton
except ImportError:
    QApplication = None


from ui_ids import nav_action, show_settings_category


@skipIf(QApplication is None, "Qt is not installed")
class WorkspaceResetQtTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "schedule.db", product_profile=True)
        self.addCleanup(self.store.close)
        self.store.set_setting("work_end", "17:15")
        self.store.save_category("실험 업무")
        self.store.add_manual("기존 업무", "2028-10-03")
        self.source_id = self.store.create_source("기존 미처리 자료")
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.window.close)

    def _request_from_settings(self):
        nav_action(self.window, "settings").trigger()
        show_settings_category(self.window, "troubleshoot")
        reset = self.window.findChild(QPushButton, "prefs.workspaceReset")
        self.assertIsNotNone(reset, "문제 해결에서 업무 데이터 초기화를 요청할 수 있어야 합니다.")
        self.assertTrue(reset.isVisible())
        self._drive_modals(reset.click, [])
        self.assertEqual(self.window.section, "확인함")
        matching = [index for index, row in enumerate(self.window.review_items) if row["kind"] == "workspace_reset"]
        self.assertEqual(len(matching), 1)
        return matching[0]

    def _activate_row(self, index, responses):
        self._drive_modals(lambda: self.window.entries.itemActivated.emit(self.window.entries.item(index)), responses)

    def _drive_modals(self, action, responses):
        pending = list(responses)
        failures = []
        timer = QTimer(interval=20)

        def respond():
            modal = self.app.activeModalWidget()
            if modal is None:
                return
            try:
                self.assertIsInstance(modal, QDialog)
                self.assertTrue(pending, modal.windowTitle())
                action = pending.pop(0)
                action(modal)
            except Exception as error:
                failures.append(error)
                modal.reject()

        timer.timeout.connect(respond)
        timer.start()
        try:
            action()
        finally:
            timer.stop()
        if failures:
            raise failures[0]
        self.assertFalse(pending)

    def _assert_scope(self, modal, task_count=1):
        self.assertEqual(modal.windowTitle(), "업무 데이터 초기화 확인")
        self.assertEqual(modal.cancel_button.text(), "취소")
        self.assertTrue(modal.cancel_button.isDefault())
        self.assertEqual(modal.approve_button.text(), "업무 데이터 초기화")
        self.assertFalse(modal.approve_button.isDefault())
        text = " ".join((modal.scope.text(), modal.exit_notice.text(), modal.path_details.toPlainText()))
        for fragment in (str(self.store.path), "원본 사본", "업무 이력", "반복", "습관", "사용자 설정",
                         "업무 구분", "원래 파일", "30일", "복구", "종료", "학사 일정", "연간"):
            self.assertIn(fragment, text)
        self.assertIn(str(self.window.planning.backup_directory), modal.path_details.toPlainText())
        self.assertEqual(len(self.store.tasks()), task_count)

    def test_settings_requests_one_review_and_escape_does_not_reset(self):
        first = self._request_from_settings()
        target = self.window.review_items[first]["target"]
        index = self._request_from_settings()
        self.assertEqual(self.window.review_items[index]["target"], target)

        def cancel(modal):
            self._assert_scope(modal)
            QTest.keyClick(modal, Qt.Key.Key_Escape)

        self._activate_row(index, [cancel])
        self.assertFalse(any(row["kind"] == "workspace_reset" for row in self.window.review_items))
        self.assertEqual(self.store.source(self.source_id)["input"], "기존 미처리 자료")
        self.assertEqual(len(self.store.tasks()), 1)
        self.assertTrue(self.window.isVisible())

    def test_reset_needs_the_same_cancel_default_approval_in_every_review_mode(self):
        for mode in ("confirm", "risk", "auto"):
            with self.subTest(mode=mode):
                self.store.set_setting("command_review_mode", mode)
                index = self._request_from_settings()

                def cancel(modal):
                    self._assert_scope(modal)
                    QTest.keyClick(modal, Qt.Key.Key_Escape)

                self._activate_row(index, [cancel])
                self.assertEqual(len(self.store.tasks()), 1)

    def test_path_disclosure_keeps_its_korean_label_and_toggles_both_paths(self):
        index = self._request_from_settings()

        def check_paths(modal):
            toggle = next((button for button in modal.findChildren(QPushButton)
                           if button.isVisible() and button.text() == "경로 자세히 보기"), None)
            self.assertIsNotNone(toggle)
            details = modal.findChild(QPlainTextEdit)
            self.assertIsNotNone(details)
            self.assertFalse(details.isVisible())
            toggle.click()
            self.assertEqual(toggle.text(), "경로 자세히 보기")
            self.assertTrue(details.isVisible())
            self.assertTrue(details.isReadOnly())
            self.assertIn(str(self.store.path), details.toPlainText())
            self.assertIn(str(self.window.planning.backup_directory), details.toPlainText())
            toggle.click()
            self.assertFalse(details.isVisible())
            QTest.keyClick(modal, Qt.Key.Key_Return)

        self._activate_row(index, [check_paths])
        self.assertEqual(len(self.store.tasks()), 1)

    def test_active_backup_blocks_review_and_error_leaves_request_retryable(self):
        from schedule_helper.command_store import CommandService

        index = self._request_from_settings()
        self.window.backup_job = object()
        self.assertTrue(self.window.backup_guard.acquire("automatic"))

        def dismiss_busy(modal):
            self.assertNotEqual(modal.windowTitle(), "업무 데이터 초기화 확인")
            self.assertIn("백업", modal.text())
            modal.accept()

        try:
            self._activate_row(index, [dismiss_busy])
        finally:
            self.window.backup_job = None
            self.window.backup_guard.release("automatic")
        self.assertEqual(len(self.store.tasks()), 1)
        self.assertEqual(self.window.review_items[index]["kind"], "workspace_reset")

        def approve(modal):
            self._assert_scope(modal)
            modal.approve_button.click()

        def dismiss_failure(modal):
            self.assertIn("복구 사본", modal.text())
            modal.accept()

        with patch.object(CommandService, "apply", side_effect=OSError("초기화 전 복구 사본 검증 실패")):
            self._activate_row(index, [approve, dismiss_failure])
        self.assertEqual(len(self.store.tasks()), 1)
        self.assertEqual(self.window.review_items[index]["kind"], "workspace_reset")
        self.assertTrue(self.window.isVisible())

    def test_data_changed_during_the_modal_requires_a_fresh_review(self):
        index = self._request_from_settings()
        old_id = self.window.review_items[index]["target"]

        def change_then_approve(modal):
            self._assert_scope(modal)
            self.store.add_manual("확인창을 연 뒤 추가한 업무")
            modal.approve_button.click()

        def dismiss_stale(modal):
            self.assertIn("초기화를 다시 요청", modal.text())
            modal.accept()

        self._activate_row(index, [change_then_approve, dismiss_stale])
        self.assertEqual(len(self.store.tasks()), 2)
        self.assertTrue(self.window.isVisible())
        new_index = self._request_from_settings()
        self.assertNotEqual(self.window.review_items[new_index]["target"], old_id)

    def test_success_exits_old_session_without_restoring_editor_drafts(self):
        self.window.toggle_chat()
        self.window.chat.question.setText("이전 세션 대화 초안")
        self.window.open_input()
        original_editor = self.window.dialog
        original_editor.typed.setText("저장하지 않은 이전 세션 초안")
        original_editor.hide()
        index = self._request_from_settings()
        exited = []
        self.window.workspace_reset_completed.connect(lambda: exited.append(True))

        def approve(modal):
            self._assert_scope(modal)
            modal.approve_button.click()

        self._activate_row(index, [approve])
        self.assertEqual(exited, [True])
        self.assertFalse(self.window.clock.isActive())
        self.assertFalse(self.window.isVisible())
        self.window.open_input()
        self.window.open_dashboard()
        self.app.processEvents()
        self.assertFalse(self.window.isVisible())
        self.assertIsNone(self.window.dialog)
        self.assertIsNone(self.window.chat)
        self.assertEqual(self.store.tasks(), [])
        self.assertEqual(self.store.sources(), [])
        self.assertEqual(self.store.get_setting("work_end"), "17:15")
        self.assertIn("실험 업무", [category["name"] for category in self.store.categories()])

    def test_success_exits_even_if_only_unprocessed_sources_were_reset(self):
        self.store._connection.execute("DELETE FROM tasks")
        index = self._request_from_settings()
        exited = []
        self.window.workspace_reset_completed.connect(lambda: exited.append(True))

        def approve(modal):
            self._assert_scope(modal, task_count=0)
            modal.approve_button.click()

        self._activate_row(index, [approve])
        self.assertEqual(exited, [True])
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.store.sources(), [])

    def test_only_a_direct_chat_request_enters_the_same_confirmation_queue(self):
        self.window.toggle_chat()
        chat = self.window.chat
        self.app.clipboard().setText("업무 데이터 초기화")
        try:
            QTest.keyClick(chat.question, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
            chat.send_button.click()
            self.assertFalse(any(row["kind"] == "workspace_reset" for row in self.window.review_items))
            self.assertIn("설정", chat.notice.text())
        finally:
            self.app.clipboard().clear()
        chat.question.setText("업무 데이터 초기화")
        chat.send_button.click()
        self.assertEqual(self.window.section, "확인함")
        self.assertEqual(sum(row["kind"] == "workspace_reset" for row in self.window.review_items), 1)
        self.assertFalse(chat.review.isVisible())
        self.assertEqual(len(self.store.tasks()), 1)

    def test_locked_original_is_reported_on_exit_and_retryable_after_restart(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.workspace_reset import cleanup_pending

        png = Path(__file__).resolve().parents[1] / "examples" / "registration" / "notice-page-1.png"
        self.store.append_source(self.source_id, images=[("image/png", png.read_bytes())])
        index = self._request_from_settings()
        exited = []
        self.window.workspace_reset_completed.connect(lambda: exited.append(True))

        def approve(modal):
            self._assert_scope(modal)
            modal.approve_button.click()

        def acknowledge_pending(modal):
            self.assertEqual(modal.windowTitle(), "원본 사본 정리 대기")
            self.assertIn("업무 데이터는 초기화했습니다", modal.text())
            self.assertIn("원본 사본 정리 다시 시도", modal.text())
            modal.accept()

        database = self.store.path
        with patch.object(DesktopStore, "collect_attachment_objects", return_value=False):
            self._activate_row(index, [approve, acknowledge_pending])
            self.assertEqual(exited, [True])
            self.assertTrue(cleanup_pending(self.store))
            self.assertEqual(self.store.sources(), [])
            self.store.close()
            reopened = DesktopStore(database, product_profile=True, require_existing=True)
        self.addCleanup(reopened.close)
        window = Workspace(reopened)
        window.clock.stop()
        self.addCleanup(window.close)
        window.show()
        nav_action(window, "settings").trigger()
        self.assertIn("원본 사본 정리 대기", window.summary.text())
        show_settings_category(window, "troubleshoot")
        retry = window.findChild(QPushButton, "prefs.resetCleanupRetry")
        self.assertTrue(retry.isVisible())
        self._drive_modals(retry.click, [])
        self.assertFalse(cleanup_pending(reopened))
        self.assertFalse(retry.isVisible())
        self.assertEqual(reopened.sources(), [])
