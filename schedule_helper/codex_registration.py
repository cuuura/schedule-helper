"""Register through one-shot `codex exec` calls that return a schema-constrained JSON answer."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from . import ai_cli, ai_trace, codex
from ._claude_process import Deadline, ProcessInterrupted
from .claude import (
    ClaudeError, INSTRUCTIONS, MAX_RECEIPT_BYTES, _input, _read_object, parse_receipt,
)

_MESSAGES = {
    'unavailable': '공식 Windows용 Codex CLI를 찾지 못했습니다. AI 연결 설정에서 설치를 확인하세요.',
    'unsigned_cli': '공식 Windows용 Codex CLI의 게시자 서명을 확인하지 못했습니다.',
    'unsupported_cli': '설치된 Codex가 앱이 쓰는 실행 옵션을 지원하지 않습니다. Codex를 업데이트하세요.',
    'invalid_response': 'Codex 응답의 형식이나 요청 범위를 확인할 수 없습니다.',
    'cancelled': 'Codex 분석을 취소했습니다.',
    'timeout': 'Codex 분석 응답 제한 시간이 지났습니다.',
    'auth': '공식 Codex에서 ChatGPT 구독 로그인을 확인하세요.',
    'limit': 'Codex 구독 사용량 또는 요청 한도에 도달했습니다.',
    'network': 'Codex 응답 연결이 끊겼습니다.',
    'cli_error': 'Codex 등록 요청을 완료하지 못했습니다.',
    'authorization_changed': '전송 전에 선택한 자료와 전송 정책을 다시 확인하세요.',
}
# The features and settings a one-shot analysis never needs. A CLI that does not know one of them is run without it.
_DISABLED_FEATURES = ('shell_tool', 'apps', 'plugins', 'hooks', 'multi_agent', 'browser_use', 'computer_use',
                      'image_generation')
_OPTIONAL_CONFIG = ('web_search="disabled"',)
_REGISTRATION_INSTRUCTIONS = INSTRUCTIONS + (
    '\nFollow the required output-schema keys. Use null for optional data that is absent or unknown.'
)
_MAX_ANSWER_FILE = 1024 * 1024


class CodexRegistrationError(ValueError):
    """A fixed product message that does not disclose a provider payload or response."""

    def __init__(self, code, *, cli_version=None):
        self.code = code if code in _MESSAGES else 'cli_error'
        self.cli_version = cli_version
        super().__init__(_MESSAGES[self.code])

    def add_version(self, version):
        if version is not None and self.cli_version is None:
            self.cli_version = version


def _deadline(timeout, cancel):
    if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('분석 제한 시간을 확인하세요.')
    return Deadline(timeout, cancel)


def _stored_credentials_mode():
    """The user's own credential-store choice (file, keyring or auto), so the default login is found without user config."""
    try:
        config = (Path(codex._environment('').get('CODEX_HOME') or Path.home() / '.codex') / 'config.toml')
        found = re.search(r'^\s*cli_auth_credentials_store\s*=\s*"(file|keyring|auto)"', config.read_text(encoding='utf-8'),
                          re.M)
    except (OSError, UnicodeError):
        return None
    return found.group(1) if found else None


def _toml(value):
    return json.dumps(value)


def _exec_options(work, schema_path, answer_path, instructions_path, image_paths):
    Option = ai_cli.Option
    options = [
        Option(('--skip-git-repo-check',), ('--skip-git-repo-check',), droppable=False),
        Option(('--ephemeral',), ('--ephemeral',), droppable=False),
        Option(('-s', 'read-only'), ('--sandbox', 'sandbox'), droppable=False),
        Option(('--output-schema', str(schema_path)), ('--output-schema',), droppable=False),
        Option(('-o', str(answer_path)), ('--output-last-message',), droppable=False),
        Option(('-c', f'model_instructions_file={_toml(str(instructions_path))}'), ('model_instructions_file',),
               droppable=False),
        Option(('--ignore-user-config',), ('--ignore-user-config',)),
        Option(('--ignore-rules',), ('--ignore-rules',)),
        Option(('--color', 'never'), ('--color',)),
    ]
    if (mode := _stored_credentials_mode()) is not None:
        options.append(Option(('-c', f'cli_auth_credentials_store={_toml(mode)}'), ('cli_auth_credentials_store',)))
    options.extend(Option(('-c', setting), (setting.split('=')[0],)) for setting in _OPTIONAL_CONFIG)
    options.extend(Option(('--disable', name), (name,)) for name in _DISABLED_FEATURES)
    options.extend(Option(('-i', str(path)), ('--image',), droppable=False) for path in image_paths)
    options.append(Option(('-',), (), droppable=False))
    return options


