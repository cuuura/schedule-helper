"""Korean workday rules, notification preferences and durable recovery."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from . import alert_inbox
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
QUIET_BATCH_TITLE = "조용한 시간 동안 챙길 업무"
MISSED_OFF = "앱이 꺼져 있는 동안 놓침"
MISSED_QUIET = "조용한 시간에 가려짐"
DEFAULT_DATE_ONLY_ALERT_TIME = time(17)
ANNUAL_SNOOZE_PREFIX = "annual_preparation_snooze:"


def _time(value: str | None) -> time | None:
    if not value:
        return None
    return time.fromisoformat(value)


def _safe_time(value: str | None) -> time | None:
    """`_time` for stored settings: a value that is not a clock time means "not set" instead of an exception."""
    try:
        parsed = _time(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed is None or parsed.tzinfo is None else None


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
            return _safe_time(setting[6:])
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


def _override_ok(value: str) -> bool:
    return value in ("holiday", "workday") or (value.startswith("short:") and _safe_time(value[6:]) is not None)


def read_workday_calendar(store: Any) -> WorkdayCalendar:
    """The work calendar; a stored value that cannot be read is ignored (see `stored_setting_problems`)."""
    rows = store._connection.execute(f"SELECT key,value FROM {settings_table(store._connection)} WHERE key GLOB 'workday_override:*'")
    overrides = {key.split(":", 1)[1]: value for key, value in rows if _override_ok(value)}
    return WorkdayCalendar(_safe_time(store.get_setting("work_end")), overrides)


def _quiet_window(setting: str | None) -> tuple[time, time] | None:
    parts = (setting or "").split("/")
    if len(parts) != 2:
        return None
    start, end = _safe_time(parts[0]), _safe_time(parts[1])
    return (start, end) if start is not None and end is not None and start != end else None


def stored_setting_problems(store: Any) -> dict[str, str]:
    """`{setting key: what is wrong and what is used instead}` for stored values the timing code cannot read."""
    problems = {}
    quiet = store.get_setting("notification_quiet_hours")
    if quiet and _quiet_window(quiet) is None:
        problems["notification_quiet_hours"] = f"조용한 시간 ‘{quiet}’을 읽을 수 없어 조용한 시간 없이 동작합니다(기본값). 다시 지정하세요."
    end = store.get_setting("work_end")
    if end and _safe_time(end) is None:
        problems["work_end"] = f"근무 종료 시각 ‘{end}’을 읽을 수 없어 설정 안 함(기본값)으로 동작합니다. 다시 입력하세요."
    rows = store._connection.execute(f"SELECT key,value FROM {settings_table(store._connection)} WHERE key GLOB 'workday_override:*'")
    for key, value in rows:
        if not _override_ok(value):
            problems[key] = f"{key.split(':', 1)[1]}의 근무 예외 ‘{value}’을 읽을 수 없어 기본 달력(기본값)을 씁니다. 다시 지정하세요."
    return problems


def quiet_overlap_hint(store: Any) -> str:
    """Why the date-only alert time is held back, when it lies inside the quiet hours; empty otherwise."""
    options = NotificationPreferences(store)
    probe = datetime.combine(date(2026, 1, 5), options.date_only_alert, KST)
    if not options.quiet_at(probe):
        return ""
    return (f"‘시각 미명시 마감 알림’ {options.date_only_alert:%H:%M}은 조용한 시간 안입니다. "
            "이 알림은 조용한 시간이 끝난 뒤 한꺼번에 알립니다.")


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
        self.date_only_alert = _safe_time(self.values.get("notification_date_only_time")) or DEFAULT_DATE_ONLY_ALERT_TIME
        self.quiet = _quiet_window(self.values.get("notification_quiet_hours"))

    def batchable(self, signal):
        grouping = self.values.get("notification_grouping", "mixed")
        if signal.snoozed or grouping == "individual":
            return False
        if grouping == "combined":  # an exact deadline is never held back for a group
            return not (signal.detail == "마감 시각 도달" and signal.date_only is None)
        return signal.batchable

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
        if self.quiet is None:
            return False
        start, end = self.quiet
        local = moment.astimezone(KST).time()
        return start <= local < end if start < end else (local >= start or local < end)

    def quiet_end_after(self, moment: datetime) -> datetime:
        """The instant the quiet hours that contain `moment` end."""
        end = self.quiet[1]
        local = moment.astimezone(KST)
        candidate = datetime.combine(local.date(), end, KST)
        return candidate if candidate > local else candidate + timedelta(days=1)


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
        # A task converted after its preparation day gets no start cue (it would be in the past); the calendar still shows the day.
        if annual_day is not None and not (created is not None and created.astimezone(KST).date() > annual_day):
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
    notice_urgent = task.get("priority") == 2
    if date_only and day > date.min:
        # The day before is announced on that day; when it is a rest day, on the last workday before it (the text
        # then names the real deadline day).
        eve = day - timedelta(days=1)
        if calendar.working(eve):
            yield from signal(datetime.combine(eve, date_only_alert, KST), "내일 마감 · 시각 미명시", notice_urgent, date_only=day)
        elif (before := calendar.preparation_day(eve)) is not None:
            at = datetime.combine(before, date_only_alert, KST)
            if created is not None and created > at and created.astimezone(KST).date() <= eve:
                at = created  # registered after that workday's alert time (e.g. at the weekend): announced on registering
            yield from signal(at, f"{schedule_date(day, current_day())} 마감 · 시각 미명시", notice_urgent, date_only=day)
    primary = None
    if cutoff is None:
        # Without a work end the date-only alert time stands in for it, so that the staged alerts exist too.
        if not (date_only and calendar.working(day)):
            return
        primary = cutoff = advance
        yield from signal(advance, "오늘 마감 · 시각 미명시", notice_urgent, date_only=day)
    elif date_only or mode == "normal":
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
                         and options.mode(task) == "aggressive")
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


def next_signal(task: Mapping[str, Any], store: Any, now: datetime | None = None) -> tuple[datetime, str] | None:
    """The next alert that would fire for `task` (a draft row is fine): `(KST moment, detail)` or None.

    Uses the scheduler's own `_signals`; an alert that falls into quiet hours is shown when they end, as in `_enqueue`.
    Snoozes and alerts already delivered are not known here."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    calendar = read_workday_calendar(store)
    options = NotificationPreferences(store)
    raw = dict(task)
    raw.setdefault("id", 0)
    raw.setdefault("title", "")
    derived = decorate_tasks([raw], calendar, moment, options)[0]
    # decorate_tasks rewrites `due` for display; the scheduler reads the stored row plus the derived start day.
    raw["recommended_start"] = derived.get("recommended_start")
    created = _utc(raw.get("created_utc"))
    best = None
    for item in _signals(raw, options.mode(raw), calendar, options.aggressive_minutes, options.date_only_alert):
        at = item.at
        if created is not None and created > at:
            continue
        if options.quiet is not None and options.quiet_at(at):
            at = options.quiet_end_after(at)
        if at > moment and (best is None or at < best[0]):
            best = at, item.detail
    return (best[0].astimezone(KST), best[1]) if best else None


