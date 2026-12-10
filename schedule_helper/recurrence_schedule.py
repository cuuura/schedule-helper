"""Calendar recurrence projection and persistence for independent task occurrences."""

from __future__ import annotations

import calendar as month_calendar
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from itertools import chain
from typing import Iterator

from .desktop_timing import KST, WorkdayCalendar, _stamp


FREQUENCIES = {"daily": "매일", "weekly": "매주", "monthly": "매월", "quarterly": "분기",
               "semester": "매 학기", "yearly": "매년", "academic": "학사 일정 기준"}
SELECTORS = {"date": "시작일과 같은 날짜", "weekday": "매주의 지정 요일", "first_workday": "첫 근무일",
             "last_workday": "마지막 근무일", "nth_weekday": "N번째 요일"}
HOLIDAYS = {"keep": "유지", "previous": "직전 근무일", "next": "다음 근무일"}
_MONTHS = {"monthly": 1, "quarterly": 3, "semester": 6, "yearly": 12}
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS recurrence_schedules(
        rule_id INTEGER PRIMARY KEY REFERENCES recurrence_rules(id),
        schedule TEXT NOT NULL, effective_date TEXT,
        revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1))""",
    """CREATE TABLE IF NOT EXISTS recurrence_slots(
        rule_id INTEGER NOT NULL REFERENCES recurrence_rules(id), slot TEXT NOT NULL,
        nominal_date TEXT NOT NULL, preparation_date TEXT, task_id INTEGER UNIQUE REFERENCES tasks(id),
        PRIMARY KEY(rule_id,slot))""",
    """CREATE TABLE IF NOT EXISTS recurrence_schedule_history(
        id INTEGER PRIMARY KEY, rule_id INTEGER NOT NULL REFERENCES recurrence_rules(id), revision INTEGER NOT NULL,
        title TEXT NOT NULL, schedule TEXT NOT NULL, effective_date TEXT)""",
    """CREATE TABLE IF NOT EXISTS recurrence_overrides(
        rule_id INTEGER NOT NULL REFERENCES recurrence_rules(id), slot TEXT NOT NULL,
        nominal_date TEXT NOT NULL, due_date TEXT NOT NULL, title TEXT NOT NULL, PRIMARY KEY(rule_id,slot))""",
    """CREATE TABLE IF NOT EXISTS academic_event_ids(
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, day TEXT NOT NULL, UNIQUE(name,day),
        FOREIGN KEY(name,day) REFERENCES academic_events(name,day) ON UPDATE CASCADE ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS task_academic_anchors(
        task_id INTEGER PRIMARY KEY REFERENCES tasks(id), event_id INTEGER NOT NULL REFERENCES academic_event_ids(id),
        frozen_preparation TEXT)""",
)


def prepare_schema(db) -> None:
    table = db.execute("SELECT sql FROM sqlite_master WHERE name='recurrence_rules'").fetchone()[0]
    ddl = "".join(table.lower().split())
    if "interval_daysin(1,7)" in ddl:
        db.execute("""CREATE TABLE recurrence_rules_migrating(
            id INTEGER PRIMARY KEY,title TEXT NOT NULL,first_date TEXT NOT NULL,
            interval_days INTEGER NOT NULL CHECK(interval_days>0),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)))""")
        db.execute("""CREATE TABLE recurrence_occurrences_migrating(
            rule_id INTEGER NOT NULL REFERENCES recurrence_rules_migrating(id), occurrence_date TEXT NOT NULL,
            task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id), PRIMARY KEY(rule_id,occurrence_date))""")
        db.execute("INSERT INTO recurrence_rules_migrating SELECT * FROM recurrence_rules")
        db.execute("INSERT INTO recurrence_occurrences_migrating SELECT * FROM recurrence_occurrences")
        db.execute("DROP TABLE recurrence_occurrences")
        db.execute("DROP TABLE recurrence_rules")
        db.execute("ALTER TABLE recurrence_rules_migrating RENAME TO recurrence_rules")
        db.execute("ALTER TABLE recurrence_occurrences_migrating RENAME TO recurrence_occurrences")
    for statement in _SCHEMA:
        db.execute(statement)
    db.execute("INSERT OR IGNORE INTO academic_event_ids(name,day) SELECT name,day FROM academic_events")


def has_schema(db) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recurrence_schedules'").fetchone() is not None


def validate_schema(db, objects) -> None:
    fields = {
        "recurrence_schedules": ("effective_date",),
        "recurrence_slots": ("nominal_date", "preparation_date"),
        "recurrence_schedule_history": ("effective_date",),
        "recurrence_overrides": ("nominal_date", "due_date"),
        "academic_event_ids": ("day",),
        "task_academic_anchors": ("frozen_preparation",),
    }
    present = {name for name in fields if name in objects}
    if not present:
        return
    if present != set(fields) or any(objects[name] != "table" for name in fields):
        raise ValueError("반복 규칙과 학사 일정 구조를 읽을 수 없습니다.")
    for table, columns in fields.items():
        for column in columns:
            values = db.execute(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL")
            if any(date.fromisoformat(row[0]).isoformat() != row[0] for row in values):
                raise ValueError("반복 또는 학사 일정 날짜를 읽을 수 없습니다.")
    for table in ("recurrence_schedules", "recurrence_schedule_history"):
        for (raw,) in db.execute(f"SELECT schedule FROM {table}"):
            RecurrenceRule.decode(raw)
    if db.execute("""
        SELECT 1 FROM recurrence_slots s LEFT JOIN recurrence_occurrences o
            ON o.rule_id=s.rule_id AND o.occurrence_date=s.nominal_date AND o.task_id=s.task_id
        WHERE s.task_id IS NOT NULL AND (o.task_id IS NULL OR s.preparation_date IS NULL)
        LIMIT 1
        """).fetchone():
        raise ValueError("반복 회차와 생성 업무 정보가 일치하지 않습니다.")


def freeze_academic_preparations(db, event_id: int, old_day: date, work: WorkdayCalendar) -> None:
    links = db.execute("""
        SELECT a.task_id,p.lead_days FROM task_academic_anchors a
        JOIN task_plan p ON p.task_id=a.task_id JOIN tasks t ON t.id=a.task_id
        WHERE a.event_id=? AND a.frozen_preparation IS NULL AND t.completed_at IS NOT NULL
        """, (event_id,)).fetchall()
    for task_id, lead in links:
        try:
            original = work.preparation_day(work.subtract_workdays(old_day, lead))
        except OverflowError:
            continue
        if original is not None:
            db.execute("UPDATE task_academic_anchors SET frozen_preparation=? WHERE task_id=?",
                       (original.isoformat(), task_id))


@dataclass(frozen=True)
class RecurrenceRule:
    first: date
    frequency: str
    end: date | None = None
    selector: str = "date"
    weekday: int = 0
    ordinal: int = 1
    holiday: str = "keep"
    lead_days: int = 0
    units: str = "calendar"
    reminder_clock: str | None = None
    academic_event: int | None = None
    academic_offset: int = 0
    academic_anchor: str = "start"  # which day of the event the offset counts from: its first ("start") or last ("end") day

    def __post_init__(self):
        if type(self.first) is not date or (self.end is not None and (type(self.end) is not date or self.end < self.first)):
            raise ValueError("반복 시작일과 종료일을 확인하세요.")
        if self.frequency not in FREQUENCIES or self.holiday not in HOLIDAYS:
            raise ValueError("반복 주기와 휴일 보정을 확인하세요.")
        selectors = {"date"}
        if self.frequency == "weekly":
            selectors.add("weekday")
        if self.frequency in _MONTHS:
            selectors.update(("first_workday", "last_workday", "nth_weekday"))
        if self.selector not in selectors or type(self.weekday) is not int or not 0 <= self.weekday <= 6:
            raise ValueError("반복의 날짜 또는 요일을 확인하세요.")
        if type(self.ordinal) is not int or self.ordinal not in {-1, 1, 2, 3, 4, 5}:
            raise ValueError("요일의 순서를 확인하세요.")
        if type(self.lead_days) is not int or not 0 <= self.lead_days <= 366 or self.units not in {"calendar", "workday"}:
            raise ValueError("준비 일수는 0~366일 사이에서 선택하세요.")
        if self.reminder_clock is not None:
            clock = time.fromisoformat(self.reminder_clock)
            if clock.strftime("%H:%M") != self.reminder_clock or clock.tzinfo is not None:
                raise ValueError("준비 알림 시간은 HH:MM으로 입력하세요.")
        if type(self.academic_offset) is not int or not -366 <= self.academic_offset <= 366:
            raise ValueError("학사 일정 기준 일수는 -366~366일 사이에서 선택하세요.")
        if self.academic_event is not None and (type(self.academic_event) is not int or self.academic_event < 1):
            raise ValueError("학사 일정을 확인하세요.")
        if self.frequency != "academic" and (self.academic_event is not None or self.academic_offset):
            raise ValueError("학사 일정 기준 반복에서만 학사 기준일을 선택하세요.")
        if self.academic_anchor not in ("start", "end") or (self.academic_anchor == "end" and self.frequency != "academic"):
            raise ValueError("학사 일정의 시작일과 종료일 중 기준을 고르세요.")

    def encode(self) -> str:
        data = asdict(self)
        if data["academic_anchor"] == "start":
            del data["academic_anchor"]  # rules written before the choice existed encode the same
        data["first"] = self.first.isoformat()
        data["end"] = self.end.isoformat() if self.end else None
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

    @classmethod
    def decode(cls, raw: str) -> RecurrenceRule:
        data = json.loads(raw)
        if not isinstance(data, dict) or "first" not in data or "end" not in data:
            raise ValueError("반복 규칙을 읽을 수 없습니다.")
        data["first"] = date.fromisoformat(data["first"])
        data["end"] = date.fromisoformat(data["end"]) if data["end"] is not None else None
        return cls(**data)


@dataclass(frozen=True)
class Occurrence:
    rule_id: int
    title: str
    slot: str
    nominal: date
    due: date
    preparation: date


def _step_workdays(day: date, length: int, work: WorkdayCalendar) -> date:
    step = timedelta(days=-1 if length < 0 else 1)
    remaining = abs(length)
    while remaining:
        day += step
        if work.working(day):
            remaining -= 1
    return day


def _next_workday(day: date, work: WorkdayCalendar) -> date:
    while not work.working(day):
        day += timedelta(days=1)
    return day


def _preparation_day(rule: RecurrenceRule, work: WorkdayCalendar, nominal: date, due: date) -> date | None:
    lead = (_step_workdays(nominal, -rule.lead_days, work) if rule.units == "workday"
            else nominal - timedelta(days=rule.lead_days))
    return work.preparation_day(min(lead, due))


def _monthly_day(year: int, month: int, rule: RecurrenceRule, work: WorkdayCalendar) -> date | None:
    last = month_calendar.monthrange(year, month)[1]
    if rule.selector == "first_workday":
        return next((date(year, month, day) for day in range(1, last + 1)
                     if work.working(date(year, month, day))), None)
    if rule.selector == "last_workday":
        return next((date(year, month, day) for day in range(last, 0, -1)
                     if work.working(date(year, month, day))), None)
    if rule.selector == "nth_weekday":
        if rule.ordinal == -1:
            number = last - (date(year, month, last).weekday() - rule.weekday) % 7
        else:
            number = 1 + (rule.weekday - date(year, month, 1).weekday()) % 7 + 7 * (rule.ordinal - 1)
        return date(year, month, number) if number <= last else None
    return date(year, month, min(last, rule.first.day))


def _nominal(rule: RecurrenceRule, work: WorkdayCalendar, start: date, end: date,
             academic_day: date | None) -> Iterator[tuple[str, date]]:
    start = max(start, rule.first)
    if rule.end is not None:
        end = min(end, rule.end)
    if start > end:
        return
    if rule.frequency == "academic":
        if academic_day is not None:
            try:
                day = (_step_workdays(academic_day, rule.academic_offset, work) if rule.units == "workday"
                       else academic_day + timedelta(days=rule.academic_offset))
            except OverflowError:
                return
            if start <= day <= end:
                yield f"event:{rule.academic_event}", day
        return
    if rule.frequency in {"daily", "weekly"}:
        stride = 1 if rule.frequency == "daily" else 7
        delta = (rule.weekday - rule.first.weekday()) % 7 if rule.selector == "weekday" else 0
        anchor = rule.first.toordinal() + delta
        first = max(0, (start.toordinal() - anchor + stride - 1) // stride)
        for num in range(anchor + stride * first, end.toordinal() + 1, stride):
            day = date.fromordinal(num)
            yield day.isoformat(), day
        return
    months = _MONTHS[rule.frequency]
    anchor = rule.first.year * 12 + rule.first.month - 1
    start_month = start.year * 12 + start.month - 1
    end_month = end.year * 12 + end.month - 1
    first = max(0, (start_month - anchor + months - 1) // months)
    for value in range(anchor + months * first, end_month + 1, months):
        year, month = divmod(value, 12)
        nominal = _monthly_day(year, month + 1, rule, work)
        if nominal is not None and start <= nominal <= end:
            yield f"{year:04d}-{month + 1:02d}", nominal


def project(rule_id: int, title: str, rule: RecurrenceRule, work: WorkdayCalendar, start: date,
            end: date, academic_day: date | None = None) -> Iterator[Occurrence]:
    for key, nominal in _nominal(rule, work, start, end, academic_day):
        try:
            due = nominal
            if rule.holiday == "previous":
                due = work.preparation_day(nominal)
                if due is None:
                    continue
            elif rule.holiday == "next":
                due = _next_workday(nominal, work)
            preparation = _preparation_day(rule, work, nominal, due)
        except OverflowError:
            continue
        if preparation is not None:
            yield Occurrence(rule_id, title, key, nominal, due, preparation)


def _academic_day(db, rule: RecurrenceRule) -> date | None:
    if rule.academic_event is None:
        return None
    if rule.academic_anchor == "end" and any(row[1] == "end_day" for row in db.execute("PRAGMA table_info(academic_events)")):
        row = db.execute("""SELECT COALESCE(e.end_day,e.day) FROM academic_event_ids i JOIN academic_events e
            ON e.name=i.name AND e.day=i.day WHERE i.id=?""", (rule.academic_event,)).fetchone()
    else:
        row = db.execute("SELECT day FROM academic_event_ids WHERE id=?", (rule.academic_event,)).fetchone()
    return date.fromisoformat(row[0]) if row is not None else None


def schedules(db, only_rule: int | None = None):
    if not has_schema(db):
        return ()
    return db.execute(
        """SELECT r.id,r.title,s.schedule,s.revision,s.effective_date FROM recurrence_rules r
           JOIN recurrence_schedules s ON s.rule_id=r.id
           WHERE r.is_active=1 AND (? IS NULL OR r.id=?) ORDER BY r.id""", (only_rule, only_rule)
    ).fetchall()


def _overrides(db, rule_id, rule, work) -> dict[str, Occurrence]:
    result = {}
    for slot, nominal, due, title in db.execute("""
        SELECT slot,nominal_date,due_date,title FROM recurrence_overrides WHERE rule_id=?
        """, (rule_id,)):
        day = date.fromisoformat(due)
        try:
            preparation = _preparation_day(rule, work, day, day)
        except OverflowError:
            continue
        if preparation is not None:
            result[slot] = Occurrence(rule_id, title, slot, date.fromisoformat(nominal), day, preparation)
    return result


def _future_bound(day: date, rule: RecurrenceRule, work: WorkdayCalendar) -> date:
    """Find the last possible nominal day for a preparation ready through day."""
    try:
        next_workday = _next_workday(day + timedelta(days=1), work)
        bound = (_step_workdays(next_workday, rule.lead_days, work) if rule.units == "workday"
                 else next_workday + timedelta(days=rule.lead_days))
        return _next_workday(bound, work) if rule.holiday == "previous" else bound
    except OverflowError:
        return date.max


def materialize(db, insert_task, through: date, work: WorkdayCalendar, only_rule: int | None = None) -> int:
    created = 0
    for rule_id, title, raw, _, effective in schedules(db, only_rule):
        rule = RecurrenceRule.decode(raw)
        previous = {row[0] for row in db.execute("SELECT slot FROM recurrence_slots WHERE rule_id=?", (rule_id,))}
        known = {row[0] for row in db.execute(
            "SELECT occurrence_date FROM recurrence_occurrences WHERE rule_id=?", (rule_id,)
        )}
        start = date.fromisoformat(effective) if effective else rule.first
        bound = _future_bound(through, rule, work)
        replacements = _overrides(db, rule_id, rule, work)
        planned = (item for item in project(rule_id, title, rule, work, start, bound, _academic_day(db, rule))
                   if item.slot not in replacements)
        for item in chain(planned, replacements.values()):
            if item.preparation > through or item.slot in previous or item.nominal.isoformat() in known:
                continue
            task = insert_task(db, item.title, item.due.isoformat())
            db.execute("INSERT INTO recurrence_occurrences VALUES(?,?,?)", (rule_id, item.nominal.isoformat(), task))
            db.execute("""INSERT INTO recurrence_slots(rule_id,slot,nominal_date,preparation_date,task_id)
                          VALUES(?,?,?,?,?)""", (rule_id, item.slot, item.nominal.isoformat(), item.preparation.isoformat(), task))
            created += 1
            if rule.reminder_clock is not None:
                at = datetime.combine(item.preparation, time.fromisoformat(rule.reminder_clock), KST)
                try:
                    reminder = _stamp(at)
                except OverflowError:
                    continue
                db.execute("UPDATE tasks SET reminder_at=?,scheduled_utc=created_at WHERE id=?", (reminder, task))
    return created


def preview(db, work: WorkdayCalendar, start: date, end: date) -> list[Occurrence]:
    result = []
    extended = schedules(db)
    for rule_id, title, raw, _, effective in extended:
        rule = RecurrenceRule.decode(raw)
        slots = {item[0] for item in db.execute("SELECT slot FROM recurrence_slots WHERE rule_id=?", (rule_id,))}
        known = {item[0] for item in db.execute("SELECT occurrence_date FROM recurrence_occurrences WHERE rule_id=?", (rule_id,))}
        nominal_start = start
        if rule.holiday == "next" and start > date.min:
            nominal_start = work.preparation_day(start - timedelta(days=1)) or date.min
        if effective:
            nominal_start = max(nominal_start, date.fromisoformat(effective))
        replacements = _overrides(db, rule_id, rule, work)
        planned = (item for item in project(rule_id, title, rule, work, nominal_start, _future_bound(end, rule, work),
                                           _academic_day(db, rule)) if item.slot not in replacements)
        for item in chain(planned, replacements.values()):
            if start <= item.due <= end and item.slot not in slots and item.nominal.isoformat() not in known:
                result.append(item)
    advanced_ids = {row[0] for row in extended}
    for rule_id, title, first, interval in db.execute(
        "SELECT id,title,first_date,interval_days FROM recurrence_rules WHERE is_active=1"
    ):
        if rule_id in advanced_ids:
            continue
        anchor = date.fromisoformat(first)
        known = {item[0] for item in db.execute(
            "SELECT occurrence_date FROM recurrence_occurrences WHERE rule_id=? AND occurrence_date BETWEEN ? AND ?",
            (rule_id, start.isoformat(), end.isoformat()),
        )}
        initial = max(0, ((start - anchor).days + interval - 1) // interval)
        for value in range(anchor.toordinal() + interval * initial, end.toordinal() + 1, interval):
            day = date.fromordinal(value)
            stamp = day.isoformat()
            if stamp not in known:
                result.append(Occurrence(rule_id, title, stamp, day, day, day))
    return sorted(result, key=lambda item: (item.due, item.rule_id, item.nominal))
