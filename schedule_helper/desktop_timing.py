"""Korean workday rules, notification preferences and durable recovery."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from .workspace_settings import settings_table
from .korean_holidays import KOREAN_HOLIDAYS
from .display_text import current_day, schedule_date, REASON_HOLIDAY, REASON_NO_WORK_END, REASON_WORK_END, overdue_label
from .waiting import recheck_moment


UTC = timezone.utc
KST = timezone(timedelta(hours=9), "KST")
MODES = ("quiet", "normal", "aggressive", "persistent")
MODE_LABELS = ("조용하게", "일반적으로", "적극적으로", "확실하게")
_CLOSED = {"완료", "끝남", "취소", "보관"}
_QUEUE_KEY = "queued_notifications_v1"
_RECOVERY_KEY = "reminder_recovery_counts_v1"
_OVERDUE_KEY = "reminder_recovery_overdue_v1"
_INACTIVE_KEY = "reminder_inactive_interval_v1"
_INACTIVE_GAP = timedelta(minutes=2)
_PREPARATION_NOTICE_TIME = time(9)
DEFAULT_DATE_ONLY_ALERT_TIME = time(17)
ANNUAL_SNOOZE_PREFIX = "annual_preparation_snooze:"


def _time(value: str | None) -> time | None:
    if not value:
        return None
    return time.fromisoformat(value)


def _utc(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC) if value else None


def _stamp(moment: datetime) -> str:
    # Match the seven decimal positions used by the installed Windows release.
    return moment.astimezone(UTC).isoformat(timespec="microseconds")[:-6] + "0Z"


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

    def preparation_day(self, nominal: date) -> date | None:
        day = nominal
        while not self.working(day):
            if day == date.min:
                return None
            day -= timedelta(days=1)
        return day

    def cutoff(self, day: date, exact: time | None = None) -> datetime | None:
        target = exact or self.end_on(day)
        return datetime.combine(day, target, KST) if target is not None else None


def read_workday_calendar(store: Any) -> WorkdayCalendar:
    rows = store._connection.execute(f"SELECT key,value FROM {settings_table(store._connection)} WHERE key GLOB 'workday_override:*'")
    return WorkdayCalendar(_time(store.get_setting("work_end")), {key.split(":", 1)[1]: value for key, value in rows})


def holiday_labels(calendar: WorkdayCalendar, start: date, end: date) -> dict[str, str]:
    """`{ISO day: name}` of public holidays and the user's own days off between `start` and `end`."""
    labels = {}
    day = start
    while day <= end:
        key = day.isoformat()
        setting = calendar.overrides.get(key, "")
        if setting == "holiday":
            labels[key] = KOREAN_HOLIDAYS.get(key, "휴무일")
        elif not setting and key in KOREAN_HOLIDAYS:
            labels[key] = KOREAN_HOLIDAYS[key]
        day += timedelta(days=1)
    return labels


DEFAULT_AGGRESSIVE_MINUTES = (180, 60, 10)


def reminder_stages(value: str) -> tuple[int, ...]:
    """Parse distinct lead times, ordered from earliest to latest notification."""
    parts = [part.strip() for part in value.split(",")]
    if not all(part.isascii() and part.isdecimal() and len(part) <= 5 for part in parts):
        raise ValueError("마감 몇 분 전에 알릴지 쉼표로 구분해 입력하세요.")
    minutes = {int(part) for part in parts}
    if len(minutes) != len(parts) or min(minutes) < 1 or max(minutes) > 10080:
        raise ValueError("1~10080분 사이의 서로 다른 값을 입력하세요.")
    return tuple(sorted(minutes, reverse=True))


