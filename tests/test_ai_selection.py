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


