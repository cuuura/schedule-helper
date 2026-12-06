"""AT-14/16/28/30: explicit recipients and stale requests through product entry points."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.transmission import TransmissionError, authorize

try:
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


class AgentSelectionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'workspace.sqlite'

    def test_existing_selection_is_preserved_and_missing_or_invalid_values_send_nothing(self):
        with DesktopStore(self.path) as store:
            task = store.add_manual('기존 업무')
            store.create_source('기존 원본')
            for value in (None, 'unsupported', 'codex', 'claude-code'):
                with self.subTest(value=value):
                    store.set_setting('ai_engine', value)
                    with DesktopStore(self.path, product_profile=True) as reopened:
                        self.assertEqual(reopened.get_setting('ai_engine'), value)
                        self.assertEqual(reopened.tasks()[0]['id'], task)
                        self.assertEqual(reopened.sources()[0]['state'], 'pending')
                        if value == 'claude-code':
                            payload, _, guard = authorize(reopened, None, '합성 원본', include_guard=True)
                            self.assertEqual(payload, '합성 원본')
                            guard()
                        else:
                            with self.assertRaises(TransmissionError):
                                authorize(reopened, None, '합성 원본', include_guard=True)

    def test_old_approval_is_invalid_even_after_switching_back(self):
        with DesktopStore(self.path) as store:
            store.set_setting('ai_engine', 'claude-code')
            _, _, guard = authorize(store, None, '합성 원본', include_guard=True)
            store.set_setting('ai_engine', 'claude-code')
            guard()
            store.set_setting('ai_engine', 'codex')
            store.set_setting('ai_engine', 'claude-code')
            with self.assertRaises(TransmissionError):
                guard()

    def test_transmission_refuses_a_recipient_different_from_the_selected_engine(self):
        with DesktopStore(self.path) as store:
            store.set_setting('ai_engine', 'claude-code')
            with self.assertRaises(TransmissionError):
                authorize(store, None, '합성 원본', expected_engine='codex')


@unittest.skipIf(QApplication is None, 'PySide6 is required')
class AgentSelectionQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['agent-selection', '-platform', 'offscreen'])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DesktopStore(Path(temp.name) / 'workspace.sqlite')
        self.addCleanup(self.store.close)

    def pane(self, widget):
        widget.show()
        self.addCleanup(self._delete, widget)
        return widget

    @staticmethod
    def _delete(widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)

    def until(self, condition):
        end = monotonic() + 4
        while not condition() and monotonic() < end:
            QTest.qWait(10)
        self.assertTrue(condition())

    def test_unselected_input_and_chat_keep_material_offline(self):
        from schedule_helper.qt_chat import TaskChat
        from schedule_helper.qt_input import QuickInput

        source = self.store.create_source('회람 문서 원본', memo='검토 초안')
        with patch('schedule_helper.qt_chat.propose_task_commands') as chat_engine, \
                patch('schedule_helper.claude.analyze_receipt') as source_engine:
            quick = self.pane(QuickInput(self.store, source_id=source))
            chat = self.pane(TaskChat(self.store))
            self.assertFalse(quick.analyze_button.isEnabled())
            quick.start()
            text = '일을 나누면 어떤 장점이 있어?'
            chat.question.setText(text)
            QTest.mouseClick(chat.send_button, Qt.MouseButton.LeftButton)
            self.assertEqual(chat.question.text(), text)
            self.assertIn('선택', chat.notice.text())
            chat_engine.assert_not_called()
            source_engine.assert_not_called()
        self.assertEqual(self.store.source(source)['memo'], '검토 초안')
        self.assertFalse(self.store.tasks())

    def test_late_result_after_away_and_back_does_not_register_original(self):
        from schedule_helper.qt_input import QuickInput

        source = self.store.create_source('시설 안전 점검')
        self.store.set_setting('ai_engine', 'claude-code')
        started, finish = Event(), Event()
        calls = []

        def provider(text, images, *, cancel):
            calls.append(text)
            started.set()
            finish.wait(3)
            return '{"tasks":[{"title":"시설 안전 점검","due_date":null,"date_status":"none","date_evidence":null}]}'

        quick = self.pane(QuickInput(self.store, source_id=source, analyze=provider))
        QTest.mouseClick(quick.analyze_button, Qt.MouseButton.LeftButton)
        try:
            self.until(started.is_set)
            self.store.set_setting('ai_engine', 'codex')
            self.store.set_setting('ai_engine', 'claude-code')
        finally:
            finish.set()
        self.until(lambda: quick.attempt is None)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.store.source(source)['state'], 'pending')
        self.assertFalse(self.store.source(source)['has_receipt'])
        self.assertFalse(self.store.tasks())

    def test_codex_selection_blocks_external_drafts_and_search_but_keeps_local_tools(self):
        from schedule_helper.planning_ui import PlanningPanel
        from schedule_helper.qt_log_import import HistoricalDraftDialog

        self.store.set_setting('ai_engine', 'codex')
        self.store.add_manual('교육 자료 대조')
        panel = self.pane(PlanningPanel(self.store, lambda: None))
        panel.planning.start_history_draft('2027-05-11 교육 자료 검토')
        with patch('schedule_helper.search_filters.propose_filters') as search, patch('schedule_helper.qt_log_import.draft_history') as draft:
            dialog = self.pane(HistoricalDraftDialog(panel.planning, panel.planning.history_drafts()[0]))
            self.assertFalse(dialog.analyze.isEnabled())
            self.assertTrue(dialog.save.isEnabled())
            dialog.start_draft()
            panel._start_natural_search()
            draft.assert_not_called()
            search.assert_not_called()
        self.assertIn('Codex', dialog.notice.text())
        self.assertIn('Codex', panel.feedback.text())
        self.assertEqual(panel.planning.search('교육 자료 대조')[0]['title'], '교육 자료 대조')

    def test_selection_change_during_confirmation_does_not_reuse_approved_preview(self):
        from PySide6.QtWidgets import QDialog, QLabel
        from schedule_helper.transmission import set_policy

        self.store.set_setting('ai_engine', 'claude-code')
        set_policy(self.store, 'confirm')

        def confirm(dialog):
            self.assertTrue(any(label.text().startswith('Claude Code ·') for label in dialog.findChildren(QLabel)))
            self.store.set_setting('ai_engine', 'codex')
            self.store.set_setting('ai_engine', 'claude-code')
            return QDialog.Accepted

        with patch.object(QDialog, 'exec', confirm), self.assertRaises(TransmissionError):
            authorize(self.store, None, '합성 공문', include_guard=True)