class NotificationPreferences:
    def __init__(self, store: Any):
        rows = store._connection.execute(
            f"SELECT key,value FROM {settings_table(store._connection)} WHERE key GLOB 'notification_*' "
            "AND key NOT GLOB 'notification_date_only_seen:*'"
        )
        self.values = dict(rows)
        try:
            self.aggressive_minutes = reminder_stages(self.values["notification_aggressive_minutes"])
        except (KeyError, ValueError):
            self.aggressive_minutes = DEFAULT_AGGRESSIVE_MINUTES
        try:
            self.date_only_alert = _time(self.values.get("notification_date_only_time"))
        except ValueError:
            self.date_only_alert = None
        if self.date_only_alert is None or self.date_only_alert.tzinfo is not None:
            self.date_only_alert = DEFAULT_DATE_ONLY_ALERT_TIME

    def batchable(self, signal):
        grouping = self.values.get("notification_grouping", "mixed")
        if signal.snoozed or grouping == "individual":
            return False
        return grouping == "combined" or signal.batchable

    @property
    def group_minutes(self):
        value = self.values.get("notification_group_minutes", "5")
        return int(value) if value.isascii() and value.isdecimal() and 0 < len(value) <= 2 and int(value) > 0 else 5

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
    snoozed: bool = False
    completion_check: str = ""
    due_label: str = ""
    date_only: date | None = None

    @property
    def batchable(self) -> bool:
        return self.mode == "normal" and not self.urgent and not self.snoozed


def _deadline_label(task: Mapping[str, Any], calendar: WorkdayCalendar) -> str:
    if not task.get("due"):
        return ""
    day = date.fromisoformat(task["due"])
    if exact := _time(task.get("due_time")):
        return f"기한 {schedule_date(day, current_day(), exact)}"
    if end := calendar.end_on(day):
        return f"기한 {schedule_date(day, current_day())} · 시각 미명시 · 근무 종료 {end:%H:%M}"
    return f"기한 {schedule_date(day, current_day())} · 시각 미명시"


def habit_preparation_day(task: Mapping[str, Any], calendar: WorkdayCalendar) -> date | None:
    lead = task.get("habit_start_days")
    if lead is None or not task.get("due"):
        return None
    try:
        return calendar.preparation_day(date.fromisoformat(task["due"]) - timedelta(days=lead))
    except OverflowError:
        return None


def _signals(task: Mapping[str, Any], mode: str, calendar: WorkdayCalendar,
             aggressive_minutes=DEFAULT_AGGRESSIVE_MINUTES,
             date_only_alert=DEFAULT_DATE_ONLY_ALERT_TIME) -> Iterable[_Signal]:
    from .task_recommendations import finish_day, preparation_day

    if task.get("status") in _CLOSED or mode == "quiet":
        return

    due_label = _deadline_label(task, calendar)

    def signal(at: datetime, detail: str, urgent: bool = False, *, date_only=None) -> Iterable[_Signal]:
        try:
            utc_at = at.astimezone(UTC)
        except OverflowError:
            # The local date can be valid even if its instant is before UTC year 1.
            return
        yield _Signal(task["id"], utc_at, task["title"], detail, mode, urgent,
                      completion_check=task.get("completion_check") or "", due_label=due_label,
                      date_only=date_only)

    created = _utc(task.get("created_utc"))
    if nominal := task.get("annual_preparation"):
        annual_day = calendar.preparation_day(date.fromisoformat(nominal))
        if annual_day is not None:
            at = datetime.combine(annual_day, _PREPARATION_NOTICE_TIME, KST)
            # A task converted during its own preparation day may still receive the cue.
            if created is not None and created.astimezone(KST).date() == annual_day:
                at = max(at, created)
            yield from signal(at, "권장 착수일 도래")

    recheck = task.get("recheck_date")
    if recheck:
        yield from signal(recheck_moment(recheck, task.get("recheck_time"), KST), "대기 재확인")
    reminder = _utc(task.get("reminder_utc"))
    if reminder:
        yield from signal(reminder, "알림 시각 도달")
    elif preparation_day(task, calendar) is None and (preparation := habit_preparation_day(task, calendar)) is not None:
        clock = _time(task.get("habit_clock")) or calendar.end_on(preparation)
        if clock is not None:
            yield from signal(datetime.combine(preparation, clock, KST), "업무 습관 · 권장 착수")
    if not task.get("due") and not reminder and not recheck and task.get("estimate_status") == "inferred":
        if estimate := task.get("estimated_due"):
            check_at = datetime.combine(date.fromisoformat(estimate), date_only_alert, KST)
            yield from signal(check_at, "추정 기한 확인")
    if (start := preparation_day(task, calendar)) is not None:
        at = datetime.combine(start, _PREPARATION_NOTICE_TIME, KST)
        if created and created.astimezone(KST).date() == start:
            at = max(at, created)
        yield from signal(at, "권장 착수일 도래")
    if finish := finish_day(task):
        yield from signal(datetime.combine(finish, date_only_alert, KST), "권장 완료일 도래")
    if not task.get("due") or (mode == "normal" and reminder):
        return
    day = date.fromisoformat(task["due"])
    exact = _time(task.get("due_time"))
    cutoff = calendar.cutoff(day, exact)
    advance = datetime.combine(day, date_only_alert, KST)
    date_only = exact is None and reminder is None
    if date_only and day > date.min:
        previous_day = datetime.combine(day - timedelta(days=1), date_only_alert, KST)
        yield from signal(previous_day, "내일 마감 · 내부 알림 기준", task.get("priority") == 2, date_only=day)
    if cutoff is None:
        if date_only:
            yield from signal(advance, "오늘 마감 · 내부 알림 기준", task.get("priority") == 2, date_only=day)
        return
    primary = None
    if date_only or mode == "normal":
        warning = date_only and advance < cutoff and (created is None or created <= advance)
        primary = advance if warning else cutoff
        yield from signal(primary, "오늘 마감 · 사전 경고" if warning else "마감 시각 도달",
                          not warning or task.get("priority") == 2, date_only=day if date_only else None)
    if mode == "normal":
        return
    stages = aggressive_minutes if mode == "aggressive" else (10,)
    for minutes in stages:
        lead = f"{minutes // 60}시간" if minutes % 60 == 0 else f"{minutes}분"
        try:
            at = cutoff - timedelta(minutes=minutes)
        except OverflowError:
            continue
        if at != primary:
            yield from signal(at, f"마감 {lead} 전", minutes == stages[-1])


