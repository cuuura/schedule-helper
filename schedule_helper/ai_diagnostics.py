"""Local support summaries built exclusively from finite diagnostic fields."""
from datetime import datetime, timezone
import json
import re
import sqlite3
import sys

from . import __version__
from .ai_trace import FLAG, MAX_FLAGS, REASONS, SENTINELS, STDERR_LIMIT, is_name
from .ai_selection import CLAUDE, CODEX, engine_label, engine_problem
from .claude import MESSAGES

_ENGINES = (CLAUDE, CODEX)
_OPERATIONS = {"connection": "연결 확인", "analysis": "자료 분석", "registration": "합성 등록 시험"}
_STATUSES = {
    **MESSAGES,
    "verified": "확인됨",
    "login_verified": "구독 로그인 확인",
    "complete": "완료",
    "review_pending": "응답 검증 완료 · 확인 대기",
    "partial": "일부 확인",
    "failed": "실패",
    "unknown": "상태 확인 불가",
    "mismatch": "합성 정답과 불일치",
    "fixture_integrity": "합성 자료 무결성 확인 실패",
    "fixture_error": "합성 자료 확인 실패",
    "storage_failed": "저장 확인 실패",
    "session_disabled": "현재 실행에서 분석 중단",
    "isolation_unverified": "실자료 분석에 필요한 격리 미검증",
    "authorization_changed": "사용할 AI 또는 전송 설정 변경",
    "policy": "실행 또는 전송 정책 제한",
    "unverified": "연결을 확인하지 못함",
    "unsigned_cli": "공식 게시자 서명 확인 실패",
    "login_unverified": "구독 인증 상태 확인 실패",
    "version_unreadable": "CLI 버전 확인 실패",
    "unsupported_platform": "지원되는 실행 환경이 아님",
    "network": "외부 AI 응답 연결 종료",
}
_CODEX_STATUSES = {
    "auth": "ChatGPT 구독 로그인 필요",
    "login_unverified": "ChatGPT 구독 로그인 확인 실패",
    "unavailable": "Codex CLI를 실행하지 못함",
    "unsigned_cli": "공식 OpenAI 게시자 서명 확인 실패",
    "unsupported_cli": "설치된 Codex가 필요한 실행 옵션을 지원하지 않음",
    "native_required": "Windows 네이티브 Codex CLI 필요",
    "login_closed": "Codex 구독 로그인 미완료",
    "timeout": "Codex CLI 응답 제한 시간 초과",
    "cancelled": "Codex 요청 취소",
    "cli_error": "Codex CLI 실행 오류",
    "invalid_response": "Codex 응답 형식 확인 실패",
    "limit": "Codex 구독 사용 한도",
    "network": "Codex 응답 연결 끊김",
}
_PHASES = {
    "connection": "연결 확인", "preparation": "준비", "preflight": "자료 전송 전 점검",
    "response": "응답 수신", "validation": "응답 검증", "storage": "저장 확인", "complete": "완료",
}
_MISMATCHES = {"task_count": "업무 수", "task_identity": "업무 내용", "deadline": "마감일",
               "deadline_evidence": "마감 근거", "unexpected_time": "시각", "unexpected_condition": "조건"}
_NUMBER = r"(?:0|[1-9][0-9]{0,3})"
_VERSION = re.compile(rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}(?:-(?:alpha|beta|rc)(?:\.{_NUMBER})?)?")
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z")
_UNOBSERVED = "미관찰"
_NON_FAILURE = {"verified", "login_verified", "complete", "review_pending", "partial", "cancelled", "login_closed", "unknown"}


def _key(engine, operation):
    return f"ai_diagnostics:v1:{engine}:{operation}"


def _member(value, allowed):
    return value if isinstance(value, str) and value in allowed else None


def _version(value):
    return value if isinstance(value, str) and _VERSION.fullmatch(value) else None


