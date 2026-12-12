"""Role presets (직군 프리셋): static starting values for the first-run setup window (docs/qa/ROLE-PRESETS.md).

Data and database application only, no Qt.  A preset creates work categories, the repeat rules the user ticked and two
settings (``setup_preset``, ``show_academic``); it never creates tasks.  ``apply_preset`` runs inside the caller's write
transaction and neither commits nor opens one.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from .recurrence_schedule import RecurrenceRule
from .workspace_settings import write_setting
from . import workspace_metadata as meta

ACTOR = "role-preset"
_NO_TASKS_THROUGH = date(1970, 1, 1)


@dataclass(frozen=True)
class Routine:
    key: str
    title: str
    description: str
    lead_days: int
    kind: str  # "rule" | "academic" | "date_required"
    frequency: str = ""
    selector: str = "date"
    weekday: int = 0
    month: int | None = None  # yearly: the month; quarterly: one month of the cycle (3 -> 3,6,9,12)
    academic_keywords: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class RolePreset:
    id: str
    name: str
    summary: str
    categories: tuple[tuple[str, str], ...]
    work_end: str
    notification_mode: int
    overlay_placement: int
    show_academic: bool
    routines: tuple[Routine, ...]


@dataclass(frozen=True)
class RoutineChoice:
    key: str
    first: date | None = None
    lead_days: int | None = None


@dataclass(frozen=True)
class PresetPlan:
    rename: tuple[tuple[int, str, str, str], ...]
    add: tuple[tuple[str, str], ...]
    archive: tuple[tuple[int, str], ...]
    routines: tuple[str, ...]


def _monthly_first(key, title, lead):
    return Routine(key, title, "매월 첫 근무일", lead, "rule", "monthly", "first_workday")


def _monthly_last(key, title, lead):
    return Routine(key, title, "매월 마지막 근무일", lead, "rule", "monthly", "last_workday")


def _quarterly(key, title, lead):
    return Routine(key, title, "분기 마지막 근무일(3·6·9·12월)", lead, "rule", "quarterly", "last_workday", month=3)


def _weekly_monday(key, title, lead):
    return Routine(key, title, "매주 월요일", lead, "rule", "weekly", "weekday", 0)


def _academic(key, title, words, lead):
    label = " 또는 ".join(f'"{word}"' for word in words)
    return Routine(key, title, f"학사 일정 기준, 이름에 {label} {lead}일 전", lead, "academic", "academic",
                   academic_keywords=tuple(words))


_BLUE, _GREEN, _AMBER, _PURPLE, _GRAY = "#3B82F6", "#16A34A", "#D97706", "#8B5CF6", "#6B7280"

PRESETS: tuple[RolePreset, ...] = (
    RolePreset("univ", "대학 행정", "학사·학생·교무와 사업·예산, 시설 업무를 다루는 대학 직원",
               (("학사/학생/교무", _BLUE), ("사업/예산", _GREEN), ("시설/서무", _AMBER)), "18:00", 1, 0, True, (
                   _monthly_first("budget_check", "예산 집행 점검", 3),
                   _academic("enrolment_notice", "수강신청 안내 준비", ("수강신청",), 14),
                   _academic("grade_deadline", "성적 입력 마감 확인", ("성적",), 7))),
    RolePreset("teacher", "초·중·고 교사", "수업·평가, 담임 업무, 업무분장과 공문을 다루는 교사",
               (("수업·평가", _BLUE), ("담임·학생", _PURPLE), ("업무분장·공문", _AMBER)), "16:40", 1, 1, True, (
                   _monthly_last("attendance_close", "출결 마감 확인", 2),
                   _academic("exam_prep", "지필평가 출제 준비", ("지필", "고사"), 21),
                   _academic("record_check", "학생부 점검", ("방학식", "종업"), 14))),
    RolePreset("school_admin", "학교 행정실·교육공무직", "회계·지출, 시설·물품, 인사·복무를 다루는 학교 행정 담당",
               (("회계·지출", _GREEN), ("시설·물품", _AMBER), ("인사·복무·서무", _BLUE)), "18:00", 1, 0, True, (
                   _monthly_last("monthly_close", "월 회계 마감", 3),
                   _quarterly("supply_check", "물품 점검", 5),
                   Routine("year_settlement", "학교회계 결산 준비", "매년 2월 첫 근무일", 14, "rule", "yearly",
                           "first_workday", month=2))),
    RolePreset("office", "일반 사무직", "회의·보고, 프로젝트, 행정·경비를 다루는 사무직",
               (("회의·보고", _BLUE), ("프로젝트", _GREEN), ("행정·경비", _AMBER)), "18:00", 1, 0, False, (
                   _weekly_monday("weekly_report", "주간보고", 1),
                   _monthly_last("expense", "경비 정산", 3),
                   _quarterly("quarter_review", "분기 실적 정리", 5))),
    RolePreset("public", "공공기관·공무원", "공문·민원, 예산·회계, 행정을 다루는 공공 부문 직원",
               (("공문·민원", _BLUE), ("예산·회계", _GREEN), ("행정·서무", _AMBER)), "18:00", 1, 0, False, (
                   _monthly_last("spending", "지출 정리", 3),
                   _quarterly("quarter_report", "분기 실적 보고", 5),
                   Routine("budget_request", "예산 요구", "매년, 첫 날짜를 직접 입력", 14, "date_required", "yearly"))),
    RolePreset("dev", "개발자", "개발·배포, 리뷰·회의, 운영·문서를 다루는 개발자",
               (("개발·배포", _BLUE), ("리뷰·회의", _PURPLE), ("운영·문서", _GRAY)), "18:00", 0, 1, False, (
                   _weekly_monday("sprint_plan", "스프린트 계획", 0),
                   _monthly_first("dependency_check", "의존성·보안 업데이트 점검", 2),
                   Routine("standup", "스탠드업", "매일", 0, "rule", "daily", note="매일 한 건씩 생깁니다"))),
    RolePreset("custom", "직접 설정", "업무 구분을 직접 만들어 쓰는 시작값",
               (("업무", _BLUE),), "18:00", 1, 0, False, ()),
)
_BY_ID = {item.id: item for item in PRESETS}


def preset(preset_id: str) -> RolePreset:
    try:
        return _BY_ID[preset_id]
    except (KeyError, TypeError):
        raise ValueError("알 수 없는 직군입니다.") from None


def _routine(role: RolePreset, key: str) -> Routine:
    for item in role.routines:
        if item.key == key:
            return item
    raise ValueError(f"'{role.name}' 직군에 없는 반복 업무입니다: {key}")


def default_first_date(routine: Routine, today: date) -> date | None:
    if routine.kind != "rule":
        return None
    if routine.frequency == "yearly":
        month = routine.month or 1
        this_year = date(today.year, month, 1)
        return this_year if today <= this_year else date(today.year + 1, month, 1)
    if routine.frequency == "quarterly":
        # the quarter cycle anchors on the month of `first`: use this month if it is in the cycle, else the next one
        cycle = routine.month or 3
        for step in range(3):
            month = (today.month - 1 + step) % 12 + 1
            if (month - cycle) % 3 == 0:
                year = today.year + (today.month - 1 + step) // 12
                return today if step == 0 else date(year, month, 1)
    return today


def academic_match(db, routine: Routine, today: date | None = None) -> tuple[int, str] | None:
    """Nearest upcoming (else latest) academic event whose name contains a keyword; ``today`` defaults to the clock."""
    if not routine.academic_keywords:
        return None
    today = today or date.today()
    try:
        rows = db.execute("""SELECT i.id,e.name,e.day FROM academic_event_ids i JOIN academic_events e
            ON e.name=i.name AND e.day=i.day ORDER BY e.day,i.id""").fetchall()
    except sqlite3.OperationalError:
        return None
    hits = [(row[0], row[1], row[2]) for row in rows if any(word in row[1] for word in routine.academic_keywords)]
    if not hits:
        return None
    upcoming = [hit for hit in hits if hit[2] >= today.isoformat()]
    chosen = upcoming[0] if upcoming else hits[-1]
    return chosen[0], chosen[1]


def _build_rule(db, routine: Routine, choice: RoutineChoice, today: date) -> RecurrenceRule:
    lead = routine.lead_days if choice.lead_days is None else choice.lead_days
    if type(lead) is not int or not 0 <= lead <= 366:
        raise ValueError("미리 알림 일수는 0~366일 사이에서 선택하세요.")
    if routine.kind == "academic":
        match = academic_match(db, routine, today)
        if match is None:
            raise ValueError(f"'{routine.title}'에 맞는 학사 일정이 없습니다. 학사 일정을 가져온 뒤 "
                             "연간 업무 › 반복 규칙에서 만드세요.")
        # The occurrence's nominal (due) day is event day + academic_offset, and preparation is lead_days before it.
        # "N days before the event" is therefore stored as offset=-N calendar days with lead_days=0, so the task is
        # due N days before the event and is prepared that same day (RP-06: offset -14).
        return RecurrenceRule(today, "academic", academic_event=match[0], academic_offset=-lead,
                              holiday="previous")
    if routine.kind == "date_required":
        if choice.first is None:
            raise ValueError(f"'{routine.title}'은(는) 첫 날짜를 입력해야 만들 수 있습니다.")
        first = choice.first
    else:
        first = choice.first or default_first_date(routine, today)
    return RecurrenceRule(first, routine.frequency or "yearly", selector=routine.selector, weekday=routine.weekday,
                          lead_days=lead, units="workday")


def _routine_rules(db, role: RolePreset, choices, today: date):
    """(title, rule) for every chosen routine that has no active rule of the same title yet."""
    result, seen = [], set()
    for choice in choices:
        routine = _routine(role, choice.key)
        if choice.key in seen:
            raise ValueError(f"같은 반복 업무를 두 번 골랐습니다: {routine.title}")
        seen.add(choice.key)
        rule = _build_rule(db, routine, choice, today)  # validates even when the rule already exists
        if db.execute("SELECT 1 FROM recurrence_rules WHERE title=? AND is_active=1", (routine.title,)).fetchone():
            continue
        result.append((routine.title, rule))
    return result


def _category_plan(db, role: RolePreset, first_run: bool):
    meta.ensure_workspace_metadata(db)
    rows = db.execute("SELECT id,name,color,archived FROM work_categories ORDER BY sort_order,id").fetchall()
    active = [row for row in rows if not row[3]]
    untouched = (first_run and len(active) == len(meta.SEED_CATEGORIES)
                 and all(row[1] == name and row[2].upper() == color.upper()
                         for row, (name, color) in zip(active, meta.SEED_CATEGORIES)))
    if untouched and db.execute(
            "SELECT 1 FROM work_category_tasks WHERE category_id IN (%s) LIMIT 1" % ",".join("?" * len(active)),
            [row[0] for row in active]).fetchone():
        untouched = False
    rename, add, archive = [], [], []
    if untouched:
        for index, (name, color) in enumerate(role.categories):
            if index < len(active):
                row = active[index]
                if (row[1], row[2].upper()) != (name, color.upper()):
                    rename.append((row[0], row[1], name, color))
            else:
                add.append((name, color))
        archive = [(row[0], row[1]) for row in active[len(role.categories):]]
    else:
        known = {meta._fold(row[1]) for row in rows}
        add = [(name, color) for name, color in role.categories if meta._fold(name) not in known]
    return tuple(rename), tuple(add), tuple(archive)


def plan_preset(db, preset_id, choices=(), *, first_run: bool, today: date | None = None) -> PresetPlan:
    role = preset(preset_id)
    rename, add, archive = _category_plan(db, role, first_run)
    rules = _routine_rules(db, role, choices, today or date.today())
    return PresetPlan(rename, add, archive, tuple(title for title, _ in rules))


def apply_preset(db, planner, preset_id, choices=(), *, first_run: bool, today: date) -> PresetPlan:
    from .command_store import category_change_before, record_category_change

    role = preset(preset_id)
    rename, add, archive = _category_plan(db, role, first_run)
    rules = _routine_rules(db, role, choices, today)  # every refusal happens before the first write
    order = {row[0]: row[1] for row in db.execute("SELECT id,sort_order FROM work_categories")}
    before = {identifier: category_change_before(db, identifier) for identifier in order}
    index = {name: position for position, (name, _) in enumerate(role.categories)}
    for category_id, _old, name, color in rename:
        meta.save_category_in_transaction(db, name, color, category_id=category_id, sort_order=index[name])
    for category_id, _name in archive:
        db.execute("UPDATE work_categories SET archived=1 WHERE id=?", (category_id,))
    created = []
    top = max(order.values(), default=-1)
    for name, color in add:
        top = min(top + 1, 9999)
        created.append(meta.save_category_in_transaction(db, name, color, sort_order=top))
    for identifier in sorted(set(before) | set(created)):
        record_category_change(db, identifier, before.get(identifier), ACTOR)
    for title, rule in rules:
        # A preset never creates tasks by itself (§1.2): materialise only up to a date long past, so the first
        # occurrences appear through the app's normal repeat processing (a weekend nominal day can be prepared earlier).
        planner.add_repeat(title, rule, through=_NO_TASKS_THROUGH, transaction=db)
    write_setting(db, "setup_preset", role.id)
    if first_run:
        write_setting(db, "show_academic", "1" if role.show_academic else "0")
    return PresetPlan(rename, add, archive, tuple(title for title, _ in rules))