def _deadline_parts(task: Mapping[str, Any], calendar: WorkdayCalendar) -> tuple[date | None, time | None, datetime | None]:
    day = date.fromisoformat(task["due"]) if task.get("due") else None
    exact = _time(task.get("due_time"))
    return day, exact, calendar.cutoff(day, exact) if day else None


def _overdue(day: date | None, cutoff: datetime | None, moment: datetime) -> bool:
    if cutoff is not None:
        return moment >= cutoff
    # A date without a known end becomes late only after its calendar day.
    return day is not None and day < moment.astimezone(KST).date()


def decorate_tasks(tasks: Iterable[Mapping[str, Any]], calendar: WorkdayCalendar, moment: datetime,
                   options: NotificationPreferences | None = None) -> list[dict]:
    """Derive the shared deadline marker and the panel's display status."""
    from .task_recommendations import finish_day, preparation_day

    result = []
    for original in tasks:
        task = dict(original)
        result.append(task)
        task["deadline_overdue"] = False
        task["deadline_status"] = ""
        if start := preparation_day(task, calendar):
            task["recommended_start"] = start.isoformat()
        elif task.get("recommended_start"):
            task["recommended_start"] = None
        if task.get("status") in _CLOSED:
            continue
        status = task.get("status") or ""
        day, exact, cutoff = _deadline_parts(task, calendar)
        overdue = _overdue(day, cutoff, moment)
        task["deadline_overdue"] = overdue
        if overdue:
            # One name everywhere (P10); the reason says why the date counts as past.
            if exact is not None:
                reason = ""
            elif cutoff:
                reason = REASON_WORK_END
            elif calendar.working(day):
                reason = REASON_NO_WORK_END
            else:
                reason = REASON_HOLIDAY
            task["deadline_status"] = overdue_label(reason)
        reminder = _utc(task.get("reminder_utc"))
        highlight = bool(cutoff and timedelta(0) < cutoff - moment <= timedelta(hours=1) and options
                         and options.mode(task) == "aggressive" and not options.quiet_at(moment))
        task["urgent_alert"] = highlight
        label = None
        if overdue:
            label = task["deadline_status"]
        elif reminder and moment >= reminder:
            label = "알림 도달"
        elif day and exact is None and datetime.combine(
            day, options.date_only_alert if options else DEFAULT_DATE_ONLY_ALERT_TIME, KST
        ) <= moment:
            label = "사전 경고" if cutoff else "알림 기준 경과"
        elif not day and task.get("estimate_status") == "inferred" and task.get("estimated_due"):
            delta = (date.fromisoformat(task["estimated_due"]) - moment.astimezone(KST).date()).days
            if delta <= 0:
                label = "추정 기한 경과" if delta < 0 else "추정 기한 확인"
        elif highlight:
            label = "1시간 이내"
        elif day and exact is None and not cutoff and day == moment.astimezone(KST).date():
            label = "오늘 마감 · 시각 미명시"
        elif day and exact is None and (day - moment.astimezone(KST).date()).days == 1:
            label = "내일 마감"
        elif cutoff and cutoff - moment <= timedelta(hours=24):
            label = "24시간 이내"
        if label is None and (finish := finish_day(task)):
            day_delta = (finish - moment.astimezone(KST).date()).days
            if day_delta <= 0:
                label = "처리 지연" if day_delta < 0 else "오늘 권장 완료"
        if label:
            task["status"] = label + (" · 기다리는 중" if status == "기다리는 중" else "")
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
        if hasattr(overlay, "set_resume_callback"):
            overlay.set_resume_callback(self.resume)

    def resume(self) -> None:
        self._recovering = True

    def snooze(self, task_id: int, minutes: int = 10, *, annual_preparation: bool = False) -> None:
        if minutes <= 0:
            raise ValueError("연기 시간은 양수여야 합니다.")
        due = _stamp(self._clock() + timedelta(minutes=minutes))
        with self.store._write() as db:
            changed = db.execute(
                """INSERT INTO notification_snoozes(task_id,due_utc)
                   SELECT id,? FROM tasks WHERE id=? AND completed_at IS NULL
                   AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=tasks.id)
                   ON CONFLICT(task_id) DO UPDATE SET due_utc=excluded.due_utc""", (due, task_id),
            ).rowcount
            key = ANNUAL_SNOOZE_PREFIX + str(task_id)
            if changed and annual_preparation:
                db.execute(f"INSERT OR REPLACE INTO {settings_table(db)}(key,value) VALUES (?,?)", (key, due))
            else:
                db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", (key,))

    @staticmethod
    def _load_queue(db, tasks, options, calendar) -> dict[int, tuple[_Signal, datetime]]:
        saved = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?", (_QUEUE_KEY,)).fetchone()
        queued = {}
        if saved is not None:
            for task_id, at, release, detail, urgent, snoozed in json.loads(saved[0]):
                task = tasks.get(task_id)
                if task is None or options.mode(task) == "quiet":
                    continue
                moment, mode = _utc(at), options.mode(task)
                matching = next((item for item in _signals(task, mode, calendar, options.aggressive_minutes,
                                                         options.date_only_alert)
                                 if item.at == moment and item.detail == detail), None) if not snoozed else None
                if not snoozed and matching is None:
                    continue
                signal = matching or _Signal(task_id, moment, task["title"], detail, mode, urgent, snoozed,
                                             task.get("completion_check") or "", _deadline_label(task, calendar))
                queued[task_id] = signal, _utc(release) if options.batchable(signal) else moment
        return queued

    @staticmethod
    def _save_queue(db, queued) -> None:
        if queued:
            packed = json.dumps([(key, _stamp(signal.at), _stamp(release), signal.detail, signal.urgent, signal.snoozed)
                                 for key, (signal, release) in queued.items()], ensure_ascii=False)
            db.execute(f"INSERT INTO {settings_table(db)}(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE "
                       "SET value=excluded.value WHERE value<>excluded.value", (_QUEUE_KEY, packed))
        else:
            db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", (_QUEUE_KEY,))

    @staticmethod
    def _recovery_counts(db) -> tuple[int, int, int, int]:
        saved = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?", (_RECOVERY_KEY,)).fetchone()
        return tuple(json.loads(saved[0])) if saved is not None else (0, 0, 0, 0)

    @staticmethod
    def _save_recovery_counts(db, rechecks: int, occurrences: int, seen_rechecks: int, seen_occurrences: int) -> None:
        value = json.dumps((rechecks, occurrences, seen_rechecks, seen_occurrences))
        db.execute(f"INSERT INTO {settings_table(db)}(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (_RECOVERY_KEY, value))

    @staticmethod
    def _overdue_counts(db) -> tuple[int, int]:
        saved = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?", (_OVERDUE_KEY,)).fetchone()
        return tuple(json.loads(saved[0])) if saved is not None else (0, 0)

    @staticmethod
    def _save_overdue_counts(db, total: int, seen: int) -> None:
        db.execute(f"INSERT OR REPLACE INTO {settings_table(db)}(key,value) VALUES (?,?)", (_OVERDUE_KEY, json.dumps((total, seen))))

    @staticmethod
    def _date_only_key(signal: _Signal) -> str | None:
        if signal.date_only is None:
            return None
        stage = "before" if signal.at.astimezone(KST).date() < signal.date_only else "same"
        return f"notification_date_only_seen:{signal.task_id}:{signal.date_only}:{stage}"

    @classmethod
    def _seen_date_only(cls, db, signal: _Signal) -> bool:
        key = cls._date_only_key(signal)
        return key is not None and db.execute(f"SELECT 1 FROM {settings_table(db)} WHERE key=?", (key,)).fetchone() is not None

    @classmethod
    def _mark_date_only(cls, db, signal: _Signal) -> None:
        key = cls._date_only_key(signal)
        if key is not None:
            db.execute(f"INSERT OR IGNORE INTO {settings_table(db)}(key,value) VALUES (?,?)", (key, _stamp(signal.at)))

    @classmethod
    def _missed(cls, db, signal: _Signal) -> int:
        if signal.detail == "대기 재확인":
            return 1
        db.execute("INSERT OR IGNORE INTO missed_reminders(task_id,title,reminder_utc) VALUES (?,?,?)",
                   (signal.task_id, signal.title, _stamp(signal.at)))
        cls._mark_date_only(db, signal)
        return 0

    def refresh(self, tasks: Iterable[Mapping[str, Any]], *, recovering: bool = False, new_occurrences: int = 0) -> list[dict]:
        now = self._clock().astimezone(UTC)
        tasks = list(tasks)
        calendar = read_workday_calendar(self.store)
        options = NotificationPreferences(self.store)
        recovery = recovering or self._recovering or (self._previous is not None and now - self._previous > _INACTIVE_GAP)
        deliveries: list[tuple[_Signal, int]] = []
        recovered_rechecks = 0
        recovered_overdue = 0
        recovered_alerts = False
        open_tasks = {task["id"]: task for task in tasks if task.get("status") not in _CLOSED}
        active_modes = {task_id: options.mode(task) for task_id, task in open_tasks.items()}
        if hasattr(self.overlay, "sync_reminder_card"):
            self.overlay.sync_reminder_card(active_modes)
        if hasattr(self.overlay, "sync_annual_preparation"):
            self.overlay.sync_annual_preparation({task_id for task_id, task in open_tasks.items()
                                                   if task.get("annual_preparation")})
        quiet_now = options.quiet_at(now)
        if hasattr(self.overlay, "set_quiet_reminders"):
            self.overlay.set_quiet_reminders(quiet_now)
        with self.store._write() as db:
            checkpoint = db.execute("SELECT through_utc FROM reminder_checkpoint WHERE id=1").fetchone()
            previous = _utc(checkpoint[0]) if checkpoint is not None else None
            queued = self._load_queue(db, open_tasks, options, calendar)
            batch_ends = {release for signal, release in queued.values() if options.batchable(signal)}
            if recovery:
                newly_unknown = db.execute("UPDATE notification_dispatch SET state='unknown' WHERE state='attempting'").rowcount
                recovered_alerts = bool(newly_unknown or queued)
                for signal, _ in queued.values():
                    recovered_rechecks += self._missed(db, signal)
                queued.clear()
            snoozes = {task_id: (_utc(value), value) for task_id, value in db.execute("SELECT task_id,due_utc FROM notification_snoozes")}
            if previous is not None and now > previous:
                for task_id, task in open_tasks.items():
                    mode = active_modes[task_id]
                    created = _utc(task.get("created_utc"))
                    if recovery and task.get("due") and (created is None or created <= previous):
                        day, _, cutoff = _deadline_parts(task, calendar)
                        recovered_overdue += int(_overdue(day, cutoff, now) and not _overdue(day, cutoff, previous))
                    recheck = task.get("recheck_date")
                    if recovery and recheck:
                        at = recheck_moment(recheck, task.get("recheck_time"), KST)
                        recovered_rechecks += int(previous < at <= now and (created is None or created <= at))
                    signals = list(_signals(task, mode, calendar, options.aggressive_minutes, options.date_only_alert))
                    if task_id in snoozes:
                        snoozed, encoded = snoozes[task_id]
                        if snoozed and snoozed <= now:
                            db.execute("DELETE FROM notification_snoozes WHERE task_id=? AND due_utc=?", (task_id, encoded))
                            db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", (ANNUAL_SNOOZE_PREFIX + str(task_id),))
                            signals = [_Signal(task_id, snoozed, task["title"], "다시 확인할 업무", mode,
                                               snoozed=True, completion_check=task.get("completion_check") or "",
                                               due_label=_deadline_label(task, calendar))] if mode != "quiet" else []
                        else:
                            signals = []
                    ready = [item for item in signals if previous < item.at <= now and (created is None or created <= item.at)
                             and not options.quiet_at(item.at) and not self._seen_date_only(db, item)]
                    if recovery:
                        for item in {event.at: event for event in ready if event.detail != "대기 재확인"}.values():
                            self._missed(db, item)
                            recovered_alerts = True
                    elif ready and not quiet_now:
                        signal = max(ready, key=lambda item: (item.at, item.urgent))
                        release = signal.at
                        if options.batchable(signal):
                            release = min((end for end in batch_ends if signal.at <= end),
                                          default=signal.at + timedelta(minutes=options.group_minutes))
                            batch_ends.add(release)
                        queued[task_id] = signal, release
            if quiet_now:
                queued.clear()
            else:
                self._claim_released(db, queued, deliveries, now, options)
            self._save_queue(db, queued)
            if recovery and (recovered_rechecks or new_occurrences):
                rechecks, occurrences, seen_rechecks, seen_occurrences = self._recovery_counts(db)
                self._save_recovery_counts(db, rechecks + recovered_rechecks, occurrences + new_occurrences,
                                           seen_rechecks, seen_occurrences)
            if recovered_overdue:
                overdue, seen_overdue = self._overdue_counts(db)
                self._save_overdue_counts(db, overdue + recovered_overdue, seen_overdue)
            if recovery and previous is not None and now > previous and (
                now - previous > _INACTIVE_GAP or recovered_alerts or recovered_rechecks or new_occurrences or recovered_overdue
            ):
                interval = json.dumps((_stamp(previous), _stamp(now)))
                db.execute(f"INSERT OR REPLACE INTO {settings_table(db)}(key,value) VALUES (?,?)", (_INACTIVE_KEY, interval))
            if previous is None or now > previous:
                db.execute("INSERT OR REPLACE INTO reminder_checkpoint(id,through_utc) VALUES (1,?)", (_stamp(now),))
        self._previous = max(self._previous or now, now)
        self._recovering = False
        self._offer_recovery()
        self._display(deliveries)
        return decorate_tasks(tasks, calendar, now, options)

    def _claim_released(self, db, queued, deliveries, now, options):
        available = getattr(self.overlay, "can_show_reminder", lambda _: True)
        channel = getattr(self.overlay, "reminder_channel", lambda mode: "card" if mode == "persistent" else "tray")
        claimed_channels = {}
        ordered = sorted(queued.values(), key=lambda entry: (not entry[0].urgent, options.batchable(entry[0]), entry[1], entry[0].at))
        for signal, release in ordered:
            surface = channel(signal.mode)
            if release > now or not available(signal.mode):
                continue
            batch_key = release if options.batchable(signal) else None
            if surface in claimed_channels and (batch_key is None or claimed_channels[surface] != batch_key):
                continue
            claim = db.execute(
                """INSERT OR IGNORE INTO notification_dispatch(task_id,intended_utc,state)
                   SELECT id,?,'attempting' FROM tasks WHERE id=? AND completed_at IS NULL
                   AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=tasks.id)""",
                (_stamp(signal.at), signal.task_id),
            )
            del queued[signal.task_id]
            if claim.rowcount:
                self._mark_date_only(db, signal)
                claimed_channels[surface] = batch_key
                deliveries.append((signal, claim.lastrowid))

    def _display(self, deliveries: list[tuple[_Signal, int]]) -> None:
        persistent = [item for item in deliveries if item[0].mode == "persistent"]
        regular = [item for item in deliveries if item[0].mode != "persistent"]
        batches = [batch for batch in (regular, persistent) if batch]
        for batch in sorted(batches, key=lambda items: not any(signal.urgent for signal, _ in items)):
            batch.sort(key=lambda pair: (not pair[0].urgent, pair[0].at))
            first = batch[0][0]
            ids = [dispatch_id for _, dispatch_id in batch]
            postponements = [(signal.task_id, 60 if signal.mode == "normal" else 10,
                              signal.detail == "권장 착수일 도래") for signal, _ in batch]
            title = first.title if len(batch) == 1 else f"챙길 업무 {len(batch)}건"
            if len(batch) == 1:
                detail = "\n".join(filter(None, (first.detail, first.due_label, first.completion_check)))
            else:
                detail = "\n".join(" · ".join(filter(None, (signal.title, signal.completion_check)))
                                   for signal, _ in batch[:5])

            def finish(ids: list[int] = ids) -> None:
                with self.store._write() as db:
                    db.executemany("UPDATE notification_dispatch SET state='delivered' WHERE id=? AND state='attempting'",
                                   ((identifier,) for identifier in ids))

            def snooze(postponements: list[tuple[int, int, bool]] = postponements) -> None:
                for identifier, minutes, annual_preparation in postponements:
                    self.snooze(identifier, minutes, annual_preparation=annual_preparation)

            def undelivered(ids: list[int] = ids) -> None:
                with self.store._write() as db:
                    db.executemany("UPDATE notification_dispatch SET state='unknown' WHERE id=? AND state='attempting'",
                                   ((identifier,) for identifier in ids))
                self._offer_recovery()

            offered = self.overlay.show_reminder(title, detail, mode=first.mode,
                task_id=first.task_id if len(batch) == 1 else None, snooze=snooze, delivered=finish, undelivered=undelivered,
                related=tuple((signal.task_id, signal.title) for signal, _ in batch) if len(batch) > 1 else ())
            if not offered:
                undelivered()

    def _offer_recovery(self) -> None:
        db = self.store._connection
        missed = tuple(row[0] for row in db.execute("SELECT id FROM missed_reminders WHERE acknowledged=0 ORDER BY id"))
        unknown = tuple(row[0] for row in db.execute("SELECT id FROM notification_dispatch WHERE state='unknown' AND acknowledged=0 ORDER BY id"))
        rechecks, occurrences, seen_rechecks, seen_occurrences = self._recovery_counts(db)
        overdue, seen_overdue = self._overdue_counts(db)
        stored_interval = self.store.get_setting(_INACTIVE_KEY)
        interval = tuple(_utc(bound) for bound in json.loads(stored_interval)) if stored_interval else None

        def acknowledge() -> None:
            with self.store._write() as transaction:
                transaction.executemany("UPDATE missed_reminders SET acknowledged=1 WHERE id=?", ((row,) for row in missed))
                transaction.executemany("UPDATE notification_dispatch SET acknowledged=1 WHERE id=? AND state='unknown'", ((row,) for row in unknown))
                total_rechecks, total_occurrences, previous_rechecks, previous_occurrences = self._recovery_counts(transaction)
                if rechecks > previous_rechecks or occurrences > previous_occurrences:
                    self._save_recovery_counts(transaction, total_rechecks, total_occurrences,
                                               max(previous_rechecks, rechecks), max(previous_occurrences, occurrences))
                total_overdue, previous_overdue = self._overdue_counts(transaction)
                if overdue > previous_overdue:
                    self._save_overdue_counts(transaction, total_overdue, overdue)
                if stored_interval is not None:
                    transaction.execute(f"DELETE FROM {settings_table(transaction)} WHERE key=? AND value=?", (_INACTIVE_KEY, stored_interval))
            self._offer_recovery()

        self.overlay.show_recovery(len(missed), len(unknown), rechecks - seen_rechecks, occurrences - seen_occurrences,
                                   acknowledge=acknowledge, inactive_interval=interval, newly_overdue=overdue - seen_overdue)