def _safe_fields(engine, operation, values):
    status = _member(values.get("status"), _STATUSES) or "unknown"
    fields = {"status": status}
    phase = _member(values.get("phase"), _PHASES)
    if phase:
        fields["phase"] = phase
    version = _version(values.get("cli_version"))
    if version:
        fields["cli_version"] = version
    elif operation == "connection" and (version := _version(values.get("previous_cli_version"))):
        fields["previous_cli_version"] = version
    attempted = values.get("source_attempted")
    if type(attempted) in (bool, int) and attempted in (0, 1):
        fields["source_attempted"] = bool(attempted)
    if type(values.get("receipt_received")) is bool:
        fields["receipt_received"] = values["receipt_received"]
    registered_count = values.get("registered_count")
    if operation == "analysis" and type(registered_count) is int and 0 <= registered_count <= 20:
        fields["registered_count"] = registered_count
    if operation == "connection" and engine == CLAUDE and type(values.get("custom_config_ignored")) is bool:
        fields["custom_config_ignored"] = values["custom_config_ignored"]
    mismatches = values.get("mismatch_fields")
    if operation == "registration" and status == "mismatch" and isinstance(mismatches, (list, tuple)):
        expected = {value for value in mismatches[:len(_MISMATCHES)] if _member(value, _MISMATCHES)}
        matched = [field for field in _MISMATCHES if field in expected]
        if matched:
            fields["mismatch_fields"] = matched
    return fields


def record(store, engine, operation, *, status, phase=None, cli_version=None,
           source_attempted=None, receipt_received=None, custom_config_ignored=None,
           mismatch_fields=None, registered_count=None):
    """Keep the latest observation and, after a recheck, its last failure."""
    if not _member(engine, _ENGINES) or not _member(operation, _OPERATIONS):
        return False
    fields = _safe_fields(engine, operation, {
        "status": status, "phase": phase, "cli_version": cli_version,
        "source_attempted": source_attempted, "receipt_received": receipt_received,
        "custom_config_ignored": custom_config_ignored,
        "mismatch_fields": mismatch_fields, "registered_count": registered_count,
    })
    if fields["status"] in _NON_FAILURE or (operation == "connection" and "cli_version" not in fields):
        previous = _read(store, engine, operation) or {}
        if operation == "connection" and "cli_version" not in fields:
            if (installed := previous.get("cli_version") or previous.get("previous_cli_version")):
                fields["previous_cli_version"] = installed
        if fields["status"] in _NON_FAILURE and previous:
            failure = previous.get("last_failure") if previous["status"] in _NON_FAILURE else previous
            if failure:
                fields["last_failure"] = failure
    fields["utc"] = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    try:
        store.set_setting(_key(engine, operation), json.dumps(fields, separators=(",", ":")))
    except sqlite3.Error:
        return False
    return True


def _setting(store, key):
    try:
        return store.get_setting(key)
    except sqlite3.Error:
        return None


def _snapshot(engine, operation, values):
    timestamp = values.get("utc") if isinstance(values, dict) else None
    if not isinstance(timestamp, str) or not _TIMESTAMP.fullmatch(timestamp):
        return None
    try:
        datetime.fromisoformat(timestamp)
    except ValueError:
        return None
    return dict(_safe_fields(engine, operation, values), utc=timestamp)


def _read(store, engine, operation):
    raw = _setting(store, _key(engine, operation))
    if not isinstance(raw, str) or len(raw) > 2048:
        return None
    try:
        values = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    current = _snapshot(engine, operation, values)
    if current and current["status"] in _NON_FAILURE:
        previous = _snapshot(engine, operation, values.get("last_failure"))
        if previous and previous["status"] not in _NON_FAILURE:
            current["last_failure"] = previous
    return current


def most_recent_engine(store):
    latest = max(((entry["utc"], engine) for engine in _ENGINES for operation in _OPERATIONS
                  if (entry := _read(store, engine, operation))), default=None)
    return latest[1] if latest else None


def has_records(store, engine):
    return bool(_member(engine, _ENGINES) and any(_read(store, engine, operation) for operation in _OPERATIONS))


def _platform():
    if sys.platform == "win32":
        if hasattr(sys, "getwindowsversion"):
            version = sys.getwindowsversion()
            fields = version.platform_version
            if len(fields) == 3 and all(type(value) is int and 0 <= value < 1_000_000 for value in fields):
                return "Windows " + ".".join(map(str, fields))
        return "Windows"
    return {"linux": "Linux", "darwin": "macOS"}.get(sys.platform, _UNOBSERVED)


def _yes_no(value):
    return {True: "있음", False: "없음", None: _UNOBSERVED}[value]


