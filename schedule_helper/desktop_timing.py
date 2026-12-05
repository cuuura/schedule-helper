"""Korean workday rules, notification preferences and durable recovery."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from .korean_holidays import KOREAN_HOLIDAYS


UTC = timezone.utc
KST = timezone(timedelta(hours=9), "KST")
MODES = ("quiet", "normal", "aggressive", "persistent")
MODE_LABELS = ("조용하게", "일반적으로", "적극적으로", "확실하게")
_CLOSED = {"완료", "끝남", "취소", "보관"}


def _time(value: str | None) -> time | None:
    if not value:
        return None
    return time.fromisoformat(value)


def _utc(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC) if value else None


def _stamp(moment: datetime) -> str:
    # Match the seven decimal positions used by the installed Windows release.
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f0Z")


class WorkdayCalendar:
    def __init__(self, end: time | None, overrides: Mapping[str, str]):
        self.normal_end = end
        self.overrides = overrides

    def working(self, day: date) -> bool:
        setting = self.overrides.get(day.isoformat())
        if setting == "holiday":
            return False
        if setting == "workday" or (setting and setting.startswith("short:")):
            return True
        return day.weekday() < 5 and day.isoformat() not in KOREAN_HOLIDAYS

    def end_on(self, day: date) -> time | None:
        setting = self.overrides.get(day.isoformat(), "")
        if setting.startswith("short:"):
            return _time(setting[6:])
        return self.normal_end if self.working(day) else None

    def subtract_workdays(self, day: date, count: int) -> date:
        if count < 0:
            raise ValueError("근무일 수는 음수일 수 없습니다.")
        while count:
            day -= timedelta(days=1)
            count -= int(self.working(day))
        return day

    def cutoff(self, day: date, exact: time | None = None) -> datetime | None:
        target = exact or self.end_on(day)
        return datetime.combine(day, target, KST) if target is not None else None


def read_workday_calendar(store: Any) -> WorkdayCalendar:
    rows = store._connection.execute("SELECT key,value FROM sample_settings WHERE key GLOB 'workday_override:*'")
    return WorkdayCalendar(_time(store.get_setting("work_end")), {key.split(":", 1)[1]: value for key, value in rows})


class NotificationPreferences:
    def __init__(self, store: Any):
        rows = store._connection.execute("SELECT key,value FROM sample_settings WHERE key GLOB 'notification_*'")
        self.values = dict(rows)

    def mode(self, task: Mapping[str, Any]) -> str:
        for key in (f"notification_task:{task['id']}", f"notification_category:{task.get('category') or ''}", "notification_mode"):
            value = self.values.get(key)
            if value in {"0", "1", "2", "3"}:
                return MODES[int(value)]
        return "normal"

    def quiet_at(self, moment: datetime) -> bool:
        setting = self.values.get("notification_quiet_hours")
        if not setting:
            return False
        start, end = (_time(part) for part in setting.split("/"))
        local = moment.astimezone(KST).time()
        return (start <= local < end if start < end else (local >= start or local < end)) if start != end else False


@dataclass(frozen=True)
class _Signal:
    task_id: int
    at: datetime
    title: str
    detail: str
    mode: str
    urgent: bool = False


def _signals(task: Mapping[str, Any], mode: str, calendar: WorkdayCalendar) -> Iterable[_Signal]:
    if task.get("status") in _CLOSED or mode == "quiet":
        return

    def signal(at: datetime, detail: str, urgent: bool = False) -> _Signal:
        return _Signal(task["id"], at.astimezone(UTC), task["title"], detail, mode, urgent)

    recheck = task.get("recheck_date")
    if recheck:
        yield signal(datetime.combine(date.fromisoformat(recheck), time.min, KST), "대기 재확인")
    reminder = _utc(task.get("reminder_utc"))
    if reminder:
        yield signal(reminder, "알림 시각 도달")
    if not task.get("due") or (mode == "normal" and reminder):
        return
    day = date.fromisoformat(task["due"])
    exact = _time(task.get("due_time"))
    cutoff = calendar.cutoff(day, exact)
    if cutoff is None:
        return
    if mode == "normal":
        advance = datetime.combine(day, time(17), KST)
        warning = exact is None and advance < cutoff
        yield signal(advance if warning else cutoff, "오늘 마감 · 사전 경고" if warning else "마감 시각 도달", not warning)
    else:
        if mode == "aggressive":
            yield signal(cutoff - timedelta(hours=3), "마감 3시간 전")
            yield signal(cutoff - timedelta(hours=1), "마감 1시간 전")
        yield signal(cutoff - timedelta(minutes=10), "마감 10분 전", True)


def decorate_tasks(tasks: Iterable[Mapping[str, Any]], calendar: WorkdayCalendar, moment: datetime) -> list[dict]:
    """Derive overlay status without mutating the editable workflow status."""
    result = []
    for original in tasks:
        task = dict(original)
        result.append(task)
        if task.get("status") in _CLOSED:
            continue
        status = task.get("status") or ""
        exact = _time(task.get("due_time"))
        day = date.fromisoformat(task["due"]) if task.get("due") else None
        cutoff = calendar.cutoff(day, exact) if day else None
        reminder = _utc(task.get("reminder_utc"))
        label = None
        if cutoff and moment >= cutoff:
            label = "마감 초과"
        elif reminder and moment >= reminder:
            label = "알림 도달"
        elif cutoff and exact is None and datetime.combine(day, time(17), KST) <= moment:
            label = "사전 경고"
        elif cutoff and cutoff - moment <= timedelta(hours=24):
            label = "24시간 이내"
        if label:
            task["status"] = label + (" · 대기" if status == "기다리는 중" else "")
        if day and exact:
            task["due"] = datetime.combine(day, exact).isoformat()
    return result


class ReminderRuntime:
    """Claim each alert durably before asking Qt to display it."""

    def __init__(self, store: Any, overlay: Any, *, clock: Callable[[], datetime] | None = None):
        self.store = store
        self.overlay = overlay
        self._clock = clock or (lambda: datetime.now(UTC))
        self._previous: datetime | None = None
        self._recovering = True
        self._rechecks = 0
        self._occurrences = 0
        self._recovery_epoch = 0
        if hasattr(overlay, "set_resume_callback"):
            overlay.set_resume_callback(self.resume)

    def resume(self) -> None:
        self._recovering = True

    def snooze(self, task_id: int, minutes: int = 10) -> None:
        if minutes <= 0:
            raise ValueError("연기 시간은 양수여야 합니다.")
        due = _stamp(self._clock() + timedelta(minutes=minutes))
        with self.store._write() as db:
            db.execute(
                """INSERT INTO notification_snoozes(task_id,due_utc)
                   SELECT id,? FROM tasks WHERE id=? AND completed_at IS NULL
                   AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=tasks.id)
                   ON CONFLICT(task_id) DO UPDATE SET due_utc=excluded.due_utc""", (due, task_id),
            )

    def refresh(self, tasks: Iterable[Mapping[str, Any]], *, recovering: bool = False, new_occurrences: int = 0) -> list[dict]:
        now = self._clock().astimezone(UTC)
        tasks = list(tasks)
        calendar = read_workday_calendar(self.store)
        options = NotificationPreferences(self.store)
        recovery = recovering or self._recovering or (self._previous is not None and now - self._previous > timedelta(minutes=2))
        deliveries: list[tuple[_Signal, int]] = []
        recovered_rechecks = 0
        with self.store._write() as db:
            checkpoint = db.execute("SELECT through_utc FROM reminder_checkpoint WHERE id=1").fetchone()
            previous = _utc(checkpoint[0]) if checkpoint is not None else None
            if recovery:
                db.execute("UPDATE notification_dispatch SET state='unknown' WHERE state='attempting'")
            snoozes = {task_id: (_utc(value), value) for task_id, value in db.execute("SELECT task_id,due_utc FROM notification_snoozes")}
            if previous is not None and now > previous:
                for task in tasks:
                    if task.get("status") in _CLOSED:
                        continue
                    mode = options.mode(task)
                    recheck = task.get("recheck_date")
                    if recovery and recheck:
                        at = datetime.combine(date.fromisoformat(recheck), time.min, KST)
                        recovered_rechecks += int(previous < at <= now)
                    task_id = task["id"]
                    signals = list(_signals(task, mode, calendar))
                    if task_id in snoozes:
                        snoozed, encoded = snoozes[task_id]
                        if snoozed and snoozed <= now:
                            db.execute("DELETE FROM notification_snoozes WHERE task_id=? AND due_utc=?", (task_id, encoded))
                            signals = [_Signal(task_id, snoozed, task["title"], "다시 확인할 업무", mode)] if mode != "quiet" else []
                        else:
                            signals = []
                    ready = [item for item in signals if previous < item.at <= now and not options.quiet_at(item.at)]
                    if recovery:
                        for item in {event.at: event for event in ready if event.detail != "대기 재확인"}.values():
                            db.execute("INSERT OR IGNORE INTO missed_reminders(task_id,title,reminder_utc) VALUES (?,?,?)",
                                       (task_id, task["title"], _stamp(item.at)))
                    elif ready and not options.quiet_at(now):
                        signal = max(ready, key=lambda item: (item.at, item.urgent))
                        claim = db.execute(
                            """INSERT OR IGNORE INTO notification_dispatch(task_id,intended_utc,state)
                               SELECT id,?,'attempting' FROM tasks WHERE id=? AND completed_at IS NULL
                               AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=tasks.id)""",
                            (_stamp(signal.at), task_id),
                        )
                        if claim.rowcount:
                            deliveries.append((signal, claim.lastrowid))
            if previous is None or now > previous:
                db.execute("INSERT OR REPLACE INTO reminder_checkpoint(id,through_utc) VALUES (1,?)", (_stamp(now),))
        self._previous = max(self._previous or now, now)
        self._recovering = False
        if recovery:
            self._recovery_epoch += 1
            self._rechecks, self._occurrences = recovered_rechecks, new_occurrences
        self._offer_recovery()
        self._display(deliveries)
        return decorate_tasks(tasks, calendar, now)

    def _display(self, deliveries: list[tuple[_Signal, int]]) -> None:
        persistent = [item for item in deliveries if item[0].mode == "persistent"]
        regular = [item for item in deliveries if item[0].mode != "persistent"]
        for batch in (regular, persistent):
            if not batch:
                continue
            batch.sort(key=lambda pair: (not pair[0].urgent, pair[0].at))
            first = batch[0][0]
            ids = [dispatch_id for _, dispatch_id in batch]
            task_ids = [signal.task_id for signal, _ in batch]
            title = first.title if len(batch) == 1 else f"챙길 업무 {len(batch)}건"
            detail = first.detail if len(batch) == 1 else "\n".join(signal.title for signal, _ in batch[:5])

            def finish(ids: list[int] = ids) -> None:
                with self.store._write() as db:
                    db.executemany("UPDATE notification_dispatch SET state='delivered' WHERE id=? AND state='attempting'",
                                   ((identifier,) for identifier in ids))

            def snooze(task_ids: list[int] = task_ids, mode: str = first.mode) -> None:
                for identifier in task_ids:
                    self.snooze(identifier, 60 if mode == "normal" else 10)

            offered = self.overlay.show_reminder(title, detail, mode=first.mode,
                task_id=first.task_id if len(batch) == 1 else None, snooze=snooze, delivered=finish)
            if not offered:
                with self.store._write() as db:
                    db.executemany("UPDATE notification_dispatch SET state='unknown' WHERE id=? AND state='attempting'",
                                   ((identifier,) for identifier in ids))

    def _offer_recovery(self) -> None:
        db = self.store._connection
        missed = tuple(row[0] for row in db.execute("SELECT id FROM missed_reminders WHERE acknowledged=0 ORDER BY id"))
        unknown = tuple(row[0] for row in db.execute("SELECT id FROM notification_dispatch WHERE state='unknown' AND acknowledged=0 ORDER BY id"))
        epoch = self._recovery_epoch

        def acknowledge() -> None:
            with self.store._write() as transaction:
                transaction.executemany("UPDATE missed_reminders SET acknowledged=1 WHERE id=?", ((row,) for row in missed))
                transaction.executemany("UPDATE notification_dispatch SET acknowledged=1 WHERE id=? AND state='unknown'", ((row,) for row in unknown))
            if epoch == self._recovery_epoch:
                self._rechecks = self._occurrences = 0
            self._offer_recovery()

        self.overlay.show_recovery(len(missed), len(unknown), self._rechecks, self._occurrences, acknowledge=acknowledge)
