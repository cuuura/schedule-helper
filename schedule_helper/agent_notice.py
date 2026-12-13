"""What an AI app (through the local MCP server) changed, as notices the running app can show once.

The MCP server writes one ``command_batches`` row per tool call (mode auto, targets ``{"_mcp": true}``, summary
"AI 앱: ..."). This module finds the batches the user has not been told about, words them as
"Claude가 2건 등록함", and undoes one specific batch. It has no Qt dependency.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from sqlite3 import DatabaseError

SEEN_KEY = "agent.last_notice_batch"
CLIENT_KEY = "agent.last_client"  # initialize: the AI app loaded the server (it does so for every configured server when it starts)
TOOL_KEY = "agent.last_tool_call"  # a tool call: the AI app really used the server (the only proof of a working connection)
CONNECTED_DAYS = 14
_MAX_TITLES = 3


@dataclass
class AgentBatch:
    id: int
    client: str  # "Claude" | "ChatGPT(Codex)" | "AI 앱"
    verb: str  # created | updated | status | academic_created | academic_updated | academic_deleted | annual_created
    task_ids: list = field(default_factory=list)  # task numbers (academic_*: academic event numbers)
    titles: list = field(default_factory=list)
    summary: str = ""
    days: list = field(default_factory=list)  # academic_*: the first day of each event (what 보기 opens)

    @property
    def academic(self) -> bool:
        return self.verb.startswith("academic_")

    @property
    def annual(self) -> bool:
        return self.verb == "annual_created"

    @property
    def count(self) -> int:
        return len(self.task_ids)

    @property
    def title(self) -> str:
        if self.academic:
            word = {"academic_created": "추가함", "academic_updated": "수정함", "academic_deleted": "삭제함"}[self.verb]
            return f"{self.client}가 학사 일정 {self.count}건을 {word}"
        if self.annual:
            return f"{self.client}가 업무일지 {self.count}건을 연간 업무에 추가함"
        if self.verb == "created":
            return f"{self.client}가 {self.count}건 등록함"
        if self.verb == "status":
            return f"{self.client}가 업무 {self.count}건의 상태를 바꿈"
        return f"{self.client}가 업무 {self.count}건을 수정함"

    @property
    def detail(self) -> str:
        shown = self.titles[:_MAX_TITLES]
        lines = list(shown)
        if len(self.titles) > _MAX_TITLES:
            lines.append(f"외 {len(self.titles) - _MAX_TITLES}건")
        return "\n".join(lines)


def _mcp_tables(db) -> bool:
    names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {"command_batches", "change_transactions", "change_log"} <= names


def _setting_info(store, key: str) -> dict:
    try:
        value = json.loads(store.get_setting(key, "") or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _client_info(store) -> dict:
    return _setting_info(store, CLIENT_KEY)


def client_label(name: str | None) -> str:
    lowered = (name or "").casefold()
    if "claude" in lowered:
        return "Claude"
    if any(word in lowered for word in ("codex", "chatgpt", "openai")):
        return "ChatGPT(Codex)"
    return "AI 앱"


def _recent(info: dict, now: datetime) -> bool:
    """The record's ``at`` is within two weeks (aware UTC datetimes, never strings; a clock far in the future is not trusted)."""
    try:
        at = datetime.fromisoformat(info["at"])
    except (KeyError, TypeError, ValueError):
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return not (now - at > timedelta(days=CONNECTED_DAYS) or at - now > timedelta(days=1))


def connection_state(store, *, now: datetime | None = None) -> tuple[str | None, str]:
    """(label, state) for the title-bar chip.

    ``used``   an AI app called a tool within the last two weeks ("● Claude 연결됨");
    ``loaded`` it only connected (initialize) within two weeks, no tool call yet ("Claude 불러옴", not "connected");
    otherwise (None, "").
    """
    now = now or datetime.now(timezone.utc)
    tool = _setting_info(store, TOOL_KEY)
    if _recent(tool, now):
        return client_label(tool.get("name")), "used"
    info = _client_info(store)
    if _recent(info, now):
        return client_label(info.get("name")), "loaded"
    return None, ""


def connected_client(store, *, now: datetime | None = None) -> str | None:
    """Label of the AI app that used a tool within the last two weeks, else None."""
    label, state = connection_state(store, now=now)
    return label if state == "used" else None


def _agent_batch_ids(db, after: int = 0) -> list[int]:
    return [row[0] for row in db.execute(
        """SELECT b.id FROM command_batches b WHERE b.id>? AND b.state='applied' AND json_extract(b.targets,'$._mcp')=1
        AND EXISTS(SELECT 1 FROM change_transactions t WHERE t.batch_id=b.id AND t.undo_of IS NULL) ORDER BY b.id""", (after,))]


def _seen(store) -> int | None:
    value = store.get_setting(SEEN_KEY, "")
    return int(value) if value and value.isdigit() else None


def mark_seen(store, batch_id: int) -> None:
    store.set_setting(SEEN_KEY, str(batch_id))


def baseline(store) -> None:
    """The first start with this feature: batches that already exist are not announced."""
    if _seen(store) is not None:
        return
    db = store._connection
    ids = _agent_batch_ids(db) if _mcp_tables(db) else []
    latest = db.execute("SELECT COALESCE(MAX(id),0) FROM command_batches").fetchone()[0] if _mcp_tables(db) else 0
    mark_seen(store, max([latest, *ids]))