_SIGNAL_LABELS = {"알림 시각 도달": "지정한 알림", "권장 착수일 도래": "권장 착수일"}
HABIT_SIGNAL = "업무 습관 · 권장 착수"  # stored in the queue: keep the key, show DUE_BASED_LABEL
DUE_BASED_LABEL = "마감 기준 알림"


def _due_based_gap(task: Mapping[str, Any], calendar: WorkdayCalendar, moment: datetime) -> str:
    """Why a due-based alert is not the next one: its day has passed, has no workday before it, or has no time."""
    day = habit_preparation_day(task, calendar)
    if day is None:
        return "\n마감 기준 날짜 앞에 근무일이 없어 마감 기준 알림은 울리지 않습니다."
    clock = _time(task.get("habit_clock")) or calendar.end_on(day)
    if clock is None:
        return "\n근무 종료 시각이 없어 마감 기준 알림은 시각을 입력해야 울립니다."
    if datetime.combine(day, clock, KST) <= moment:
        nominal = date.fromisoformat(task["due"][:10]) - timedelta(days=task["habit_start_days"])
        moved = ", 근무일이 아니어서 앞당겨짐" if day != nominal else ""
        return f"\n마감 기준 알림일({schedule_date(day, moment.astimezone(KST).date())}{moved})이 이미 지나 울리지 않습니다."
    return ""


