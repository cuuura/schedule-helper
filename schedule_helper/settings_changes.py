"""In-session log of applied settings changes (docs/ux/settings-nav/README.md sections 4 and 9, decision 5).

Every settings control applies when it is committed. The log keeps, per category and item, the last change of this
run so that the footer of a settings page can offer one undo. It is not persisted: a restart clears it.

An entry carries the way to read the item's current value and the way to write a value back through the same
apply path that the control used (database setting, Windows registry, live panel ``configure``). Undo only runs
while the current value is still the value the change recorded; otherwise something else changed the item in the
meantime and nothing is touched.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .korean_text import josa

CHANGED_ELSEWHERE = "그 사이 값이 바뀌어 되돌리지 않았습니다."


@dataclass
class SettingsChange:
    category: str
    key: str
    label: str
    old: Any
    new: Any
    at: datetime
    read: Callable[[], Any] = field(repr=False, compare=False)
    write: Callable[[Any], None] = field(repr=False, compare=False)
    combined: bool = False

    @property
    def clock(self) -> str:
        return f"{self.at:%H:%M}"


@dataclass(frozen=True)
class UndoResult:
    ok: bool
    message: str
    change: SettingsChange | None = None


class SettingsChangeLog:
    def __init__(self, now: Callable[[], datetime] = datetime.now):
        self._now = now
        self._entries: list[SettingsChange] = []
        self._listeners: list[Callable[[], Any]] = []
        self.last_undo: tuple[str, UndoResult] | None = None
        self.info: tuple[str, str] | None = None  # (category, text): a message for the footer that changed nothing (ES-23)

    @property
    def entries(self) -> tuple[SettingsChange, ...]:
        return tuple(self._entries)

    def subscribe(self, listener: Callable[[], Any]) -> None:
        self._listeners.append(listener)

    def _notify(self) -> None:
        for listener in tuple(self._listeners):
            listener()

    def record(self, category: str, key: str, label: str, old: Any, new: Any, *,
               read: Callable[[], Any], write: Callable[[Any], None], combined: bool = False) -> SettingsChange:
        """Log one applied change. Only the last change of an item is kept."""
        change = SettingsChange(category, key, label, old, new, self._now(), read, write, combined)
        self._entries = [entry for entry in self._entries if (entry.category, entry.key) != (category, key)]
        self._entries.append(change)
        self.last_undo = None
        self.info = None
        self._notify()
        return change

    def tell(self, category: str, text: str) -> None:
        """Show ``text`` in the category's footer line (e.g. "이미 기본값입니다") without recording a change."""
        self.info = (category, text)
        self._notify()

    def latest(self, category: str) -> SettingsChange | None:
        for entry in reversed(self._entries):
            if entry.category == category:
                return entry
        return None

    def undo(self, category: str) -> UndoResult:
        """Restore the previous value of the category's most recent change, if nothing else changed it since."""
        change = self.latest(category)
        if change is None:
            return UndoResult(False, "되돌릴 변경이 없습니다.")
        try:
            current = change.read()
        except Exception as error:  # reading failed: do not guess
            return self._finish(category, UndoResult(False, f"되돌리지 못했습니다. {error}", change))
        if current != change.new:
            self._entries.remove(change)
            return self._finish(category, UndoResult(False, CHANGED_ELSEWHERE, change))
        try:
            change.write(change.old)
        except Exception as error:
            return self._finish(category, UndoResult(False, f"되돌리지 못했습니다. {error}", change))
        self._entries.remove(change)
        return self._finish(category, UndoResult(True, f"‘{change.label}’{josa(change.label, '을/를')} 되돌렸습니다.", change))

    def _finish(self, category: str, result: UndoResult) -> UndoResult:
        self.last_undo = (category, result)
        self.info = None
        self._notify()
        return result