def _exchange(path, work, text, images, deadline, on_source_attempt, transmission_guard):
    env = codex._environment(str(work))
    schema_path, answer_path = work / 'schema.json', work / 'answer.txt'
    instructions_path = work / 'instructions.txt'
    schema_path.write_text(json.dumps(_receipt_schema(), ensure_ascii=False), encoding='utf-8')
    instructions_path.write_text(_REGISTRATION_INSTRUCTIONS, encoding='utf-8')
    image_paths = []
    for number, (mime, data) in enumerate(images, 1):
        image = work / f'capture-{number}.{"png" if mime == "image/png" else "jpg"}'
        image.write_bytes(data)
        image_paths.append(image)
    options = _exec_options(work, schema_path, answer_path, instructions_path, image_paths)
    transmission_guard()
    deadline.check()
    ai_trace.mark('sent')
    if on_source_attempt is not None:
        on_source_attempt()
    command, program = codex._launcher(path)
    run, kept, _dropped = ai_cli.run_with_fallback([*command, 'exec'], options, program, str(work), env, deadline,
                                                   stdin=text.encode('utf-8'),
                                                   base_labels=('exec',))
    stderr_text = ai_cli.summarize_stderr(run.stderr, text, limit=8000)
    ai_trace.exit_status(run.returncode, stderr_text[:ai_cli.STDERR_SUMMARY])
    if run.returncode != 0:
        problem = ai_cli.rejected_option(run.stderr.decode('utf-8', errors='replace'), kept)
        if problem:
            ai_trace.option_problem(problem)
            raise CodexRegistrationError('unsupported_cli')
        raise CodexRegistrationError(ai_cli.classify_failure(stderr_text))
    answer = ''
    try:
        if answer_path.is_file() and answer_path.stat().st_size <= _MAX_ANSWER_FILE:
            answer = answer_path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        answer = ''
    reply = ai_cli.extract_json_object(answer) or ai_cli.extract_json_object(run.stdout.decode('utf-8', errors='replace'))
    try:
        if not reply or '\0' in reply or len(reply.encode('utf-8')) > MAX_RECEIPT_BYTES:
            raise ValueError
    except ValueError:
        raise CodexRegistrationError('invalid_response') from None
    return reply


def analyze_receipt(text, images=(), *, timeout=150.0, cancel=None, transmission_guard=None, on_source_attempt=None):
    """Send one approved source through `codex exec` and return its final JSON answer for durable storage."""
    text, images = _input(text, images)
    deadline = _deadline(timeout, cancel)
    version = None
    ai_trace.command_kind('codex exec')
    try:
        deadline.check()
        if not callable(transmission_guard):
            raise CodexRegistrationError('authorization_changed')
        transmission_guard()
        with TemporaryDirectory(prefix='schedule-codex-registration-') as location:
            work = Path(location)
            with codex._signed_installation(work, deadline) as path:
                try:
                    version = codex._installed_version(path, work, codex._environment(str(work)), deadline)
                except ProcessInterrupted as failure:
                    if failure.code != 'version_unreadable':
                        raise
                ai_trace.version(version)
                return _exchange(path, work, text, images, deadline, on_source_attempt, transmission_guard)
    except CodexRegistrationError as failure:
        failure.add_version(version)
        raise
    except ProcessInterrupted as failure:
        raise CodexRegistrationError(failure.code, cli_version=version) from None
    except OSError:
        raise CodexRegistrationError('cli_error', cli_version=version) from None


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
    """Round-trip a synthetic answer through the wire format and its shape check, with no process or account."""
    _input(text, images)
    try:
        return _fixture_wire_receipt(response)
    except (ValueError, TypeError, RecursionError):
        raise CodexRegistrationError('invalid_response') from None


def _preflight():
    """Cheap check on the calling thread: is any Codex CLI installed? Returns an error code or None.

    When the transport is replaced (a test double for the executable), the real machine is not consulted."""
    if codex._signed_installation is not _REAL_SIGNED_INSTALLATION or codex._launcher is not _REAL_LAUNCHER:
        return None
    if not codex.registration_transport_available():
        return "unavailable"
    try:
        return None if any(candidate.is_file() for candidate in codex._candidates()) else "unavailable"
    except OSError:
        return None


_REAL_SIGNED_INSTALLATION, _REAL_LAUNCHER = codex._signed_installation, codex._launcher
analyze_receipt.preflight = _preflight  # the dialog asks before it closes and hands the work to the background