def describe_next_signal(task: Mapping[str, Any], store: Any, now: datetime | None = None) -> str:
    """One or two Korean lines previewing the next alert of `task`."""
    try:
        if task.get("status") in _CLOSED:
            return "끝난 업무라 알림이 없습니다."
        options = NotificationPreferences(store)
        if options.mode({"id": task.get("id", 0), "category": task.get("category")}) == "quiet":
            return "이 업무는 알림이 꺼져 있습니다."
        moment = (now or datetime.now(UTC)).astimezone(UTC)
        found = next_signal(task, store, moment)
        if found is None:
            text = "예정된 알림이 없습니다."
        else:
            at, detail = found
            lead = task.get("habit_start_days")
            label = f"{DUE_BASED_LABEL}(마감 {lead}일 전)" if detail == HABIT_SIGNAL and lead is not None else \
                _SIGNAL_LABELS.get(detail, detail)
            text = f"다음 알림: {schedule_date(at, moment.astimezone(KST).date(), at.time())} · {label}"
        if task.get("habit_start_days") is not None and not task.get("reminder_utc"):
            if not task.get("due"):
                text += "\n실제 마감이 없어 마감 기준 알림은 울리지 않습니다."
            else:
                from .task_recommendations import preparation_day
                calendar = read_workday_calendar(store)
                derived = decorate_tasks([{"id": 0, "title": "", **task}], calendar, moment, options)[0]
                if preparation_day(derived, calendar) is not None:
                    text += "\n권장 착수일이 있어 그 알림이 마감 기준 알림 대신 울립니다."
                elif found is None or found[1] != HABIT_SIGNAL:
                    text += _due_based_gap(task, calendar, moment)
        return text
    except (ValueError, OverflowError):
        return ""


