"""One read-only inbox over the durable state of each review workflow."""
from __future__ import annotations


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
        FROM workspace_chat c WHERE c.state='review'
        UNION ALL SELECT 'waiting',t.id,NULL,t.title,'대기 재확인',NULL
        FROM task_board b JOIN tasks t ON t.id=b.task_id
        WHERE b.state='기다리는 중' AND b.recheck_date<=date('now','+9 hours')
        AND t.completed_at IS NULL AND NOT EXISTS(SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
        UNION ALL SELECT 'annual',NULL,NULL,o.title,'연간 업무',o.category
        FROM annual_observations o WHERE o.observed < strftime('%Y-01-01','now','+9 hours')
        AND NOT EXISTS(SELECT 1 FROM annual_decisions d WHERE d.year=CAST(strftime('%Y','now','+9 hours') AS INTEGER)
            AND d.title=o.title AND d.category=o.category AND d.state<>'확인 대기')
        GROUP BY o.title,o.category
        UNION ALL SELECT 'annual_cancel',t.id,NULL,t.title,'연간 업무 취소',NULL
        FROM annual_cancellation_checks c JOIN tasks t ON t.id=c.task_id WHERE c.answer IS NULL
        UNION ALL SELECT 'habit',h.id,NULL,h.title,'학습 제안',NULL
        FROM habit_proposals h WHERE h.state='pending'
        """)


def entries(store):
    return [dict(row) for row in store._connection.execute(
        "SELECT * FROM confirmations ORDER BY CASE kind WHEN 'source' THEN 0 WHEN 'waiting' THEN 1 ELSE 2 END,title,target,position")]