def _describe(provider, operation, label, record, connection_version):
    if record is None:
        return [f"{label} · {_UNOBSERVED}"]
    status = record["status"]
    summary = _CODEX_STATUSES.get(status, _STATUSES[status]) if provider == CODEX else _STATUSES[status]
    phase = record.get("phase")
    version = record.get("cli_version")
    lines = [f"{label} · {summary} [{status}] · {record['utc']} (UTC)",
             f"  단계 · {_PHASES[phase] + ' [' + phase + ']' if phase else _UNOBSERVED}",
             f"  감지한 CLI 버전 · {version or _UNOBSERVED}"]
    if not version and connection_version:
        lines.append(f"  최근 연결 확인에 기록된 버전 · {connection_version}")
    if "custom_config_ignored" in record:
        lines.append(f"  사용자 설정 경로 지정 감지 · {_yes_no(record['custom_config_ignored'])}")
    if (mismatches := record.get("mismatch_fields")):
        codes = ", ".join(f"{_MISMATCHES[field]} [{field}]" for field in mismatches)
        lines.append(f"  불일치 항목 · {codes}")
    receipt_label = "응답 수신" if operation == "connection" else "등록 응답 수신"
    lines.extend((f"  CLI 자료 전송 시도 · {_yes_no(record.get('source_attempted'))}",
                  f"  {receipt_label} · {_yes_no(record.get('receipt_received'))}"))
    if "registered_count" in record:
        lines.append(f"  등록한 업무 · {record['registered_count']}건")
    return lines


def _operation_report(provider, operation, record, connection_version=None):
    label = _OPERATIONS[operation]
    lines = _describe(provider, operation, label, record, connection_version)
    if record and (failure := record.get("last_failure")):
        lines.extend(_describe(provider, operation, f"이전 {label} 실패", failure, failure.get("previous_cli_version")))
    return lines


def format_report(store, engine=None):
    """Return a Korean plain text report without initiating any provider calls."""
    selection = _member(_setting(store, "ai_engine"), _ENGINES)
    lines = ["ScheduleHelper AI 진단 정보", f"앱 버전 · {__version__}", f"운영체제 · {_platform()}",
             f"선택된 AI · {engine_label(selection)}"]
    for provider in (engine,) if _member(engine, _ENGINES) else _ENGINES:
        lines.extend(("", engine_label(provider)))
        connection = _read(store, provider, "connection")
        previous_version = connection.get("previous_cli_version") if connection else None
        lines.extend(_operation_report(provider, "connection", connection, previous_version))
        version = connection.get("cli_version", previous_version) if connection else None
        lines.extend(_operation_report(provider, "analysis", _read(store, provider, "analysis"), version))
        if provider == CLAUDE:
            lines.extend(_operation_report(provider, "registration", _read(store, provider, "registration"), version))
        else:
            lines.append(engine_problem(CODEX))
    lines.extend(_attempt_report(read_attempts(store), engine))
    return "\n".join(lines) + "\n"


_ATTEMPTS_KEY = "ai_diagnostics:v1:attempts"
_COMMANDS = ("codex exec", "claude -p")
MAX_ATTEMPTS = 5
_PHASE_KEYS = {"preparation": "준비", "response": "응답 수신", "validation": "검증", "total": "전체"}


def _count(value, limit=1_000_000):
    return value if type(value) is int and 0 <= value <= limit else None


def _kind(value):
    return isinstance(value, str) and (is_name(value) or value in SENTINELS)


def _safe_attempt(values):
    if not isinstance(values, dict):
        return None
    engine, timestamp = values.get("engine"), values.get("utc")
    if (not _member(engine, _ENGINES) or not isinstance(timestamp, str) or not _TIMESTAMP.fullmatch(timestamp)
            or not (outcome := _member(values.get("outcome"), _STATUSES))):
        return None
    entry = {"engine": engine, "utc": timestamp, "outcome": outcome}
    if version := _version(values.get("cli_version")):
        entry["cli_version"] = version
    if values.get("command") in _COMMANDS:
        entry["command"] = values["command"]
    flags = values.get("flags")
    if isinstance(flags, list):
        entry["flags"] = [flag for flag in flags[:MAX_FLAGS] if isinstance(flag, str) and FLAG.fullmatch(flag)]
    problems = values.get("option_problems")
    if isinstance(problems, list):
        entry["option_problems"] = [flag for flag in problems[:8] if isinstance(flag, str)
                                    and (FLAG.fullmatch(flag) or flag == "(unknown)")]
    if type(values.get("exit_code")) is int and abs(values["exit_code"]) < 2_000_000_000:
        entry["exit_code"] = values["exit_code"]
    if isinstance(values.get("stderr"), str):
        entry["stderr"] = "".join(char for char in values["stderr"][:STDERR_LIMIT] if char.isprintable())
    if type(values.get("source_attempted")) is bool:
        entry["source_attempted"] = values["source_attempted"]
    durations = values.get("durations")
    if isinstance(durations, dict):
        entry["durations"] = {key: ms for key in _PHASE_KEYS if (ms := _count(durations.get(key), 3_600_000)) is not None}
    counts = values.get("counts")
    if isinstance(counts, dict):
        entry["counts"] = {name: n for name, n in list(counts.items())[:24] if _kind(name) and _count(n) is not None}
    rejected = values.get("rejected")
    if isinstance(rejected, dict):
        entry["rejected"] = {code: n for code, n in rejected.items()
                             if code in REASONS.values() and _count(n, 1000) is not None}
    for key, limit in (("tasks", 1000), ("registered", 20), ("review", 20)):
        if (number := _count(values.get(key), limit)) is not None:
            entry[key] = number
    return entry


