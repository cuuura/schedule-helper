"""Codex app-server registration after provider verification of the same session."""
from __future__ import annotations

import base64
from collections import deque
import json
import math

from . import ai_trace
from ._claude_process import Deadline, ProcessInterrupted
from .claude import (
    ClaudeError, INSTRUCTIONS, MAX_IMAGE_TOTAL, MAX_INPUT_CHARS,
    MAX_RECEIPT_BYTES, _input, _read_object, parse_receipt,
)
from . import codex
from .codex import ISOLATION_MESSAGE
from .codex_capabilities import _workspace_routing_plan

_MESSAGES = {
    'isolation': 'Codex 분석 응답을 차단했습니다.',
    'isolation_unverified': ISOLATION_MESSAGE,
    'unavailable': '공식 Windows용 Codex CLI를 찾지 못했습니다. AI 연결 설정에서 설치를 확인하세요.',
    'unsigned_cli': '공식 Windows용 Codex CLI의 게시자 서명을 확인하지 못했습니다.',
    'version_unreadable': '설치된 Codex CLI 버전을 확인하지 못했습니다.',
    'version_changed': 'Codex CLI 버전이 바뀌었습니다. 연결을 다시 확인하세요.',
    'invalid_response': 'Codex 등록 응답의 형식이나 요청 범위를 확인할 수 없습니다.',
    'cancelled': 'Codex 분석을 취소했습니다.',
    'timeout': 'Codex 분석 응답 제한 시간이 지났습니다.',
    'auth': '공식 Codex에서 ChatGPT 구독 로그인을 확인하세요.',
    'limit': 'Codex 구독 사용량 또는 요청 한도에 도달했습니다.',
    'network': 'Codex 응답 연결이 끊겼습니다.',
    'cli_error': 'Codex 등록 요청을 완료하지 못했습니다.',
    'authorization_changed': '전송 전에 선택한 자료와 전송 정책을 다시 확인하세요.',
}
# The app-server can echo the user message, including base64 image URLs, in its items.
_MAX_FRAME = 4 * ((MAX_IMAGE_TOTAL + 2) // 3) + 4 * MAX_INPUT_CHARS + 256 * 1024
_MAX_TRANSCRIPT = 3 * _MAX_FRAME
_MAX_EVENTS = 4096
_PASSIVE = {
    'account/updated', 'account/rateLimits/updated', 'thread/started', 'thread/status/changed',
    'thread/tokenUsage/updated', 'turn/started', 'item/reasoning/summaryTextDelta',
    'item/reasoning/summaryPartAdded', 'item/reasoning/textDelta',
    # Codex 0.174 announces its remote-control state (params: status, serverName, installationId, environmentId).
    'remoteControl/status/changed',
}
_PRELUDE = {'account/updated', 'account/rateLimits/updated', 'thread/started', 'thread/status/changed',
            'remoteControl/status/changed'}
_ITEM_EVENTS = {'item/started', 'item/completed'}
_DISPLAY_NOTICES = {'turn/moderationMetadata', 'model/verification', 'model/safetyBuffering/updated'}
_NOTIFICATION_TYPES = _PASSIVE | _ITEM_EVENTS | _DISPLAY_NOTICES | {'item/agentMessage/delta', 'turn/completed', 'error', 'warning'}
_DISABLED_CODE_MODE_WARNING = (
    'Code Mode is unavailable because code-mode host is disabled. Code mode will fail closed; '
    'enable `features.code_mode_host` and install `codex-code-mode-host`.'
)
_PASSIVE_ITEMS = {'userMessage', 'reasoning', 'agentMessage'}
_REJECTED_METHODS = {
    'model/rerouted': 'response_model_route',
    'attestation/generate': 'response_attestation',
    'thread/settings/updated': 'response_thread_settings',
    'item/commandExecution/requestApproval': 'response_command',
    'item/commandExecution/terminalInteraction': 'response_command',
    'item/commandExecution/outputDelta': 'response_command',
    'command/exec/outputDelta': 'response_command',
    'process/outputDelta': 'response_command',
    'process/exited': 'response_command',
    'item/fileChange/requestApproval': 'response_file',
    'item/fileChange/outputDelta': 'response_file',
    'item/fileChange/patchUpdated': 'response_file',
    'turn/diff/updated': 'response_file',
    'item/tool/call': 'response_mcp',
    'item/tool/requestUserInput': 'response_mcp',
    'item/mcpToolCall/progress': 'response_mcp',
    'mcpServer/elicitation/request': 'response_mcp',
    'mcpServer/event/stream/notification': 'response_mcp',
    'account/chatgptAuthTokens/refresh': 'response_account',
    'account/gatewayOAuth/changed': 'response_account',
    'account/login/completed': 'response_account',
}
_REJECTED_ITEMS = {'commandExecution': 'response_command', 'fileChange': 'response_file',
                   'mcpToolCall': 'response_mcp', 'dynamicToolCall': 'response_mcp'}
_FINAL_PHASES = {None, 'finalAnswer', 'final_answer'}
_INTERIM_PHASES = {'commentary', 'partial_answer', 'partialAnswer'}
_REGISTRATION_INSTRUCTIONS = INSTRUCTIONS + (
    '\nFollow the required output-schema keys. Use null for optional data that is absent or unknown.'
)


class CodexRegistrationError(ValueError):
    """A fixed product message that does not disclose a provider payload or response."""

    def __init__(self, code, *, isolation_check=None, cli_version=None):
        self.code = code if code in _MESSAGES else 'cli_error'
        self.isolation_check = None
        self.cli_version = None
        message = _MESSAGES[self.code]
        if self.code in ('isolation', 'isolation_unverified') and isinstance(isolation_check, str):
            from .codex_capabilities import CAPABILITY_CHECKS

            if detail := CAPABILITY_CHECKS.get(isolation_check):
                self.isolation_check = isolation_check
                problem = codex.version_problem(cli_version) if isolation_check == 'version' else None
                message = f'Codex 분석을 시작하지 못했습니다. {problem}' if problem else f'{message} {detail}'
        super().__init__(message)
        self.add_version(cli_version)

    def add_version(self, version):
        """Remember the CLI release of the process that failed; a release newer than the verified one is explained."""
        if version is None or self.cli_version is not None:
            return
        self.cli_version = version
        if self.isolation_check not in (None, 'version'):
            if note := codex.unverified_version_note(version, self.isolation_check):
                self.args = (f'{self.args[0]} {note}',)


def analyze_receipt(text, images=(), *, timeout=150.0, cancel=None, transmission_guard=None,
                    on_source_attempt=None, required_version=None):
    """Send one approved source turn through the official verified-session gateway."""
    deadline = _RegistrationDeadline(timeout, cancel)
    deadline.check()
    observed_version = None
    profile_options = {} if required_version is None else {'required_version': required_version}
    try:
        with codex.open_registration_session(deadline, max_line=_MAX_FRAME,
                                             base_instructions=_REGISTRATION_INSTRUCTIONS,
                                             **profile_options) as (pipe, thread_id, next_request_id):
            observed_version = getattr(pipe, "verified_cli_version", None)
            ai_trace.version(observed_version)
            if type(next_request_id) is not int or next_request_id <= 0:
                raise CodexRegistrationError('isolation', isolation_check='response_turn')
            if not callable(transmission_guard):
                raise CodexRegistrationError('authorization_changed')
            return _read_source_receipt(_JsonLines(pipe, deadline), _identifier(thread_id), next_request_id,
                                        _input_parts(text, images), transmission_guard, on_source_attempt)
    except CodexRegistrationError as failure:
        failure.add_version(observed_version)
        raise
    except ProcessInterrupted as failure:
        code = 'isolation_unverified' if failure.code == 'isolation' else failure.code
        raise CodexRegistrationError(code, isolation_check=getattr(failure, 'isolation_check', None),
                                     cli_version=getattr(failure, 'cli_version', None)) from None
    except OSError:
        raise CodexRegistrationError('cli_error') from None


class _RegistrationDeadline(Deadline):
    def __init__(self, timeout, cancel):
        if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('분석 제한 시간을 확인하세요.')
        super().__init__(timeout, cancel)

    def check(self):
        try:
            return super().check()
        except ProcessInterrupted as failure:
            raise CodexRegistrationError(failure.code) from None


def _object_schema(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


def _receipt_schema():
    text = {'type': 'string'}
    optional_text = {'type': ['string', 'null']}
    schedule = _object_schema({key: optional_text for key in ('period_start', 'period_end', 'period_evidence',
                                                              'recommended_start', 'recommended_finish',
                                                              'start_time', 'start_time_evidence')})
    task = _object_schema({
        'title': text, 'due_date': optional_text,
        'date_status': {'type': 'string', 'enum': ['none', 'explicit', 'inferred', 'unreadable']},
        'date_evidence': optional_text, 'due_time': optional_text, 'due_time_evidence': optional_text, 'condition': optional_text,
        'category': optional_text, 'category_evidence': optional_text,
        'group_label': optional_text, 'group_evidence': optional_text,
        'schedule': {'anyOf': [schedule, {'type': 'null'}]},
    })
    document = _object_schema({'number': optional_text, 'sender': optional_text, 'issued': optional_text, 'evidence': text})
    return _object_schema({'tasks': {'type': 'array', 'items': task},
                           'document': {'anyOf': [document, {'type': 'null'}]}, 'no_action_required': optional_text})


def _shape(schema, value, *, fill=False):
    """Verify all wire object keys, or add nullable positions for a product-format fixture."""
    if 'anyOf' in schema:
        return None if value is None else _shape(schema['anyOf'][0], value, fill=fill)
    if schema['type'] == 'object':
        fields = schema['properties']
        # Receipts saved before event times existed lack the two late keys; they stay readable.
        missing = fields.keys() - value.keys() - _LATE_KEYS if isinstance(value, dict) else None
        if not isinstance(value, dict) or value.keys() - fields.keys() or (not fill and missing):
            raise CodexRegistrationError('invalid_response')
        return {name: _shape(rule, value.get(name), fill=fill) for name, rule in fields.items()}
    if schema['type'] == 'array':
        # More than 20 rows are trimmed by the lenient parser instead of rejecting the whole response.
        if not isinstance(value, list) or len(value) > 100:
            raise CodexRegistrationError('invalid_response')
        return [_shape(schema['items'], row, fill=fill) for row in value]
    types = schema['type']
    if value is None and isinstance(types, list) and 'null' in types:
        return None
    if not isinstance(value, str) or ('enum' in schema and value not in schema['enum']):
        raise CodexRegistrationError('invalid_response')
    return value


_LATE_KEYS = frozenset({'start_time', 'start_time_evidence'})


def parse_saved_receipt(raw, *, lenient=False):
    try:
        reply = _shape(_receipt_schema(), _read_object(raw, MAX_RECEIPT_BYTES))
        for key in ('document', 'no_action_required'):
            if reply[key] is None:
                del reply[key]
        for task in reply['tasks']:
            for key in ('due_time', 'due_time_evidence', 'condition', 'category', 'category_evidence',
                        'group_label', 'group_evidence', 'schedule'):
                if task[key] is None:
                    del task[key]
        compatible = json.dumps(reply, ensure_ascii=False, separators=(',', ':'))
        return parse_receipt(compatible, lenient=lenient)
    except (ClaudeError, ValueError, TypeError, RecursionError):
        raise CodexRegistrationError('invalid_response') from None


def _fixture_wire_receipt(response):
    parse_receipt(response)
    return json.dumps(_shape(_receipt_schema(), _read_object(response, MAX_RECEIPT_BYTES), fill=True),
                      ensure_ascii=False, separators=(',', ':'))


def simulate_fixture_receipt(text, images=(), *, response, cancel=None):
    """Round-trip a synthetic answer and check the original fixture at an in-memory receiver."""
    text, images = _input(text, images)
    try:
        answer = _fixture_wire_receipt(response)
    except (ValueError, TypeError, RecursionError):
        raise CodexRegistrationError('invalid_response') from None
    return _analyze_synthetic(_FixturePipe(text, images, answer), text, images, cancel=cancel)


class _FixturePipe:
    def __init__(self, text, images, response):
        self.text = text
        self.images = images
        self.response = response
        self.packets = deque()
        self.methods = iter(('initialize', 'initialized', 'thread/start', 'turn/start'))

    def send(self, raw):
        frame = _read_object(raw, _MAX_FRAME)
        method = frame.get('method')
        if method != next(self.methods, None):
            raise CodexRegistrationError('invalid_response')
        identifier = frame.get('id')
        thread, turn = 'fixture-thread', 'fixture-turn'
        if method == 'initialize':
            self.packets.append({'id': identifier, 'result': {'userAgent': 'schedule-helper-in-memory-fixture'}})
        elif method == 'thread/start':
            self.packets.append({'id': identifier, 'result': {'thread': {'id': thread}}})
        elif method == 'turn/start':
            params = frame['params']
            if params.get('threadId') != thread:
                raise CodexRegistrationError('invalid_response')
            self._check_source(params.get('input'))
            self.packets.extend((
                {'id': identifier, 'result': {'turn': {'id': turn, 'status': 'inProgress', 'items': []}}},
                {'method': 'item/completed', 'params': {'threadId': thread, 'turnId': turn, 'item': {
                    'id': 'fixture-message', 'type': 'agentMessage', 'text': self.response, 'phase': 'final_answer',
                }}},
                {'method': 'turn/completed', 'params': {'threadId': thread, 'turn': {
                    'id': turn, 'status': 'completed', 'items': [], 'error': None,
                }}},
            ))

    def _check_source(self, parts):
        if (not isinstance(parts, list) or len(parts) != len(self.images) + 1 or
                parts[0] != {'type': 'text', 'text': self.text}):
            raise CodexRegistrationError('invalid_response')
        for item, (media, original) in zip(parts[1:], self.images):
            if (not isinstance(item, dict) or set(item) != {'type', 'url'} or item['type'] != 'image' or
                    not isinstance(item['url'], str)):
                raise CodexRegistrationError('invalid_response')
            header, separator, encoded = item['url'].partition(',')
            if not separator or header != f'data:{media};base64':
                raise CodexRegistrationError('invalid_response')
            try:
                copied = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise CodexRegistrationError('invalid_response') from None
            if copied != original:
                raise CodexRegistrationError('invalid_response')

    def read(self):
        if self.packets:
            return (json.dumps(self.packets.popleft(), ensure_ascii=False) + '\n').encode('utf-8')
        return None


def _input_parts(text, images):
    text, images = _input(text, images)
    return [{'type': 'text', 'text': text}, *(
        {'type': 'image', 'url': f'data:{mime};base64,' + base64.b64encode(data).decode('ascii')}
        for mime, data in images
    )]


def _identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128 or any(ord(char) < 32 for char in value):
        raise CodexRegistrationError('invalid_response')
    return value


def _provider_error(value):
    if not isinstance(value, dict):
        return CodexRegistrationError('invalid_response')
    data = value.get('data')
    info = value.get('codexErrorInfo') or (data.get('codexErrorInfo') if isinstance(data, dict) else None)
    if info == 'unauthorized':
        return CodexRegistrationError('auth')
    if info in ('usageLimitExceeded', 'sessionBudgetExceeded', 'rateLimitExceeded', 'apiKeySpendLimitExceeded',
                'projectSpendLimitExceeded', 'organizationSpendLimitExceeded'):
        return CodexRegistrationError('limit')
    if isinstance(info, dict):
        for kind in ('httpConnectionFailed', 'responseStreamConnectionFailed', 'responseStreamDisconnected',
                     'responseTooManyFailedAttempts'):
            if isinstance(details := info.get(kind), dict):
                status = details.get('httpStatusCode')
                return CodexRegistrationError({401: 'auth', 403: 'auth', 408: 'timeout', 429: 'limit', 504: 'timeout'}.get(
                    status if type(status) is int else None, 'network'))
    return CodexRegistrationError('cli_error')


def _bounded_text(value):
    if not isinstance(value, str):
        raise CodexRegistrationError('invalid_response')
    try:
        size = len(value.encode('utf-8'))
    except UnicodeEncodeError:
        raise CodexRegistrationError('invalid_response') from None
    if size > MAX_RECEIPT_BYTES:
        raise CodexRegistrationError('invalid_response')
    return size


def _passive_item(value, method=None):
    if not isinstance(value, dict) or not isinstance(value.get('type'), str):
        raise CodexRegistrationError('invalid_response')
    if value['type'] not in _PASSIVE_ITEMS:
        if method and ai_trace.is_name(value['type']):
            ai_trace.reject(f"{method}:{value['type']}")
        raise CodexRegistrationError('isolation', isolation_check=_REJECTED_ITEMS.get(value['type'], 'response_item'))
    return value


def _moderation_is_clear(decision, *, targeted=False):
    if decision is None:
        return True
    if not isinstance(decision, dict):
        return False
    fields = {'moderated', 'display', 'promptWellbeingResults'}
    if targeted:
        fields.add('item_id')
        try:
            _identifier(decision.get('item_id'))
        except CodexRegistrationError:
            return False
    return (decision.keys() <= fields and decision.get('moderated') is False and decision.get('display') is None
            and decision.get('promptWellbeingResults') in (None, []))


def _has_display_notice_shape(method, params):
    details = params.keys() - {'threadId', 'turnId'}
    if method == 'turn/moderationMetadata':
        if details != {'metadata'}:
            return False
        metadata = params['metadata']
        if metadata is None:
            return True
        if not isinstance(metadata, dict):
            return False
        if ({'safety_block', 'safety_recourse'} & metadata.keys()
                or not _moderation_is_clear(metadata.get('final_answer_moderation'), targeted=True)):
            raise CodexRegistrationError('isolation', isolation_check='response_moderation')
        return metadata.keys() <= {'presentation', 'final_answer_moderation'} and metadata.get('presentation') in (None, 'inline')
    if method == 'model/verification':
        verifications = params.get('verifications')
        return (details == {'verifications'} and isinstance(verifications, list) and len(verifications) <= 32
                and all(value == 'trustedAccessForCyber' for value in verifications))
    required = {'model', 'useCases', 'reasons', 'showBufferingUi'}
    if not required <= details <= required | {'fasterModel'} or type(params['showBufferingUi']) is not bool:
        return False
    try:
        _identifier(params['model'])
        if params.get('fasterModel') is not None:
            _identifier(params['fasterModel'])
        for values in (params['useCases'], params['reasons']):
            if not isinstance(values, list) or len(values) > 32:
                return False
            for value in values:
                _identifier(value)
    except CodexRegistrationError:
        return False
    return True


class _JsonLines:
    def __init__(self, pipe, deadline):
        self.pipe = pipe
        self.deadline = deadline
        self.subscription_plan = getattr(pipe, 'verified_subscription_plan', None)
        self.code_mode_host_disabled = getattr(pipe, 'verified_code_mode_host_disabled', False) is True
        self.events = 0
        self.size = 0

    def send(self, frame, *, before_send=None):
        self.deadline.check()
        raw = (json.dumps(frame, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        if len(raw) > _MAX_FRAME:
            raise CodexRegistrationError('invalid_response')
        self.deadline.check()
        if before_send is not None:
            before_send()
        try:
            self.pipe.send(raw)
        except ProcessInterrupted as failure:
            raise CodexRegistrationError(failure.code) from None
        except OSError:
            raise CodexRegistrationError('network') from None
        self.deadline.check()

    def receive(self):
        while True:
            if (frame := self._receive_one()) is not None:
                return frame

    def _receive_one(self):
        """The next frame, or None for an unknown notification that is ignored (and named for diagnostics)."""
        self.deadline.check()
        try:
            raw = self.pipe.read()
        except ProcessInterrupted as failure:
            raise CodexRegistrationError(failure.code) from None
        except OSError:
            raise CodexRegistrationError('network') from None
        self.deadline.check()
        self.events += 1
        if not isinstance(raw, bytes) or self.events > _MAX_EVENTS or len(raw) > _MAX_FRAME:
            raise CodexRegistrationError('invalid_response')
        self.size += len(raw)
        if self.size > _MAX_TRANSCRIPT:
            raise CodexRegistrationError('invalid_response')
        try:
            frame = _read_object(raw, _MAX_FRAME)
        except (ClaudeError, ValueError, TypeError, RecursionError):
            raise CodexRegistrationError('invalid_response') from None
        if 'method' not in frame:
            ai_trace.count(ai_trace.RESPONSE)
        else:
            method = frame['method']
            ai_trace.count(method)
            if 'id' in frame or not isinstance(method, str) or method in _REJECTED_METHODS:
                fallback = 'response_server_request' if 'id' in frame else 'response_notification'
                check = _REJECTED_METHODS.get(method, fallback) if isinstance(method, str) else fallback
                ai_trace.reject(method)
                raise CodexRegistrationError('isolation', isolation_check=check)
            if method not in _NOTIFICATION_TYPES:
                # A notification the app does not know asks for nothing; only its name is kept.
                if not ai_trace.is_name(method):
                    raise CodexRegistrationError('isolation', isolation_check='response_notification')
                ai_trace.ignore(method)
                return None
            params = frame.get('params')
            if not isinstance(params, dict):
                if method in _DISPLAY_NOTICES or method == 'warning':
                    ai_trace.reject(method)
                    raise CodexRegistrationError('isolation', isolation_check='response_notification')
                raise CodexRegistrationError('invalid_response')
            if method == 'account/updated':
                if self.subscription_plan is None or _workspace_routing_plan(params) != self.subscription_plan:
                    raise CodexRegistrationError('isolation', isolation_check='response_account')
            elif method in _ITEM_EVENTS:
                _passive_item(params.get('item'), method)
            elif method == 'turn/completed':
                turn = params.get('turn')
                if not isinstance(turn, dict) or not isinstance(turn.get('items'), list):
                    raise CodexRegistrationError('invalid_response')
                for item in turn['items']:
                    _passive_item(item, method)
        return frame

    def request(self, identifier, method, params, pending, *, before_send=None):
        self.send({'id': identifier, 'method': method, 'params': params}, before_send=before_send)
        while True:
            frame = self.receive()
            if 'method' in frame:
                pending.append(frame)
                continue
            if type(frame.get('id')) is not int or frame['id'] != identifier or ('result' in frame) == ('error' in frame):
                raise CodexRegistrationError('invalid_response')
            if 'error' in frame:
                raise _provider_error(frame['error'])
            if not isinstance(frame['result'], dict):
                raise CodexRegistrationError('invalid_response')
            return frame['result']


def _analyze_synthetic(pipe, text, images=(), *, timeout=150.0, cancel=None, transmission_guard=None,
                       on_source_attempt=None):
    """Exercise the generated app-server contract using an injected, local synthetic JSONL pipe."""
    deadline = _RegistrationDeadline(timeout, cancel)
    deadline.check()
    source = _input_parts(text, images)
    wire = _JsonLines(pipe, deadline)
    pending = []
    initialized = wire.request(1, 'initialize', {'clientInfo': {'name': 'schedule-helper', 'version': '1'}}, pending)
    _identifier(initialized.get('userAgent'))
    wire.send({'method': 'initialized'})
    started = wire.request(2, 'thread/start', {'ephemeral': True, 'approvalPolicy': 'never', 'sandbox': 'read-only',
                                              'baseInstructions': _REGISTRATION_INSTRUCTIONS}, pending)
    thread = started.get('thread')
    thread_id = _identifier(thread.get('id') if isinstance(thread, dict) else None)
    if any(frame['method'] not in _PRELUDE for frame in pending):
        raise CodexRegistrationError('invalid_response')
    return _read_source_receipt(wire, thread_id, 3, source, transmission_guard, on_source_attempt)


def _read_source_receipt(wire, thread_id, identifier, source, transmission_guard, on_source_attempt=None):
    def before_send():
        if transmission_guard is not None:
            transmission_guard()
        wire.deadline.check()
        ai_trace.mark('sent')
        if on_source_attempt is not None:
            on_source_attempt()

    pending = []
    started = wire.request(identifier, 'turn/start', {'threadId': thread_id, 'input': source,
                           'outputSchema': _receipt_schema()}, pending, before_send=before_send)
    turn = started.get('turn')
    if not isinstance(turn, dict) or turn.get('status') != 'inProgress' or turn.get('items') != []:
        raise CodexRegistrationError('invalid_response')
    raw = _read_turn(wire, thread_id, _identifier(turn.get('id')), pending)
    if transmission_guard is not None:
        transmission_guard()
    wire.deadline.check()
    return raw


def _read_turn(wire, thread_id, turn_id, pending):
    final = None
    delta_size = 0
    prefetched = iter(pending)
    while True:
        frame = next(prefetched, None) or wire.receive()
        method, params = frame.get('method'), frame.get('params')
        if method is None:
            raise CodexRegistrationError('invalid_response')
        if method == 'warning':
            # Pinned CLI models can request Code Mode independently of the feature
            # defaults. Consume only the exact notice for our intentionally disabled host.
            if not wire.code_mode_host_disabled or params != {'threadId': thread_id, 'message': _DISABLED_CODE_MODE_WARNING}:
                ai_trace.reject('warning')
                raise CodexRegistrationError('isolation', isolation_check='response_notification')
            continue
        if method in _DISPLAY_NOTICES:
            if params.get('threadId') != thread_id or params.get('turnId') != turn_id:
                raise CodexRegistrationError('isolation', isolation_check='response_turn')
            try:
                shaped = _has_display_notice_shape(method, params)
            except CodexRegistrationError:
                ai_trace.reject(method)
                raise
            if not shaped:
                ai_trace.reject(method)
                raise CodexRegistrationError('isolation', isolation_check='response_notification')
            continue
        if method in _PASSIVE or params.get('threadId') != thread_id:
            continue
        if method == 'turn/completed':
            completed = params.get('turn')
            if not isinstance(completed, dict):
                raise CodexRegistrationError('invalid_response')
            if completed.get('id') != turn_id:
                continue
            if completed.get('status') == 'interrupted':
                raise CodexRegistrationError('cancelled')
            if completed.get('status') == 'failed':
                raise _provider_error(completed.get('error'))
            if completed.get('status') != 'completed' or completed.get('error') is not None or not isinstance(completed.get('items'), list):
                raise CodexRegistrationError('invalid_response')
            for item in completed['items']:
                final = _append_final(_passive_item(item), final)
            if final is None:
                raise CodexRegistrationError('invalid_response')
            return final[1]
        if params.get('turnId') != turn_id:
            continue
        if method == 'item/completed':
            final = _append_final(params['item'], final)
        elif method == 'item/agentMessage/delta':
            _identifier(params.get('itemId'))
            delta_size += _bounded_text(params.get('delta'))
            if delta_size > MAX_RECEIPT_BYTES:
                raise CodexRegistrationError('invalid_response')
        elif method == 'error':
            failure = _provider_error(params.get('error'))
            # The server can reconnect within this same turn. Only a recognized
            # transient connection notice can precede a usable terminal reply.
            if params.get('willRetry') is True and failure.code == 'network':
                continue
            raise failure


def _append_final(item, previous):
    if item['type'] != 'agentMessage':
        return previous
    if not _moderation_is_clear(item.get('moderation')):
        raise CodexRegistrationError('isolation', isolation_check='response_moderation')
    text = item.get('text')
    _bounded_text(text)
    phase = item.get('phase')
    if phase is not None and not isinstance(phase, str):
        raise CodexRegistrationError('invalid_response')
    if phase in _INTERIM_PHASES:
        return previous
    if phase not in _FINAL_PHASES or not text.strip():
        raise CodexRegistrationError('invalid_response')
    current = (_identifier(item.get('id')), text)
    if previous is not None and current != previous:
        raise CodexRegistrationError('invalid_response')
    return current
