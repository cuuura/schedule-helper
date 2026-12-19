/** 알림 버튼·탭 응답 → 데이터 행동. expo 모듈에 의존하지 않아 시험할 수 있다. */
import type { DataRecord } from '../data/types';

export const CATEGORY_ID = 'task_alert';
export const ACTION_CONFIRM = 'confirm';
export const ACTION_SNOOZE = 'snooze60';
export const ACTION_COMPLETE = 'complete';
/** expo-notifications의 DEFAULT_ACTION_IDENTIFIER(알림 본문 탭). */
export const ACTION_DEFAULT = 'expo.modules.notifications.actions.DEFAULT';
export const SNOOZE_MINUTES = 60;

export type ResponseAction =
  | { type: 'open'; taskGid: string }
  | { type: 'confirm' | 'snooze' | 'complete'; taskGid: string }
  | { type: 'ignore' };

export function mapResponse(actionId: string, data: Record<string, unknown> | undefined | null): ResponseAction {
  const taskGid = data && typeof data.taskGid === 'string' ? data.taskGid : '';
  if (!taskGid || data?.sh !== 1) return { type: 'ignore' };
  switch (actionId) {
    case ACTION_CONFIRM:
      return { type: 'confirm', taskGid };
    case ACTION_SNOOZE:
      return { type: 'snooze', taskGid };
    case ACTION_COMPLETE:
      return { type: 'complete', taskGid };
    case ACTION_DEFAULT:
      return { type: 'open', taskGid };
    default:
      return { type: 'ignore' };
  }
}

/** 업무의 열린(new·seen·snoozed) 알림 행 gid. 없으면 null. */
export function openAlertGid(records: Iterable<DataRecord>, taskGid: string): string | null {
  let best: DataRecord | null = null;
  for (const r of records) {
    if (r.entity !== 'alert' || r.deleted || r.fields.task_id !== taskGid) continue;
    if (!['new', 'seen', 'snoozed'].includes(String(r.fields.state))) continue;
    if (!best || String(r.fields.intended_utc ?? '') > String(best.fields.intended_utc ?? '')) best = r;
  }
  return best ? best.gid : null;
}

export interface ActionCore {
  records(): ReadonlyMap<string, DataRecord>;
  completeTask(gid: string): Promise<boolean>;
  snoozeAlert(gid: string, minutes: number): Promise<number>;
  confirmAlert(gid: string): Promise<number>;
}

/**
 * 행동을 실행한다. 열기는 호출한 쪽이 화면 이동으로 처리하므로 여기서는 하지 않는다.
 * 확인·미루기는 업무의 열린 알림 행이 있어야 한다(없으면 아무것도 하지 않고 false).
 * 완료는 알림 행이 없어도 업무 gid로 직접 완료한다.
 */
export async function runAction(core: ActionCore, action: ResponseAction): Promise<boolean> {
  if (action.type === 'ignore' || action.type === 'open') return false;
  if (action.type === 'complete') {
    try {
      return await core.completeTask(action.taskGid);
    } catch {
      return false;
    }
  }
  const alertGid = openAlertGid(core.records().values(), action.taskGid);
  if (!alertGid) return false;
  try {
    const n = action.type === 'confirm' ? await core.confirmAlert(alertGid) : await core.snoozeAlert(alertGid, SNOOZE_MINUTES);
    return n > 0;
  } catch {
    return false;
  }
}
