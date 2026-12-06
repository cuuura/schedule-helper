"""A workspace's explicit AI choice, independent of subscription diagnostics."""
from uuid import uuid4

from .workspace_settings import settings_table, write_setting

CLAUDE = "claude-code"
CODEX = "codex"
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


def engine_problem(engine):
    if engine is None:
        return NO_SELECTION
    if engine == CODEX:
        from .codex import ISOLATION_MESSAGE

        return f"Codex 선택됨 · {ISOLATION_MESSAGE}"
    return None


def selection_problem(store):
    return engine_problem(selected_engine(store))
