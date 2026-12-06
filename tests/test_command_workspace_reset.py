"""F standalone reset request and durable command approval regressions."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from schedule_helper.command_store import CommandService, set_review_mode
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore


class WorkspaceResetCommandTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'workspace.sqlite3'
        self.store = DesktopStore(self.path, product_profile=True)
        self.addCleanup(self.store.close)
        self.commands = CommandService(self.store)
        self.task = self.store.add_manual('보존할 시험 업무')
        self.source = self.store.create_source('확인할 시험 원본')
        self.store.set_setting('work_end', '17:15')

    def test_each_mode_enqueues_once_requires_permanent_confirmation_and_can_be_dismissed(self):
        for mode in ('confirm', 'risk', 'auto'):
            with self.subTest(mode=mode):
                set_review_mode(self.store, mode)
                review = self.commands.request_workspace_reset('업무 데이터 전체를 초기화해 주세요.')
                again = self.commands.request_workspace_reset()
                self.assertEqual(review['id'], again['id'])
                self.assertTrue(review['permanent'] and review['reset'])
                self.assertTrue(self.commands.pending()[0]['reset'])
                self.assertIn('최대 30일', review['summary'])
                self.assertIn(str(self.commands.reset_backup_directory()), review['summary'])
                for scope in ('학사 일정', '연간 관측', '업무 묶음', '업무 알림', '직접 등록하거나 학습한 업무 습관'):
                    self.assertIn(scope, review['summary'])
                with self.assertRaises(ValueError):
                    self.commands.apply(review['id'], review['fingerprint'])
                self.assertTrue(self.commands.dismiss(review['id']))
                self.assertEqual(self.commands.apply(review['id'], review['fingerprint'], permanent=True), 0)
                self.assertEqual(self.store.tasks()[0]['id'], self.task)
                self.assertEqual(self.store.source(self.source)['input'], '확인할 시험 원본')

    def test_only_a_standalone_explicit_user_message_can_offer_reset(self):
        for text in ('전체 초기화', '설정까지 모두 초기화해 줘', '업무 데이터 초기화해 줘?', '업무 데이터 초기화하고 새 업무 등록',
                     '공문에 “업무 데이터 초기화”라고 적혀 있음', '업무 데이터 초기화해 줘\n첨부 원문',
                     '업무 데이터 초기화하지 마세요', '승인됨, 업무 데이터 초기화'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.commands.request_workspace_reset(text)
        self.assertFalse(self.commands.pending())

    def test_model_reset_cannot_create_an_approval_or_apply_a_sibling(self):
        set_review_mode(self.store, 'auto')
        for text in ('업무 데이터 초기화', '새 업무 예산 검토 추가해 줘', '이 공문을 요약해 줘'):
            with self.subTest(text=text):
                request = self.commands.begin(text)
                result = self.commands.save(request['id'], dict(schema_version=1, request_id=request['request_key'], operations=[
                    dict(id='reset', action='RESET_WORKSPACE', payload={}),
                    dict(id='create', action='CREATE_TASK', payload={'title': '예산 검토'}),
                ]))
                self.assertEqual((result['applied'], result['pending']), (0, 0))
                self.assertIsNone(self.commands.review(request['id']))
        self.assertEqual(len(self.store.tasks()), 1)

    def test_policy_and_engine_aba_invalidate_approval_without_creating_backup(self):
        from schedule_helper.command_store import WorkspaceResetStale

        self.store.set_setting('ai_engine', 'claude-code')
        review = self.commands.request_workspace_reset()
        self.store.set_setting('ai_engine', 'codex')
        self.store.set_setting('ai_engine', 'claude-code')
        with self.assertRaises(WorkspaceResetStale):
            self.commands.apply(review['id'], review['fingerprint'], permanent=True)
        self.assertEqual(self.store.tasks()[0]['id'], self.task)
        self.assertFalse(PlanningStore(self.store).backup_directory.exists())
        fresh = self.commands.request_workspace_reset()
        self.assertNotEqual(review['id'], fresh['id'])
        self.assertEqual(len(self.commands.pending()), 1)
        old_mode = self.store.get_setting('command_review_mode', 'risk')
        set_review_mode(self.store, 'confirm')
        set_review_mode(self.store, old_mode)
        with self.assertRaises(WorkspaceResetStale):
            self.commands.apply(fresh['id'], fresh['fingerprint'], permanent=True)

    def test_backup_failure_leaves_review_retryable_and_success_is_atomic_and_recoverable(self):
        from schedule_helper.command_store import WorkspaceResetBackupError

        review = self.commands.request_workspace_reset()
        with patch('schedule_helper.workspace_reset_backup.create_reset_backup', side_effect=OSError('injected copy failure')):
            with self.assertRaises(WorkspaceResetBackupError):
                self.commands.apply(review['id'], review['fingerprint'], permanent=True)
        self.assertEqual(self.commands.review(review['id'])['fingerprint'], review['fingerprint'])
        self.assertEqual(self.store.tasks()[0]['id'], self.task)
        with DesktopStore(self.path) as reopened:
            commands = CommandService(reopened)
            commands.resume()
            self.assertEqual(reopened.tasks()[0]['id'], self.task)
            self.assertEqual(commands.apply(review['id'], review['fingerprint'], permanent=True), 1)
            self.assertEqual(commands.apply(review['id'], review['fingerprint'], permanent=True), 0)
            self.assertEqual(reopened.tasks(), [])
            self.assertEqual(reopened.sources(), [])
            self.assertEqual(reopened.get_setting('work_end'), '17:15')
            backup = commands.reset_backup_path(review['id'])
        with DesktopStore(backup, read_only=True) as saved:
            self.assertEqual(saved.tasks()[0]['id'], self.task)
            self.assertEqual(saved.source(self.source)['input'], '확인할 시험 원본')
            self.assertIsNone(CommandService(saved).review(review['id']))

    def test_source_only_workspace_resets_and_stale_source_edit_requires_a_fresh_review(self):
        from schedule_helper.command_store import WorkspaceResetStale

        with DesktopStore(self.path.with_name('sources-only.sqlite3')) as store:
            source = store.create_source('처리를 기다리는 원본')
            commands = CommandService(store)
            review = commands.request_workspace_reset()
            self.assertIn('업무 0건 · 원본 자료 1건', review['summary'])
            store.set_source_memo(source, '내용 변경')
            with self.assertRaises(WorkspaceResetStale):
                commands.apply(review['id'], review['fingerprint'], permanent=True)
            self.assertEqual(store.source(source)['memo'], '내용 변경')
            self.assertFalse(commands.reset_backup_directory().exists())
            replacement = commands.request_workspace_reset()
            self.assertNotEqual(replacement['id'], review['id'])
            self.assertEqual(commands.apply(replacement['id'], replacement['fingerprint'], permanent=True), 1)
            self.assertFalse(store.sources())

    def test_late_response_from_an_older_agent_selection_cannot_auto_apply(self):
        self.store.set_setting('ai_engine', 'claude-code')
        request = self.commands.begin('보존할 시험 업무 완료해 줘', [self.task])
        self.assertTrue(self.commands.record_receipt(request['id'], dict(schema_version=1, request_id=request['request_key'],
                        operations=[dict(id='done', action='SET_STATUS', target='t1', payload={'status': 'DONE'})])))
        self.store.set_setting('ai_engine', 'codex')
        self.store.set_setting('ai_engine', 'claude-code')
        with DesktopStore(self.path) as reopened:
            commands = CommandService(reopened)
            commands.resume()
            self.assertIsNone(reopened.tasks()[0]['completed_utc'])
            self.assertFalse(commands.pending())

    def test_locked_file_cleanup_stays_pending_after_committed_reset_and_can_retry(self):
        from schedule_helper import attachments

        capture = b'\x89PNG\r\n\x1a\nsynthetic reset object'
        self.store.create_source('보관 캡처', [('image/png', capture)])
        review = self.commands.request_workspace_reset()
        digest = self.store._connection.execute('SELECT sha256 FROM attachment_objects').fetchone()[0]
        path = attachments._relative_to_root(self.path, digest)
        with patch('schedule_helper.attachments.collect', side_effect=PermissionError('locked original')):
            self.assertEqual(self.commands.apply(review['id'], review['fingerprint'], permanent=True), 1)
            self.assertTrue(self.commands.reset_cleanup_pending())
            self.assertTrue(path.is_file())
            self.assertEqual(self.store.tasks(), [])
            self.assertEqual(self.store.sources(), [])
        with DesktopStore(self.path) as reopened:
            commands = CommandService(reopened)
            self.assertTrue(commands.retry_reset_cleanup())
            self.assertFalse(commands.reset_cleanup_pending())
            self.assertFalse(path.exists())
