"""One read-only inbox over the durable state of each review workflow (no AI proposals or chat commands)."""
from __future__ import annotations

from datetime import date, datetime

from .display_text import current_day, schedule_from_iso, schedule_with_relative
from .planning import KST, PlanningStore, annual_open
from .waiting import recheck_text


def install(store):
    store._connection.execute("""
        CREATE TEMP VIEW IF NOT EXISTS confirmations AS
        SELECT 'annual_cancel' AS kind,t.id AS target,NULL AS position,t.title AS title,'연간 업무 취소' AS caption,NULL AS category
        FROM annual_cancellation_checks c JOIN tasks t ON t.id=c.task_id WHERE c.answer IS NULL
        UNION ALL SELECT 'habit',h.id,NULL,h.title,'학습 제안',NULL
        FROM habit_proposals h WHERE h.state='pending'
        """)


def _shown(value, today, relative=False):
    return schedule_from_iso(value, today, relative=relative) if value else ""


def entries(store, *, current: date | datetime | None = None):
    rows = [dict(row) for row in store._connection.execute("SELECT * FROM confirmations")]
    shown_day = (current.astimezone(KST).date() if isinstance(current, datetime) and current.utcoffset() is not None
                 else current.date() if isinstance(current, datetime) else current) or current_day()
    from .academic_impact import pending as academic_impacts
    from .command_store import CommandService

    for item in CommandService(store).pending():
        if item.get("reset"):  # the app has no chat any more: only the data reset still asks for a confirmation
            rows.append(dict(kind="workspace_reset", target=item["id"], position=None, title=item["question"],
                             caption="업무 데이터 초기화 확인", category=None))
    rows.extend(dict(kind="academic_impact", target=item["id"], task_id=item["task_id"], position=None,
                     title=item["title"], caption=f"학사 일정 변경 영향 · {item['event']} · {_shown(item['new_day'], shown_day)}",
                     category=None) for item in academic_impacts(store))
    planning = PlanningStore(store)
    for item in planning.waiting_reviews(current):
        moment = _shown(recheck_text(item["recheck_date"], item["recheck_time"]), shown_day, True)
        rows.append(dict(kind="waiting", target=item["id"], position=None, title=item["title"],
                         caption=f"대기 재확인 · {moment}", category=None))
    annual_day = current
    if isinstance(current, datetime):
        local = current.astimezone(KST) if current.utcoffset() is not None else current
        annual_day = local.date()
    period_year, basis = planning.current_annual_selection(annual_day)
    for item in planning.annual_period_candidates(period_year, basis):
        if annual_open(item, annual_day):
            rows.append(dict(kind="annual", target=None, position=None, title=item["title"], category=item["category"],
                             caption=f"연간 업무 · {_shown(item['preparation'], shown_day, True)}", year=item["year"],
                             period_year=period_year, basis=basis))
    priority = {"waiting": 1}
    return sorted(rows, key=lambda row: (priority.get(row["kind"], 2), row["title"],
                                         row["target"] or 0, row["position"] or 0))
