"""G1c/d synthetic Codex app-server registration, with no process or account."""
import base64
from contextlib import contextmanager
import json
from threading import Event
from time import sleep
import unittest
from unittest.mock import patch


TEXT = '{"materials":["합성 공문 · 일정표 제출 기한 2030-03-04"],"user_instruction":""}'
PNG = b'\x89PNG\r\n\x1a\nsynthetic fixture'
RECEIPT = '{"tasks":[{"title":"일정표 제출","due_date":"2030-03-04","date_status":"explicit","date_evidence":"기한 2030-03-04"}]}'
THREAD, TURN, ITEM = 'synthetic-thread', 'synthetic-turn', 'synthetic-item'


def notice(method, **params):
    return dict(method=method, params=params)


def item(text=RECEIPT, *, wire=False, **extra):
    from schedule_helper.codex_registration import _fixture_wire_receipt

    if not wire:
        text = _fixture_wire_receipt(text)
    return notice('item/completed', threadId=THREAD, turnId=TURN,
                  item=dict(type='agentMessage', id=ITEM, text=text, **extra))


def complete(status='completed', *, error=None, thread=THREAD, turn=TURN, items=()):
    return notice('turn/completed', threadId=thread,
                  turn=dict(id=turn, items=list(items), status=status, error=error))


class ScriptedPipe:
    def __init__(self, *events, before_read=None, thread_already_open=False):
        self.sent = []
        self.before_read = before_read
        prefix = [dict(id=1, result=dict(userAgent='codex/test')),
                  dict(id=2, result=dict(thread=dict(id=THREAD))),
                  dict(id=3, result=dict(turn=dict(id=TURN, items=[], status='inProgress')))]
        self.events = iter([*(prefix[2:] if thread_already_open else prefix), *events])

    def send(self, frame):
        if not frame.endswith(b'\n') or b'\n' in frame[:-1]:
            raise AssertionError('JSON-RPC requires one line per message')
        self.sent.append(json.loads(frame))

    def read(self):
        event = next(self.events, None)
        if self.before_read is not None:
            self.before_read(event)
        return json.dumps(event, ensure_ascii=False).encode() + b'\n' if event is not None else None


