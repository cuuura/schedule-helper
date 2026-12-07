"""One read-only inbox over the durable state of each review workflow."""
from __future__ import annotations

from datetime import date, datetime

from .display_text import current_day, schedule_from_iso, schedule_with_relative
from .planning import KST, PlanningStore, annual_open
from .waiting import recheck_text


def install(store):
    store._connection.execute("""
        CREATE TEMP VIEW IF NOT EXISTS confirmations AS
        SELECT 'source' AS kind, r.id AS target, i.position AS position,
            CASE WHEN i.title IS NOT NULL THEN i.title ELSE COALESCE(n.reason, NULLIF(r.input,''),'첨부 자료') END AS title,
            CASE WHEN i.date_status IN (2,3) THEN '날짜 확인' ELSE '자료 검토' END AS caption,
            NULL AS category
        FROM ai_registration_requests r
        LEFT JOIN ai_registration_items i ON i.request_id=r.id AND i.approved=0
        LEFT JOIN ai_reference_notices n ON n.request_id=r.id WHERE r.state='ready'
        UNION ALL SELECT 'chat',c.task_id,c.id,c.title,'대화 변경 승인',NULL
        FROM workspace_chat c JOIN task_instances ti ON ti.task_id=c.task_id AND ti.instance=c.instance
        WHERE c.state='review' AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=c.task_id)
        UNION ALL SELECT 'annual_cancel',t.id,NULL,t.title,'연간 업무 취소',NULL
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
        kind, caption = "command", "업무 영구 삭제 확인" if item["permanent"] else "대화 명령 확인"
        if item.get("reset"):
            kind, caption = "workspace_reset", "업무 데이터 초기화 확인"
        rows.append(dict(kind=kind, target=item["id"], position=None, title=item["question"], caption=caption, category=None))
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
    priority = {"source": 0, "waiting": 1}
    return sorted(rows, key=lambda row: (priority.get(row["kind"], 2), row["title"],
                                         row["target"] or 0, row["position"] or 0))
