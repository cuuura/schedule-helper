"""Registration analyses that run independently of the Quick Input window (BG-01..BG-07).

The manager owns the worker thread and the single completion handler.  Dialogs only observe it, so closing or
destroying Quick Input never cancels or loses a running analysis.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot


@dataclass
class AnalysisOutcome:
    """What a finished analysis means for the user; built once by the completion handler."""
    attempt: Any
    source_id: int
    kind: str  # registered | review | no_action | failed | cancelled | stale
    message: str = ""
    added: int = 0
    pending: int = 0
    diagnostics: bool = False
    connection: bool = False


class AnalysisManager(QObject):
    completed = Signal(object)
    changed = Signal()
    _done = Signal(object, object, object)

    def __init__(self, store, finish: Callable[..., AnalysisOutcome | None], parent=None):
        super().__init__(parent)
        self.store = store
        self._finish = finish
        self._running: dict[int, Any] = {}
        self._done.connect(self._receive, Qt.ConnectionType.QueuedConnection)

    def running(self) -> list:
        return list(self._running.values())

    def attempt_for(self, source_id):
        return self._running.get(source_id)

    def submit(self, attempt, work: Callable[[], tuple[Any, Any]]) -> bool:
        """Run ``work`` (returns ``(raw, error)``) on a worker thread; False when the source is already being analysed."""
        if attempt.source_id in self._running:
            return False
        self._running[attempt.source_id] = attempt

        def run():
            trace = getattr(attempt, "trace", None)  # the attempt diagnostics (ai_trace) follow the worker thread
            if trace is not None:
                from . import ai_trace
                ai_trace.activate(trace)
            try:
                raw, error = work()
            except Exception:
                raw, error = None, "분석을 완료하지 못했습니다. 원본은 자료함에 보관했습니다."
            if trace is not None:
                trace.mark("received")
            try:
                self._done.emit(attempt, raw, error)
            except RuntimeError:
                pass  # the application is quitting

        threading.Thread(target=run, daemon=True).start()
        self.changed.emit()
        return True

    def cancel(self, source_id) -> None:
        attempt = self._running.get(source_id)
        if attempt is not None:
            attempt.cancel.set()

    @Slot(object, object, object)
    def _receive(self, attempt, raw, error) -> None:
        if self._running.get(attempt.source_id) is attempt:
            del self._running[attempt.source_id]
        outcome = None
        if not self.store.closed:
            outcome = self._finish(self.store, attempt, raw, error)
        if outcome is not None:
            self.completed.emit(outcome)
        self.changed.emit()


@dataclass
class ResultNotice:
    """The card shown when a background analysis ends: a title, a reason or detail and the next steps."""
    kind: str
    title: str
    detail: str
    source_id: int | None
    actions: list  # [(label, callable)]

    @property
    def action_labels(self) -> list[str]:
        return [label for label, _ in self.actions]

    def run(self, label: str) -> None:
        for name, action in self.actions:
            if name == label:
                action()
                return
        raise KeyError(label)


def describe_outcome(outcome: AnalysisOutcome, *, undo, review, retry, lines=(), connect=None, diagnostics=None) -> ResultNotice | None:
    """Turn a finished analysis into the notice the user sees; None when nothing needs to be said."""
    source = outcome.source_id
    if outcome.kind == "registered":
        detail = "\n".join(lines[:3]) + (f"\n외 {len(lines) - 3}건" if len(lines) > 3 else "")
        actions = [("되돌리기", undo)]
        if outcome.pending:
            detail = "\n".join(filter(None, (detail, f"확인 대기 {outcome.pending}건 · 확인함에서 보기")))
            actions.append(("확인함에서 보기", review))
        return ResultNotice("registered", f"자동 등록 {outcome.added}건", detail, source, actions)
    if outcome.kind == "review":
        return ResultNotice("review", f"확인할 제안 {outcome.pending}건", "확인함에서 확인하면 업무로 등록됩니다.", source,
                            [("확인함에서 보기", review)])
    if outcome.kind == "no_action":
        return ResultNotice("no_action", "분석을 마쳤습니다", "등록할 업무가 없습니다. 원본은 자료함에 보관됩니다.", source, [])
    if outcome.kind in ("failed", "error", "stale"):
        return ResultNotice("failed", "분석하지 못했습니다",
                            f"{outcome.message}\n자료는 미처리 자료함에 남아 있습니다.", source,
                            [("미처리 자료함에서 다시 시도", retry),
                             *([("AI 연결 설정 열기", connect)] if outcome.connection and connect else []),
                             *([("진단 정보 복사", diagnostics)] if outcome.diagnostics and diagnostics else [])])
    return None