def read_attempts(store):
    """The saved analysis attempts, newest first, rebuilt only from finite fields."""
    raw = _setting(store, _ATTEMPTS_KEY)
    if not isinstance(raw, str) or len(raw) > 65536:
        return []
    try:
        rows = json.loads(raw)
    except (ValueError, RecursionError):
        return []
    if not isinstance(rows, list):
        return []
    return [entry for row in rows[:MAX_ATTEMPTS] if (entry := _safe_attempt(row))]


def record_attempt(store, trace, *, outcome, source_attempted=None):
    """Keep the last five analysis attempts: names, counts and timings only, never content."""
    entry = _safe_attempt({
        "engine": trace.engine, "outcome": outcome, "cli_version": trace.cli_version,
        "utc": datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "command": trace.command, "flags": list(trace.flags), "option_problems": list(trace.option_problems),
        "exit_code": trace.exit_code, "stderr": trace.stderr, "source_attempted": source_attempted,
        "durations": trace.durations(), "counts": dict(trace.counts),
        "rejected": dict(trace.rejected), "tasks": trace.tasks, "registered": trace.registered, "review": trace.review,
    })
    if entry is None:
        return False
    try:
        store.set_setting(_ATTEMPTS_KEY, json.dumps([entry, *read_attempts(store)][:MAX_ATTEMPTS],
                                                    ensure_ascii=False, separators=(",", ":")))
    except sqlite3.Error:
        return False
    return True


def _attempt_report(attempts, engine=None):
    attempts = [entry for entry in attempts if engine is None or entry["engine"] == engine]
    if not attempts:
        return []
    lines = ["", f"최근 분석 시도 (최대 {MAX_ATTEMPTS}회, 최신순 · 메시지 이름과 개수만 기록)"]
    for number, entry in enumerate(attempts, 1):
        provider, outcome = entry["engine"], entry["outcome"]
        summary = _CODEX_STATUSES.get(outcome, _STATUSES[outcome]) if provider == CODEX else _STATUSES[outcome]
        lines.append(f"{number}. {engine_label(provider)} · {entry['utc']} (UTC) · {summary} [{outcome}]")
        lines.append(f"   CLI 버전 · {entry.get('cli_version') or _UNOBSERVED}")
        if "source_attempted" in entry:
            lines.append(f"   CLI 자료 전송 시도 · {_yes_no(entry['source_attempted'])}")
        times = " · ".join(f"{label} {entry['durations'][key]}ms" for key, label in _PHASE_KEYS.items()
                           if key in entry.get("durations", {}))
        lines.append(f"   단계별 소요 시간 · {times or _UNOBSERVED}")
        counts = sorted(entry.get("counts", {}).items(), key=lambda pair: (-pair[1], pair[0]))
        lines.append("   주고받은 메시지 · " + (", ".join(f"{name}×{n}" for name, n in counts) or _UNOBSERVED))
        if entry.get("command"):
            flags = " ".join(entry.get("flags", ())) or _UNOBSERVED
            lines.append(f"   실행 · {entry['command']} · 옵션 이름 · {flags}")
        if entry.get("option_problems"):
            lines.append("   CLI가 받아들이지 않은 옵션 · " + ", ".join(entry["option_problems"]))
        if "exit_code" in entry:
            lines.append(f"   종료 코드 · {entry['exit_code']}")
        if entry.get("stderr"):
            lines.append(f"   표준 오류 요약(원문 제외, 앞 {STDERR_LIMIT}자) · {entry['stderr']}")
        if "tasks" in entry:
            rejected = ", ".join(f"{code}×{n}" for code, n in sorted(entry.get("rejected", {}).items()))
            lines.append(f"   응답 업무 수 · {entry['tasks']}건 · 거부된 항목 · {rejected or '없음'}")
        if "registered" in entry or "review" in entry:
            lines.append(f"   자동 등록 · {entry.get('registered', 0)}건 · 확인 대기 · {entry.get('review', 0)}건")
    return lines