def _describe(store, batch_id: int, summary: str, client: str) -> AgentBatch | None:
    from .command_store import _title

    rows = store._connection.execute(
        "SELECT DISTINCT l.entity_id,l.before_json,l.after_json FROM change_log l JOIN change_transactions t ON t.id=l.transaction_id "
        "WHERE t.batch_id=? AND t.undo_of IS NULL AND l.entity_kind='task' ORDER BY l.entity_id, l.transaction_id", (batch_id,)).fetchall()
    if not rows:
        return _describe_academic(store, batch_id, summary, client) or _describe_annual(store, batch_id, summary, client)
    created = [r for r in rows if json.loads(r["before_json"]) is None]
    changed = [r for r in rows if json.loads(r["before_json"]) is not None]
    chosen = created or changed
    verb = "created" if created else (
        "status" if any(summary.endswith(word) for word in ("할 일", "하는 중", "기다리는 중", "완료", "끝남")) else "updated")
    ids, titles, seen = [], [], set()
    for row in chosen:
        if row["entity_id"] in seen:
            continue
        seen.add(row["entity_id"])
        ids.append(row["entity_id"])
        after = json.loads(row["after_json"]) or json.loads(row["before_json"])
        titles.append(_title(after))
    return AgentBatch(batch_id, client, verb, ids, titles, summary)


def _describe_academic(store, batch_id: int, summary: str, client: str) -> AgentBatch | None:
    """A batch that only touched academic events (학사 일정): added, edited or deleted."""
    from .academic_events import period_text

    rows = store._connection.execute(
        "SELECT l.entity_id,l.before_json,l.after_json FROM change_log l JOIN change_transactions t ON t.id=l.transaction_id "
        "WHERE t.batch_id=? AND t.undo_of IS NULL AND l.entity_kind='academic_event' ORDER BY l.entity_id, t.id", (batch_id,)).fetchall()
    if not rows:
        return None
    first = {}
    last = {}
    for row in rows:
        first.setdefault(row["entity_id"], json.loads(row["before_json"]))
        last[row["entity_id"]] = json.loads(row["after_json"])
    created = [i for i in first if first[i] is None and last[i] is not None]
    deleted = [i for i in first if last[i] is None and first[i] is not None]
    chosen = created or deleted or list(first)
    verb = "academic_created" if created else "academic_deleted" if deleted and len(deleted) == len(first) else "academic_updated"
    titles, days = [], []
    for ident in chosen:
        state = last[ident] or first[ident]
        titles.append(f"{state['name']} · {period_text(state['day'], state['end_day'])}")
        days.append(state["day"])
    return AgentBatch(batch_id, client, verb, list(chosen), titles, summary, days)


def _describe_annual(store, batch_id: int, summary: str, client: str) -> AgentBatch | None:
    """A batch that only added 업무일지 observations (add_annual_observations)."""
    rows = store._connection.execute(
        "SELECT l.entity_id,l.after_json FROM change_log l JOIN change_transactions t ON t.id=l.transaction_id "
        "WHERE t.batch_id=? AND t.undo_of IS NULL AND l.entity_kind='annual_observation' ORDER BY l.entity_id, t.id", (batch_id,)).fetchall()
    if not rows:
        return None
    last = {row["entity_id"]: json.loads(row["after_json"]) for row in rows}
    titles = [f"{state['title']} · {state['observed']}" for state in last.values() if state]
    return AgentBatch(batch_id, client, "annual_created", list(last), titles, summary)


def new_batches(store, *, advance: bool = True) -> list[AgentBatch]:
    """Agent batches written since the last notice, oldest first; they are remembered as told (``advance``)."""
    db = store._connection
    if store.closed or not _mcp_tables(db):
        return []
    seen = _seen(store)
    if seen is None:
        baseline(store)
        return []
    client = client_label((_setting_info(store, TOOL_KEY).get("name") or _client_info(store).get("name")))
    found = []
    for ident in _agent_batch_ids(db, seen):
        row = db.execute("SELECT summary FROM command_batches WHERE id=?", (ident,)).fetchone()
        batch = _describe(store, ident, row["summary"] or "", client)
        if batch is not None:
            found.append(batch)
    if advance and found:
        mark_seen(store, found[-1].id)
    return found


def undo_batch(store, batch_id: int) -> int:
    """Revert exactly this agent batch (the app-side twin of the MCP ``undo_last``); returns the tasks reverted.

    Raises ValueError with a Korean reason when the tasks were changed again afterwards."""
    from .command_store import CommandService

    db = store._connection
    row = db.execute("SELECT summary,targets,state FROM command_batches WHERE id=? AND json_extract(targets,'$._mcp')=1",
                     (batch_id,)).fetchone()
    if row is None or row["state"] != "applied":
        raise ValueError("이미 되돌렸거나 되돌릴 수 없는 변경입니다.")
    try:
        count = CommandService(store).undo(batch_id)
    except DatabaseError as error:
        raise ValueError(str(error)) from None
    for source_id in json.loads(row["targets"]).get("inbox", ()):  # the original text goes back to the inbox
        with store._write() as write:
            write.execute("UPDATE ai_registration_requests SET state='pending' WHERE id=? AND state='approved' "
                          "AND NOT EXISTS (SELECT 1 FROM ai_task_sources WHERE request_id=?)", (source_id, source_id))
    return count


@dataclass
class ResultNotice:
    """A card on the always-visible panel: a title, detail lines and labelled actions ([보기] [되돌리기])."""
    kind: str
    title: str
    detail: str
    source_id: int | None
    actions: list  # [(label, callable)]
    batch: AgentBatch | None = None

    @property
    def action_labels(self) -> list[str]:
        return [label for label, _ in self.actions]

    def run(self, label: str) -> None:
        for name, action in self.actions:
            if name == label:
                action()
                return
        raise KeyError(label)
