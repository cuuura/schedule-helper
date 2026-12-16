"""Upcoming-alert list that the PC computes for other devices (sync entity `alert_plan`).

The times come from the scheduler's own rules in `desktop_timing` (`_signals`, quiet hours, snoozes, the work
calendar), fed with the same task rows the app hands to `ReminderRuntime.refresh` (`DesktopStore.tasks()`).
Grouped alerts are listed one by one: the phone shows each of them.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from . import desktop_timing as timing
from .workspace_settings import settings_table

MAX_PER_TASK = 20


class _ConnectionStore:
    """The few `DesktopStore` members that `desktop_timing` and `tasks()` use, backed by a bare connection."""

    def __init__(self, connection: sqlite3.Connection):
        from .desktop_store import DesktopStore  # late: desktop_store imports sync_journal, which imports this module

        self._connection = connection
        self.tasks = lambda: DesktopStore.tasks(self)
        self._with_links = DesktopStore._with_links

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self._connection.execute(
            f"SELECT value FROM {settings_table(self._connection)} WHERE key=?", (key,)).fetchone()
        return row[0] if row is not None else default


def _iso(moment: datetime) -> str:
    return moment.astimezone(timing.UTC).replace(microsecond=0, tzinfo=None).isoformat() + "Z"


def compute_alert_plan(db: sqlite3.Connection, now_utc: datetime, days: int = 14) -> list[dict]:
    """Alerts that the PC would raise in `(now_utc, now_utc + days]`, ordered by time (see module docstring)."""
    now = now_utc.astimezone(timing.UTC)
    end = now + timedelta(days=days)
    saved_factory = db.row_factory
    db.row_factory = sqlite3.Row  # `DesktopStore.tasks()` reads rows by column name
    try:
        store = _ConnectionStore(db)
        tasks = store.tasks()
        calendar = timing.read_workday_calendar(store)
        options = timing.NotificationPreferences(store)
        table = settings_table(db)
        snoozes = {task_id: timing._utc(value) for task_id, value in db.execute(
            "SELECT task_id,due_utc FROM notification_snoozes")}
        seen = {key for (key,) in db.execute(
            f"SELECT key FROM {table} WHERE key GLOB 'notification_date_only_seen:*'")}
    finally:
        db.row_factory = saved_factory

    plan: list[tuple[datetime, dict]] = []
    for task in tasks:
        if task.get("status") in timing._CLOSED:
            continue
        mode = options.mode(task)
        if mode == "quiet":
            continue
        try:
            created = timing._utc(task.get("created_utc"))
            signals = list(timing._signals(task, mode, calendar, options.aggressive_minutes, options.date_only_alert))
            wake = snoozes.get(task["id"])
            if wake is not None:
                # A snooze silences the task until it ends; then one "check again" alert, and later signals run as usual.
                signals = [item for item in signals if item.at > wake]
                if wake > now:
                    signals.append(timing._Signal(task["id"], wake, task["title"], "다시 확인할 업무", mode, snoozed=True,
                                                  completion_check=task.get("completion_check") or "",
                                                  due_label=timing._deadline_label(task, calendar)))
            # Per task the PC keeps one pending alert per release instant (the later signal replaces the earlier one).
            by_release: dict[datetime, timing._Signal] = {}
            for item in sorted(signals, key=lambda s: (s.at, not s.urgent)):
                if created is not None and created > item.at:
                    continue
                if (key := timing.ReminderRuntime._date_only_key(item)) is not None and key in seen:
                    continue
                at = options.quiet_end_after(item.at) if options.quiet_at(item.at) else item.at
                if now < at <= end:
                    by_release[at] = item
            for at, item in sorted(by_release.items())[:MAX_PER_TASK]:
                plan.append((at, {"task_id": task["id"], "at_utc": _iso(at), "kind": timing.ReminderRuntime._kind(item),
                                  "title": item.title, "detail": item.due_label, "urgent": bool(item.urgent)}))
        except (ValueError, OverflowError):
            continue
    plan.sort(key=lambda pair: (pair[0], pair[1]["task_id"]))
    return [entry for _, entry in plan]
