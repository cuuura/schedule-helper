"""기기 종류별 쓰기 제한: alert_plan은 PC만, 휴대폰은 업무 상태·완료와 알림 상태·미루기만 바꿀 수 있다."""
from __future__ import annotations

from schedule_helper import sync_journal

from .store import PHONE_KINDS

MAX_REJECTED_ITEMS = 20
PLAN_ENTITY = sync_journal.PLAN
# 휴대폰이 바꿀 수 있는 필드. 업무: 완료 시각, 보드 상태(할 일·진행·기다림 등)와 기다림 복귀 정보, 알림 미루기 표식
PHONE_TASK_FIELDS = frozenset({"tasks.completed_at", "task_board.@row", "task_board.state", "task_board.recheck_date",
                               "task_board.waiting_prior_state", "task_board.waiting_revision",
                               "notification_snoozes.@row", "notification_snoozes.due_utc"})
# 알림함 행: 읽음·미룸·완료 상태와 미룸 시각
PHONE_ALERT_FIELDS = frozenset({"state", "snooze_until_utc"})
_PHONE_FIELDS = {sync_journal.ENTITY: PHONE_TASK_FIELDS, "alert": PHONE_ALERT_FIELDS}


class Rejections:
    def __init__(self):
        self.count, self.items = 0, []

    def add(self, change, field, reason):
        self.count += 1
        if len(self.items) < MAX_REJECTED_ITEMS:
            self.items.append(dict(gid=change.get("gid"), entity=change.get("entity"), field=field, reason=reason))

    def as_dict(self):
        return dict(count=self.count, items=self.items)


def _known(work, entity, gid):
    """이 계정 사본에 이미 있는 전역 ID인가(휴대폰은 새 ID를 만들 수 없다)."""
    if entity == sync_journal.ENTITY:
        key = sync_journal.task_for_gid(work, gid)
        return key is not None and work.execute("SELECT 1 FROM tasks WHERE id=?", (key,)).fetchone() is not None
    return sync_journal.local_for(work, entity, gid) is not None


def filter_changes(work, kind, changes):
    """(허용한 변경 목록, Rejections). PC는 alert_plan만 걸러 내고, 휴대폰은 위 허용 목록 밖을 모두 버린다. 다른 종류는 sync_device가 이미 막았다."""
    rejected, allowed = Rejections(), []
    for change in changes:
        entity = change["entity"]
        if entity == PLAN_ENTITY and kind != "pc":
            rejected.add(change, None, "알림 예정 목록은 PC만 쓸 수 있습니다.")
            continue
        if kind not in PHONE_KINDS:
            allowed.append(change)
            continue
        if entity not in _PHONE_FIELDS:
            rejected.add(change, None, "휴대폰은 업무 상태와 알림 상태만 바꿀 수 있습니다.")
        elif change["op"] != "upsert":
            rejected.add(change, None, "휴대폰은 업무나 알림을 삭제할 수 없습니다.")
        elif not _known(work, entity, change["gid"]):
            rejected.add(change, None, "휴대폰은 새 업무나 알림을 만들 수 없습니다.")
        else:
            fields = change.get("fields") or {}
            kept = {name: value for name, value in fields.items() if name in _PHONE_FIELDS[entity]}
            for name in fields:
                if name not in kept:
                    rejected.add(change, name, "휴대폰이 바꿀 수 없는 항목입니다.")
            if kept:
                allowed.append(dict(change, fields=kept))
    return allowed, rejected