class CodexRegistrationTests(unittest.TestCase):
    def test_text_and_image_match_generated_app_server_request_and_shared_receipt(self):
        from schedule_helper import codex_registration as adapter
        from schedule_helper.claude import parse_receipt

        pipe = ScriptedPipe(item(), complete())
        self.assertEqual(adapter._analyze_synthetic(pipe, TEXT, [('image/png', PNG)]), adapter._fixture_wire_receipt(RECEIPT))
        self.assertEqual([frame['method'] for frame in pipe.sent], ['initialize', 'initialized', 'thread/start', 'turn/start'])
        turn = pipe.sent[-1]['params']
        self.assertEqual(turn['threadId'], THREAD)
        self.assertEqual(turn['input'], [dict(type='text', text=TEXT),
            dict(type='image', url='data:image/png;base64,' + base64.b64encode(PNG).decode())])
        self.assertFalse(turn['outputSchema']['properties']['tasks']['items']['additionalProperties'])
        self.assertEqual(parse_receipt(RECEIPT)['tasks'][0]['title'], '일정표 제출')

    def test_config_revision_guard_blocks_before_any_material_frame(self):
        from schedule_helper import codex_registration as adapter

        pipe = ScriptedPipe(item(), complete())

        def guard():
            raise ValueError('선택이 바뀌었습니다')

        with self.assertRaisesRegex(ValueError, '선택'):
            adapter._analyze_synthetic(pipe, TEXT, [('image/png', PNG)], transmission_guard=guard)
        self.assertFalse(any(frame['method'] == 'turn/start' for frame in pipe.sent))
        self.assertFalse(any('합성 공문' in str(frame) for frame in pipe.sent))

    def test_foreign_turn_completed_cannot_replace_current_receipt(self):
        from schedule_helper import codex_registration as adapter

        wrong = notice('item/completed', threadId='old-thread', turnId=TURN,
                       item=dict(type='agentMessage', id='old-item', text='{"tasks":[]}'))
        pipe = ScriptedPipe(wrong, complete(thread='old-thread'), item(), complete())
        self.assertEqual(adapter._analyze_synthetic(pipe, TEXT), adapter._fixture_wire_receipt(RECEIPT))
        self.assertEqual(sum(f['method'] == 'turn/start' for f in pipe.sent), 1)

    def test_cancel_after_completed_frame_read_stops_late_receipt(self):
        from schedule_helper import codex_registration as adapter

        cancel = Event()
        def before_read(frame):
            if frame and frame.get('method') == 'turn/completed':
                cancel.set()

        pipe = ScriptedPipe(item(), complete(), before_read=before_read)
        with self.assertRaises(adapter.CodexRegistrationError) as error:
            adapter._analyze_synthetic(pipe, TEXT, cancel=cancel)
        self.assertEqual(error.exception.code, 'cancelled')
        self.assertEqual(sum(f['method'] == 'turn/start' for f in pipe.sent), 1)

    def test_elapsed_turn_and_excessive_event_stream_stop_without_retry(self):
        from schedule_helper import codex_registration as adapter

        def delay(frame):
            if frame and frame.get('method') == 'turn/completed':
                sleep(.1)

        pipe = ScriptedPipe(item(), complete(), before_read=delay)
        with self.assertRaises(adapter.CodexRegistrationError) as failure:
            adapter._analyze_synthetic(pipe, TEXT, timeout=.05)
        self.assertEqual(failure.exception.code, 'timeout')
        noisy = notice('account/rateLimits/updated')
        pipe = ScriptedPipe(*([noisy] * 8), item(), complete())
        with patch.object(adapter, '_MAX_EVENTS', 8), self.assertRaises(adapter.CodexRegistrationError) as failure:
            adapter._analyze_synthetic(pipe, TEXT)
        self.assertEqual(failure.exception.code, 'invalid_response')
        self.assertEqual(sum(f['method'] == 'turn/start' for f in pipe.sent), 1)

    def test_wire_deltas_and_completed_result_remain_distinct_from_commentary(self):
        from schedule_helper import codex_registration as adapter

        delta = notice('item/agentMessage/delta', threadId=THREAD, turnId=TURN, itemId=ITEM, delta=RECEIPT[:10])
        commentary = notice('item/completed', threadId=THREAD, turnId=TURN,
                            item=dict(type='agentMessage', id='commentary', text='검토 중', phase='commentary'))
        terminal = complete(items=[dict(type='agentMessage', id=ITEM, text=adapter._fixture_wire_receipt(RECEIPT),
                                        phase='final_answer')])
        self.assertEqual(adapter._analyze_synthetic(ScriptedPipe(commentary, delta, terminal), TEXT), adapter._fixture_wire_receipt(RECEIPT))

    def test_native_display_notifications_wait_for_current_turn_receipt(self):
        from schedule_helper import codex_registration as adapter

        notices = (
            notice('turn/moderationMetadata', threadId=THREAD, turnId=TURN, metadata={'presentation': 'inline'}),
            notice('turn/moderationMetadata', threadId=THREAD, turnId=TURN,
                   metadata={'final_answer_moderation': {'item_id': ITEM, 'moderated': False}}),
            notice('model/verification', threadId=THREAD, turnId=TURN, verifications=['trustedAccessForCyber']),
            notice('model/verification', threadId=THREAD, turnId=TURN, verifications=[]),
            notice('model/safetyBuffering/updated', threadId=THREAD, turnId=TURN, model='fixture-model',
                   useCases=['fixture'], reasons=['fixture'], showBufferingUi=True, fasterModel=None),
            notice('model/safetyBuffering/updated', threadId=THREAD, turnId=TURN, model='fixture-model',
                   useCases=[], reasons=['fixture'], showBufferingUi=False),
        )
        for event in notices:
            for placement in ('before_ack', 'after_ack', 'before_completed'):
                with self.subTest(method=event['method'], placement=placement):
                    pipe = ScriptedPipe(event, item(), complete(), thread_already_open=True)
                    if placement == 'before_ack':
                        ack = next(pipe.events)
                        pipe.events = iter((event, ack, item(), complete()))
                    elif placement == 'before_completed':
                        ack = next(pipe.events)
                        pipe.events = iter((ack, item(), event, complete()))
                    raw = adapter._read_source_receipt(adapter._JsonLines(pipe, adapter._RegistrationDeadline(3, None)),
                                                       THREAD, 3, adapter._input_parts(TEXT, ()), lambda: None)
                    self.assertEqual(raw, adapter._fixture_wire_receipt(RECEIPT))
                    self.assertEqual([request['method'] for request in pipe.sent], ['turn/start'])

    def test_only_expected_response_metadata_can_be_passive(self):
        from schedule_helper import codex_registration as adapter

        cases = (
            (notice('turn/moderationMetadata', threadId=THREAD, turnId=TURN,
                    metadata={'presentation': 'inline', 'unexpected': 'fixture-private'}), 'response_notification'),
            (notice('model/verification', threadId=THREAD, turnId='foreign-turn',
                    verifications=['trustedAccessForCyber']), 'response_turn'),
            (notice('model/rerouted', threadId=THREAD, turnId=TURN, model='fixture-private'), 'response_model_route'),
            (notice('thread/settings/updated', threadId=THREAD, threadSettings={}), 'response_thread_settings'),
            (dict(id=44, method='attestation/generate', params={}), 'response_attestation'),
            (dict(id=44, method='item/commandExecution/requestApproval', params={}), 'response_command'),
            (notice('item/started', threadId=THREAD, turnId=TURN,
                    item=dict(type='fileChange', id='fixture-private')), 'response_file'),
            (notice('item/started', threadId=THREAD, turnId=TURN,
                    item=dict(type='mcpToolCall', id='fixture-private')), 'response_mcp'),
            (dict(id=44, method='fixture-private', params={}), 'response_server_request'),
        )
        for event, check in cases:
            pipe = ScriptedPipe(event, item(), complete())
            with self.subTest(check=check), self.assertRaises(adapter.CodexRegistrationError) as failure:
                adapter._analyze_synthetic(pipe, TEXT)
            self.assertEqual((failure.exception.code, failure.exception.isolation_check), ('isolation', check))
            self.assertNotIn('fixture-private', str(failure.exception))
            self.assertFalse(any(frame.get('id') == 44 for frame in pipe.sent))

    def test_cr00_remote_control_status_notice_is_explicitly_passive(self):
        from schedule_helper import codex_registration as adapter

        status = notice('remoteControl/status/changed', status='disabled', serverName='fixture-host',
                        installationId='fixture-install', environmentId=None)
        self.assertIn('remoteControl/status/changed', adapter._PASSIVE)
        for placement in ('before_ack', 'after_ack', 'before_completed'):
            with self.subTest(placement=placement):
                pipe = ScriptedPipe(thread_already_open=True)
                ack = next(pipe.events)
                pipe.events = iter({'before_ack': (status, ack, item(), complete()),
                                    'after_ack': (ack, status, item(), complete()),
                                    'before_completed': (ack, item(), status, complete())}[placement])
                raw = adapter._read_source_receipt(adapter._JsonLines(pipe, adapter._RegistrationDeadline(3, None)),
                                                   THREAD, 3, adapter._input_parts(TEXT, ()), lambda: None)
                self.assertEqual(raw, adapter._fixture_wire_receipt(RECEIPT))
        broken = dict(method='remoteControl/status/changed', params=['disabled'])
        with self.assertRaises(adapter.CodexRegistrationError) as failure:
            adapter._analyze_synthetic(ScriptedPipe(broken, item(), complete()), TEXT)
        self.assertEqual(failure.exception.code, 'invalid_response')

    def test_cr00_full_0174_stream_with_remote_control_registers(self):
        from schedule_helper import codex_registration as adapter

        stream = (notice('remoteControl/status/changed', status='disabled', serverName='h', installationId='i',
                         environmentId=None),
                  notice('thread/started', thread=dict(id=THREAD)),
                  notice('turn/started', threadId=THREAD, turn=dict(id=TURN)),
                  item(), complete())
        self.assertEqual(adapter._analyze_synthetic(ScriptedPipe(*stream), TEXT), adapter._fixture_wire_receipt(RECEIPT))

    def test_cr01_unknown_notifications_without_id_are_ignored_and_named(self):
        from schedule_helper import ai_trace
        from schedule_helper import codex_registration as adapter

        trace = ai_trace.AnalysisTrace('codex')
        with ai_trace.active(trace):
            raw = adapter._analyze_synthetic(ScriptedPipe(
                notice('thread/foo/updated', threadId=THREAD, value='fixture-private'),
                notice('item/plan/delta', threadId=THREAD, turnId=TURN, delta='fixture-private'),
                item(), dict(method='mcpServer/startupStatus/updated', params=None),
                notice('thread/foo/updated', threadId='foreign'), complete()), TEXT)
        self.assertEqual(raw, adapter._fixture_wire_receipt(RECEIPT))
        self.assertEqual(trace.ignored, ['thread/foo/updated', 'item/plan/delta', 'mcpServer/startupStatus/updated'])
        self.assertNotIn('fixture-private', repr(vars(trace)))

    def test_cr02_cr03_unknown_requests_and_risky_methods_still_block(self):
        from schedule_helper import codex_registration as adapter

        cases = ((dict(id=7, method='thread/foo/updated', params={}), 'response_server_request'),
                 (dict(id=7, method='remoteControl/status/changed', params={}), 'response_server_request'),
                 (notice('item/commandExecution/outputDelta', threadId=THREAD), 'response_command'),
                 (notice('item/fileChange/patchUpdated', threadId=THREAD), 'response_file'),
                 (notice('item/mcpToolCall/progress', threadId=THREAD), 'response_mcp'),
                 (notice('account/login/completed'), 'response_account'),
                 (dict(method=5, params={}), 'response_notification'),
                 (dict(method='x' * 200, params={}), 'response_notification'))
        for event, check in cases:
            with self.subTest(check=check), self.assertRaises(adapter.CodexRegistrationError) as failure:
                adapter._analyze_synthetic(ScriptedPipe(event, item(), complete()), TEXT)
            self.assertEqual((failure.exception.code, failure.exception.isolation_check), ('isolation', check))

    def test_cr04_malformed_display_notice_and_warning_still_block(self):
        from schedule_helper import codex_registration as adapter

        for method in ('turn/moderationMetadata', 'model/verification', 'warning'):
            with self.subTest(method=method), self.assertRaises(adapter.CodexRegistrationError) as failure:
                adapter._analyze_synthetic(ScriptedPipe(dict(method=method, params=['x']), item(), complete()), TEXT)
            self.assertEqual((failure.exception.code, failure.exception.isolation_check),
                             ('isolation', 'response_notification'))

    def test_cr05_flood_of_unknown_notifications_hits_the_event_limit(self):
        from schedule_helper import codex_registration as adapter

        pipe = ScriptedPipe(*([notice('thread/foo/updated', threadId=THREAD)] * 12), item(), complete())
        with patch.object(adapter, '_MAX_EVENTS', 8), self.assertRaises(adapter.CodexRegistrationError) as failure:
            adapter._analyze_synthetic(pipe, TEXT)
        self.assertEqual(failure.exception.code, 'invalid_response')

    def test_only_verified_disabled_code_mode_notice_can_precede_turn_ack(self):
        from schedule_helper import codex_registration as adapter

        harmless = ('Code Mode is unavailable because code-mode host is disabled. Code mode will fail closed; '
                    'enable `features.code_mode_host` and install `codex-code-mode-host`.')
        for message, thread, verified, allowed in (
            (harmless, THREAD, True, True), (harmless, THREAD, False, False), (harmless, 'foreign-thread', True, False),
            (harmless.replace('Code mode will fail closed', 'Falling back to direct tools'), THREAD, True, False),
            (harmless.replace('code-mode host is disabled', 'failed to spawn code-mode host fixture-private'),
             THREAD, True, False),
        ):
            with self.subTest(verified=verified, thread=thread, allowed=allowed):
                pipe = ScriptedPipe(thread_already_open=True)
                pipe.verified_code_mode_host_disabled = verified
                ack = next(pipe.events)
                pipe.events = iter((notice('warning', message=message, threadId=thread), ack, item(), complete()))

                def read():
                    return adapter._read_source_receipt(adapter._JsonLines(pipe, adapter._RegistrationDeadline(3, None)),
                                                        THREAD, 3, adapter._input_parts(TEXT, ()), lambda: None)

                if allowed:
                    self.assertEqual(read(), adapter._fixture_wire_receipt(RECEIPT))
                else:
                    with self.assertRaises(adapter.CodexRegistrationError) as failure:
                        read()
                    self.assertEqual(failure.exception.code, 'isolation')
                    self.assertNotIn('fixture-private', str(failure.exception))

    def test_moderation_blocks_unusable_final_items_and_does_not_pass_through_provider_details(self):
        from schedule_helper import codex_registration as adapter

        for moderation in (None, {'moderated': False, 'display': None}):
            self.assertEqual(adapter._analyze_synthetic(ScriptedPipe(item(moderation=moderation), complete()), TEXT),
                             adapter._fixture_wire_receipt(RECEIPT))
        cases = (
            notice('turn/moderationMetadata', threadId=THREAD, turnId=TURN,
                   metadata={'safety_block': {'observed': 'fixture-private'}}),
            notice('turn/moderationMetadata', threadId=THREAD, turnId=TURN,
                   metadata={'safety_recourse': {'observed': 'fixture-private'}}),
            notice('turn/moderationMetadata', threadId=THREAD, turnId=TURN,
                   metadata={'final_answer_moderation': {'item_id': ITEM, 'moderated': True}}),
            item(moderation={'moderated': True}),
            item(moderation={'moderated': False, 'display': {'show': 'fixture-private'}}),
        )
        for event in cases:
            with self.subTest(event=event['method']), self.assertRaises(adapter.CodexRegistrationError) as failure:
                adapter._analyze_synthetic(ScriptedPipe(event, item(), complete()), TEXT)
            self.assertEqual((failure.exception.code, failure.exception.isolation_check), ('isolation', 'response_moderation'))
            self.assertNotIn('fixture-private', str(failure.exception))

    def test_tool_requests_and_tool_items_never_become_a_receipt(self):
        from schedule_helper import codex_registration as adapter

        events = [dict(id=44, method='item/commandExecution/requestApproval', params={}),
                  notice('item/started', threadId=THREAD, turnId=TURN,
                         item=dict(type='webSearch', id='tool-item'))]
        for event in events:
            with self.subTest(event=event):
                pipe = ScriptedPipe(event, item(), complete())
                with self.assertRaises(adapter.CodexRegistrationError) as error:
                    adapter._analyze_synthetic(pipe, TEXT)
                self.assertEqual(error.exception.code, 'isolation')
                self.assertFalse(any(frame.get('id') == 44 for frame in pipe.sent))

    def test_invalid_unbounded_and_incomplete_receipts_are_rejected(self):
        from schedule_helper import codex_registration as adapter

        cases = [(item('a' * (64 * 1024 + 1), wire=True), complete()), (item(),),
                 (item(), item('{"tasks":[]}'), complete())]
        for events in cases:
            with self.subTest(events=len(events)), self.assertRaises(adapter.CodexRegistrationError) as error:
                adapter._analyze_synthetic(ScriptedPipe(*events), TEXT)
            self.assertEqual(error.exception.code, 'invalid_response')

    def test_provider_status_is_sanitized_and_never_retries(self):
        from schedule_helper import codex_registration as adapter

        for detail, code in [('unauthorized', 'auth'), ('usageLimitExceeded', 'limit'),
                             ({'responseStreamDisconnected': {'httpStatusCode': None}}, 'network')]:
            with self.subTest(code=code):
                pipe = ScriptedPipe(complete('failed', error={'message': 'private-trace', 'codexErrorInfo': detail}))
                with self.assertRaises(adapter.CodexRegistrationError) as error:
                    adapter._analyze_synthetic(pipe, TEXT)
                self.assertEqual(error.exception.code, code)
                self.assertNotIn('private-trace', str(error.exception))
                self.assertEqual(sum(f['method'] == 'turn/start' for f in pipe.sent), 1)

    def test_active_turn_only_accepts_routing_notice_matching_its_verified_subscription(self):
        from schedule_helper import codex, codex_registration as adapter

        routing = dict(authMode='chatgpt', planType='plus', reason='workspaceRoutingReady')
        for params, accepted in ((routing, True), (dict(routing, planType='pro'), False),
                                 (dict(routing, authMode=None, planType=None, reason=None), False),
                                 (dict(routing, reason=None), False)):
            with self.subTest(params=params):
                pipe = ScriptedPipe(notice('account/updated', **params), item(), complete(), thread_already_open=True)
                pipe.verified_subscription_plan = 'plus'

                @contextmanager
                def verified(*_args, **_kwargs):
                    yield pipe, THREAD, 3

                attempted = Event()
                with patch.object(codex, 'open_registration_session', verified):
                    if accepted:
                        raw = adapter.analyze_receipt(TEXT, transmission_guard=lambda: None,
                                                      on_source_attempt=attempted.set)
                        self.assertEqual(raw, adapter._fixture_wire_receipt(RECEIPT))
                    else:
                        with self.assertRaises(adapter.CodexRegistrationError) as failure:
                            adapter.analyze_receipt(TEXT, transmission_guard=lambda: None,
                                                    on_source_attempt=attempted.set)
                        self.assertEqual((failure.exception.code, failure.exception.isolation_check),
                                         ('isolation', 'response_account'))
                self.assertTrue(attempted.is_set())
                self.assertEqual([frame['method'] for frame in pipe.sent], ['turn/start'])

    def test_official_reconnect_notice_can_complete_without_a_second_turn_start(self):
        from schedule_helper import codex_registration as adapter

        transient = {'message': 'private traceback',
                     'codexErrorInfo': {'responseStreamDisconnected': {'httpStatusCode': 503}}}
        reconnect = notice('error', threadId=THREAD, turnId=TURN, error=transient, willRetry=True)
        pipe = ScriptedPipe(reconnect, item(), complete())
        self.assertEqual(adapter._analyze_synthetic(pipe, TEXT), adapter._fixture_wire_receipt(RECEIPT))
        self.assertEqual(sum(frame['method'] == 'turn/start' for frame in pipe.sent), 1)

        for marker in (False, 'true', True):
            details = transient if marker is not True else {'message': 'private traceback', 'codexErrorInfo': 'unauthorized'}
            terminal = notice('error', threadId=THREAD, turnId=TURN, error=details, willRetry=marker)
            with self.subTest(marker=marker), self.assertRaises(adapter.CodexRegistrationError) as failure:
                adapter._analyze_synthetic(ScriptedPipe(terminal, item(), complete()), TEXT)
            self.assertEqual(failure.exception.code, 'auth' if marker is True else 'network')
            self.assertNotIn('private traceback', str(failure.exception))

    def test_reopen_preserves_raw_codex_receipt_until_validation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from schedule_helper import codex_registration as adapter
        from schedule_helper.desktop_store import DesktopStore

        raw = '{"tasks":[],"action":"DELETE_TASK"}'
        answer = adapter._analyze_synthetic(ScriptedPipe(item(raw, wire=True), complete()), TEXT)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "work.db"
            with DesktopStore(path) as store:
                source = store.create_source(TEXT)
                self.assertTrue(store.save_receipt(source, answer, codex_wire=True))
            with DesktopStore(path) as reopened:
                pending = reopened._connection.execute("SELECT response,codex_wire FROM ai_registration_receipts").fetchone()
                self.assertEqual(tuple(pending), (raw, 1))
                self.assertEqual(reopened.replay_receipt(source), "rejected")
                self.assertEqual(reopened.tasks(), [])

    def test_public_entry_cannot_use_test_pipe_or_open_real_material_channel(self):
        from schedule_helper import codex, codex_registration as adapter

        with patch.object(codex, 'registration_transport_available', return_value=False), self.assertRaises(
                adapter.CodexRegistrationError) as error:
            adapter.analyze_receipt(TEXT, [('image/png', PNG)])
        self.assertEqual(error.exception.code, 'isolation_unverified')
        with self.assertRaises(TypeError):
            adapter.analyze_receipt(TEXT, pipe=ScriptedPipe(item(), complete()))

    def test_public_entry_sends_source_only_on_the_official_session_and_thread(self):
        from schedule_helper import codex, codex_registration as adapter

        observed = []
        pipe = ScriptedPipe()
        pipe.events = iter([dict(id=17, result=dict(turn=dict(id=TURN, items=[], status='inProgress'))), item(), complete()])

        @contextmanager
        def verified(deadline, *, max_line, base_instructions):
            self.assertLessEqual(deadline.check(), 150)
            self.assertGreater(max_line, len(PNG))
            self.assertIn('required output-schema', base_instructions)
            self.assertNotIn('합성 공문', base_instructions)
            observed.append('verify')
            try:
                yield pipe, THREAD, 17
            finally:
                observed.append('close')

        with patch.object(codex, 'open_registration_session', verified, create=True):
            answer = adapter.analyze_receipt(TEXT, [('image/png', PNG)],
                transmission_guard=lambda: observed.append('authorize'), on_source_attempt=lambda: observed.append('attempt'))
        self.assertEqual(answer, adapter._fixture_wire_receipt(RECEIPT))
        self.assertEqual(observed, ['verify', 'authorize', 'attempt', 'authorize', 'close'])
        self.assertEqual([(frame['id'], frame['method'], frame['params']['threadId']) for frame in pipe.sent],
                         [(17, 'turn/start', THREAD)])
        self.assertEqual(pipe.sent[0]['params']['input'], [dict(type='text', text=TEXT),
            dict(type='image', url='data:image/png;base64,' + base64.b64encode(PNG).decode())])

    def test_unverified_public_session_never_attempts_a_source_send(self):
        from schedule_helper import codex, codex_registration as adapter
        from schedule_helper.codex_capabilities import CodexCapabilityError

        @contextmanager
        def rejected(deadline, *, max_line, base_instructions):
            raise CodexCapabilityError('filesystem')
            yield

        attempted = Event()
        with patch.object(codex, 'open_registration_session', rejected, create=True):
            with self.assertRaises(adapter.CodexRegistrationError) as error:
                adapter.analyze_receipt(TEXT, [('image/png', PNG)], on_source_attempt=attempted.set)
        self.assertEqual(error.exception.code, 'isolation_unverified')
        self.assertEqual(error.exception.isolation_check, 'filesystem')
        self.assertFalse(attempted.is_set())

    def test_verified_session_never_bypasses_the_selected_source_permission(self):
        from schedule_helper import codex, codex_registration as adapter

        pipe = ScriptedPipe(item(), complete(), thread_already_open=True)

        @contextmanager
        def verified(deadline, *, max_line, base_instructions):
            yield pipe, THREAD, 3

        attempted = Event()
        with patch.object(codex, 'open_registration_session', verified):
            with self.assertRaises(adapter.CodexRegistrationError) as error:
                adapter.analyze_receipt(TEXT, on_source_attempt=attempted.set)
            self.assertEqual(error.exception.code, 'authorization_changed')

            def stale():
                raise ValueError('선택이 바뀌었습니다')

            with self.assertRaisesRegex(ValueError, '선택'):
                adapter.analyze_receipt(TEXT, transmission_guard=stale, on_source_attempt=attempted.set)
        self.assertFalse(attempted.is_set())
        self.assertEqual(pipe.sent, [])

    def test_app_server_pipes_accept_bounded_image_echoes_without_raising_the_default_limit(self):
        import os
        import sys
        from tempfile import TemporaryDirectory
        from schedule_helper._claude_process import CliProcess, Deadline, MAX_LINE, ProcessInterrupted

        line_length = MAX_LINE + 1
        command = [sys.executable, '-I', '-c', f'import sys; sys.stdout.buffer.write(b"x" * {line_length - 1} + b"\\n")']
        with TemporaryDirectory() as work:
            with CliProcess(command, sys.executable, work, dict(os.environ), Deadline(10, None)) as default:
                with self.assertRaises(ProcessInterrupted) as error:
                    default.read()
                self.assertEqual(error.exception.code, 'invalid_response')
            with CliProcess(command, sys.executable, work, dict(os.environ), Deadline(10, None), max_line=line_length) as sized:
                self.assertEqual(len(sized.read()), line_length)
                self.assertIsNone(sized.read())

    def test_wire_schema_requires_all_fields_and_normalizes_only_known_nullable_keys(self):
        from schedule_helper import codex_registration as adapter

        def verify_object_rules(value):
            if isinstance(value, dict):
                if value.get('type') == 'object':
                    self.assertEqual(set(value['properties']), set(value['required']))
                    self.assertIs(value['additionalProperties'], False)
                for child in value.values():
                    verify_object_rules(child)
            elif isinstance(value, list):
                for child in value:
                    verify_object_rules(child)

        verify_object_rules(adapter._receipt_schema())
        wire = json.loads(adapter._fixture_wire_receipt(RECEIPT))
        self.assertIsNone(wire['document'])
        self.assertIsNone(wire['no_action_required'])
        self.assertIsNone(wire['tasks'][0]['schedule'])
        self.assertEqual(adapter.simulate_fixture_receipt(TEXT, [('image/png', PNG)], response=RECEIPT), adapter._fixture_wire_receipt(RECEIPT))
        for key in ('document', 'surprise'):
            changed = dict(wire)
            if key in changed:
                del changed[key]
            else:
                changed[key] = None
            with self.subTest(key=key), self.assertRaises(adapter.CodexRegistrationError):
                adapter.parse_saved_receipt(adapter._analyze_synthetic(ScriptedPipe(item(json.dumps(changed), wire=True), complete()), TEXT))

    def test_reference_only_keeps_non_null_document_and_reason(self):
        from schedule_helper import codex_registration as adapter

        raw = json.dumps({'tasks': [], 'document': {'number': '합성-1', 'sender': None, 'issued': None,
                                                    'evidence': '문서번호: 합성-1'},
                          'no_action_required': '별도 업무 없이 참고'}, ensure_ascii=False)
        self.assertEqual(adapter.parse_saved_receipt(adapter.simulate_fixture_receipt(TEXT, response=raw)), json.loads(raw))

    def test_synthetic_receiver_detects_transformed_payload_or_external_image_reference(self):
        from schedule_helper import codex_registration as adapter

        for parts in ([dict(type='text', text='다른 내용')],
                      [dict(type='text', text=TEXT), dict(type='image', url='https://example.invalid/capture.png')],
                      [dict(type='text', text=TEXT), dict(type='image', url='data:image/png;base64,/w==')]):
            with self.subTest(parts=parts), patch.object(adapter, '_input_parts', return_value=parts), \
                    self.assertRaises(adapter.CodexRegistrationError):
                adapter.simulate_fixture_receipt(TEXT, [('image/png', PNG)], response=RECEIPT)
