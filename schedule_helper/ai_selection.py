"""A workspace's explicit AI choice, independent of subscription diagnostics."""
from datetime import datetime
from uuid import uuid4

from .workspace_settings import settings_table, write_setting

CLAUDE = "claude-code"
CODEX = "codex"
CODEX_REGISTRATION_ONLY = "현재 Codex는 빠른 입력 등록만 지원합니다."
CODEX_WINDOWS_REQUIRED = "Codex 빠른 입력 등록에는 Windows용 공식 CLI가 필요합니다."
_LABELS = {CLAUDE: "Claude Code", CODEX: "Codex"}
NO_SELECTION = "사용할 AI가 선택되지 않았습니다. AI 연결 설정에서 선택하세요."
SELECTION_CHANGED = "사용할 AI 선택이 바뀌었습니다. 다시 요청하세요."
SETTING_KEYS = ("ai_engine", "ai_engine_revision")


def engine_label(engine):
    return _LABELS.get(engine, "선택 안 함")


def _canonical(raw):
    value = raw.lower() if isinstance(raw, str) else None
    return value if value in _LABELS else None


def selection_from_settings(values):
    return _canonical(values.get("ai_engine")), values.get("ai_engine_revision")


def selection_snapshot(store):
    connection = store._connection
    rows = connection.execute(f"SELECT key,value FROM {settings_table(connection)} WHERE key IN (?,?)", SETTING_KEYS)
    return selection_from_settings(dict(rows))


def selected_engine(store):
    return selection_snapshot(store)[0]


def select_engine(store, engine):
    if engine is not None and engine not in _LABELS:
        raise ValueError("사용할 AI를 확인하세요.")
    store.set_setting("ai_engine", engine)


def write_engine_setting(connection, value):
    """Record a fresh revision when the saved choice changes, within one write transaction."""
    old = connection.execute(f"SELECT value FROM {settings_table(connection)} WHERE key='ai_engine'").fetchone()
    if (old[0] if old else None) != value:
        write_setting(connection, "ai_engine", value)
        write_setting(connection, "ai_engine_revision", uuid4().hex)


def engine_problem(engine, *, source_registration=False):
    if engine is None:
        return NO_SELECTION
    if engine == CODEX:
        from .codex import registration_transport_available

        windows_required = None if registration_transport_available() else CODEX_WINDOWS_REQUIRED
        if source_registration:
            return windows_required
        return " ".join(filter(None, (CODEX_REGISTRATION_ONLY, windows_required)))
    return None


def selection_problem(store):
    return engine_problem(selected_engine(store))


def codex_diagnostic_notice(store):
    """Describe the last successful no-data login check without implying current login."""
    verified = store.get_setting("codex_login_verified_utc", "")
    try:
        has_record = datetime.fromisoformat(verified).utcoffset() is not None
    except (TypeError, ValueError, OverflowError):
        has_record = False
    if has_record:
        return "이전 Codex 구독 로그인 확인 기록이 있습니다. 연결 확인은 자료를 보내지 않습니다."
    return "Codex CLI 설치와 ChatGPT 구독 로그인 상태는 Windows에서 자료 없이 확인할 수 있습니다."