class ReminderRuntime:
    """Claim each alert durably before asking Qt to display it."""

    def __init__(self, store: Any, overlay: Any, *, clock: Callable[[], datetime] | None = None):
        self.store = store
        self.overlay = overlay
        self._clock = clock or (lambda: datetime.now(UTC))
        self._previous: datetime | None = None
        self._window_end: datetime | None = None  # end of the group window that the last immediate alert opened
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
            if changed:
                alert_inbox.snooze_task(db, task_id, due)
            key = ANNUAL_SNOOZE_PREFIX + str(task_id)
            if changed and annual_preparation:
                db.execute(f"INSERT OR REPLACE INTO {settings_table(db)}(key,value) VALUES (?,?)", (key, due))
            else:
                db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", (key,))

    @staticmethod
    def _load_queue(db, tasks, options, calendar) -> dict[int, tuple[_Signal, datetime, bool]]:
        """`{task id: (signal, release time, held for the end of quiet hours)}`."""
        saved = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?", (_QUEUE_KEY,)).fetchone()
        queued = {}
        if saved is not None:
            for task_id, at, release, detail, urgent, snoozed, *rest in json.loads(saved[0]):
                held = bool(rest and rest[0])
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
                queued[task_id] = signal, _utc(release) if held or options.batchable(signal) else moment, held
        return queued

    @staticmethod
    def _save_queue(db, queued) -> None:
        if queued:
            packed = json.dumps([(key, _stamp(signal.at), _stamp(release), signal.detail, signal.urgent, signal.snoozed, held)
                                 for key, (signal, release, held) in queued.items()], ensure_ascii=False)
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

    @staticmethod
    def _kind(signal: _Signal) -> str:
        return DUE_BASED_LABEL if signal.detail == HABIT_SIGNAL else signal.detail

    @classmethod
    def _missed(cls, db, signal: _Signal, reason: str = MISSED_OFF) -> int:
        note = " · ".join(filter(None, (reason, signal.due_label)))
        if signal.detail == "대기 재확인":
            alert_inbox.add(db, signal.task_id, "대기 재확인", signal.title, note, _stamp(signal.at), "recheck")
            return 1
        db.execute("INSERT OR IGNORE INTO missed_reminders(task_id,title,reminder_utc) VALUES (?,?,?)",
                   (signal.task_id, signal.title, _stamp(signal.at)))
        alert_inbox.add(db, signal.task_id, cls._kind(signal), signal.title, note, _stamp(signal.at), "missed")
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
            if recovery:
                alert_inbox.import_legacy(db, now)
            queued = self._load_queue(db, open_tasks, options, calendar)
            batch_ends = {release for signal, release, held in queued.values() if options.batchable(signal) and not held}
            fresh: list[_Signal] = []
            if recovery:
                alert_inbox.mark_unknown(db, attempting=True)
                newly_unknown = db.execute("UPDATE notification_dispatch SET state='unknown' WHERE state='attempting'").rowcount
                lost = [signal for signal, _, held in queued.values() if not held]
                recovered_alerts = bool(newly_unknown or lost)
                for signal in lost:
                    recovered_rechecks += self._missed(db, signal)
                # What quiet hours are holding was recorded as missed already and is still announced when they end.
                queued = {key: entry for key, entry in queued.items() if entry[2]}
            snoozes = {task_id: (_utc(value), value) for task_id, value in db.execute("SELECT task_id,due_utc FROM notification_snoozes")}
            if previous is not None and now > previous:
                for task_id, task in open_tasks.items():
                    mode = active_modes[task_id]
                    created = _utc(task.get("created_utc"))
                    if recovery and task.get("due") and (created is None or created <= previous):
                        day, _, cutoff = _deadline_parts(task, calendar)
                        newly_late = _overdue(day, cutoff, now) and not _overdue(day, cutoff, previous)
                        recovered_overdue += int(newly_late)
                        if newly_late:
                            alert_inbox.add(db, task_id, "마감 초과", task["title"], _deadline_label(task, calendar),
                                            _stamp(now), "overdue", now=now)
                    recheck = task.get("recheck_date")
                    if recovery and recheck:
                        at = recheck_moment(recheck, task.get("recheck_time"), KST)
                        due_again = previous < at <= now and (created is None or created <= at)
                        recovered_rechecks += int(due_again)
                        if due_again:
                            alert_inbox.add(db, task_id, "대기 재확인", task["title"], MISSED_OFF, _stamp(at), "recheck", now=now)
                    signals = list(_signals(task, mode, calendar, options.aggressive_minutes, options.date_only_alert))
                    if task_id in snoozes:
                        snoozed, encoded = snoozes[task_id]
                        if snoozed and snoozed <= now:
                            db.execute("DELETE FROM notification_snoozes WHERE task_id=? AND due_utc=?", (task_id, encoded))
                            db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", (ANNUAL_SNOOZE_PREFIX + str(task_id),))
                            alert_inbox.wake_task(db, task_id)
                            signals = [_Signal(task_id, snoozed, task["title"], "다시 확인할 업무", mode,
                                               snoozed=True, completion_check=task.get("completion_check") or "",
                                               due_label=_deadline_label(task, calendar))] if mode != "quiet" else []
                        else:
                            signals = []
                    ready = [item for item in signals if previous < item.at <= now and (created is None or created <= item.at)
                             and not self._seen_date_only(db, item)]
                    if recovery:
                        for item in {event.at: event for event in ready if event.detail != "대기 재확인"}.values():
                            self._missed(db, item)
                            recovered_alerts = True
                    elif ready:
                        fresh.append(max(ready, key=lambda item: (item.at, item.urgent)))
                for signal in sorted(fresh, key=lambda item: (item.at, not item.urgent)):
                    self._enqueue(db, queued, signal, options, batch_ends, now, quiet_now)
            held_ids: set[int] = set()
            if not quiet_now:
                self._claim_released(db, queued, deliveries, held_ids, now, options)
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
            if recovery:
                alert_inbox.purge(db, now)
            if previous is None or now > previous:
                db.execute("INSERT OR REPLACE INTO reminder_checkpoint(id,through_utc) VALUES (1,?)", (_stamp(now),))
        self._previous = max(self._previous or now, now)
        self._recovering = False
        self._offer_recovery()
        self._display(deliveries, held_ids)
        return decorate_tasks(tasks, calendar, now, options)

    def _enqueue(self, db, queued, signal, options, batch_ends, now, quiet_now) -> None:
        """Decide when `signal` is shown: at once, with the group that follows the first alert, or after quiet hours."""
        held = quiet_now or options.quiet_at(signal.at)
        release = signal.at
        if held:
            release = options.quiet_end_after(signal.at if options.quiet_at(signal.at) else now)
        elif options.batchable(signal):
            window = timedelta(minutes=options.group_minutes)
            if options.values.get("notification_grouping", "mixed") == "combined":
                release = min((end for end in batch_ends if signal.at <= end), default=signal.at + window)
                batch_ends.add(release)
            elif self._window_end is not None and signal.at <= self._window_end:
                release = self._window_end  # follows the alert that opened the window: sent together at its end
            else:
                self._window_end = signal.at + window  # the first alert goes out now and opens the window
            if options.quiet_at(release):
                held, release = True, options.quiet_end_after(release)
        if held:
            self._missed(db, signal, MISSED_QUIET)  # kept in the 알림함 as well
        queued[signal.task_id] = signal, release, held

    @staticmethod
    def _claim(db, signal) -> int | None:
        claim = db.execute(
            """INSERT OR IGNORE INTO notification_dispatch(task_id,intended_utc,state)
               SELECT id,?,'attempting' FROM tasks WHERE id=? AND completed_at IS NULL
               AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=tasks.id)""",
            (_stamp(signal.at), signal.task_id),
        )
        if not claim.rowcount:
            return None
        alert_inbox.add(db, signal.task_id, ReminderRuntime._kind(signal), signal.title, signal.due_label,
                        _stamp(signal.at), "delivered")
        return claim.lastrowid

    def _claim_released(self, db, queued, deliveries, held_ids, now, options):
        available = getattr(self.overlay, "can_show_reminder", lambda _: True)
        channel = getattr(self.overlay, "reminder_channel", lambda mode: "card" if mode == "persistent" else "tray")
        # What quiet hours held back goes out as one batch, in the strongest mode among its alerts.
        held = sorted((signal for signal, release, hold in queued.values() if hold and release <= now), key=lambda s: s.at)
        if held and available(max((signal.mode for signal in held), key=MODES.index)):
            for signal in held:
                del queued[signal.task_id]
                if (identifier := self._claim(db, signal)) is not None:
                    self._mark_date_only(db, signal)
                    deliveries.append((signal, identifier))
                    held_ids.add(identifier)
        claimed_channels = {}
        ordered = sorted(((signal, release) for signal, release, hold in queued.values() if not hold),
                         key=lambda entry: (not entry[0].urgent, options.batchable(entry[0]), entry[1], entry[0].at))
        for signal, release in ordered:
            surface = channel(signal.mode)
            if release > now or not available(signal.mode):
                continue
            batch_key = release if options.batchable(signal) else None
            if surface in claimed_channels and (batch_key is None or claimed_channels[surface] != batch_key):
                continue
            identifier = self._claim(db, signal)
            del queued[signal.task_id]
            if identifier is not None:
                self._mark_date_only(db, signal)
                claimed_channels[surface] = batch_key
                deliveries.append((signal, identifier))

    def _display(self, deliveries: list[tuple[_Signal, int]], held_ids=frozenset()) -> None:
        held = [item for item in deliveries if item[1] in held_ids]
        rest = [item for item in deliveries if item[1] not in held_ids]
        persistent = [item for item in rest if item[0].mode == "persistent"]
        regular = [item for item in rest if item[0].mode != "persistent"]
        batches = [(batch, False) for batch in (regular, persistent) if batch]
        batches.sort(key=lambda entry: not any(signal.urgent for signal, _ in entry[0]))
        if held:
            batches.insert(0, (held, True))
        for batch, after_quiet in batches:
            batch.sort(key=lambda pair: (not pair[0].urgent, pair[0].at))
            first = batch[0][0]
            ids = [dispatch_id for _, dispatch_id in batch]
            postponements = [(signal.task_id, 60 if signal.mode == "normal" else 10,
                              signal.detail == "권장 착수일 도래") for signal, _ in batch]
            mode = max((signal.mode for signal, _ in batch), key=MODES.index) if after_quiet else first.mode
            single = len(batch) == 1 and not after_quiet
            title = first.title if single else f"{QUIET_BATCH_TITLE} {len(batch)}건" if after_quiet else f"챙길 업무 {len(batch)}건"
            if single:
                shown = DUE_BASED_LABEL if first.detail == HABIT_SIGNAL else first.detail
                detail = "\n".join(filter(None, (shown, first.due_label, first.completion_check)))
            else:
                names = [signal.title for signal, _ in batch]
                detail = "\n".join(names[:5] + ([f"외 {len(names) - 5}건"] if len(names) > 5 else []))

            def finish(ids: list[int] = ids) -> None:
                with self.store._write() as db:
                    db.executemany("UPDATE notification_dispatch SET state='delivered' WHERE id=? AND state='attempting'",
                                   ((identifier,) for identifier in ids))

            def snooze(postponements: list[tuple[int, int, bool]] = postponements) -> None:
                for identifier, minutes, annual_preparation in postponements:
                    self.snooze(identifier, minutes, annual_preparation=annual_preparation)

            def undelivered(ids: list[int] = ids) -> None:
                with self.store._write() as db:
                    alert_inbox.mark_unknown(db, ids)
                    db.executemany("UPDATE notification_dispatch SET state='unknown' WHERE id=? AND state='attempting'",
                                   ((identifier,) for identifier in ids))
                self._offer_recovery()

            offered = self.overlay.show_reminder(title, detail, mode=mode,
                task_id=first.task_id if len(batch) == 1 else None, snooze=snooze, delivered=finish, undelivered=undelivered,
                related=tuple((signal.task_id, signal.title) for signal, _ in batch) if len(batch) > 1 else ())
            if not offered:
                undelivered()

    def _offer_recovery(self) -> None:
        db = self.store._connection
        rows = list(db.execute("SELECT id,task_id,title,reminder_utc FROM missed_reminders WHERE acknowledged=0 ORDER BY id"))
        missed = tuple(row[0] for row in rows)
        folded: dict[int, list] = {}  # one line per task, however many of its alerts were missed
        for _, task_id, title, at in rows:
            moment = _utc(at)
            entry = folded.setdefault(task_id, [task_id, title, moment, 0])
            entry[2], entry[3] = max(entry[2], moment), entry[3] + 1
        items = tuple(tuple(entry) for entry in folded.values())
        if hasattr(self.overlay, "set_missed_items"):
            self.overlay.set_missed_items(items)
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

        self.overlay.show_recovery(len(items), len(unknown), rechecks - seen_rechecks, occurrences - seen_occurrences,
                                   acknowledge=acknowledge, inactive_interval=interval, newly_overdue=overdue - seen_overdue)
