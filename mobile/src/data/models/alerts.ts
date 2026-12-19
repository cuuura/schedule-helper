/**
 * 알림함·알림 예정 목록 읽기 모델(순수 함수).
 *  - 알림함은 PC의 alert_inbox.entries와 같게 같은 업무의 행을 한 줄로 접는다(`gids`에 접힌 행 전부).
 *  - 알림 예정 목록(alert_plan)은 PC 기기마다 한 기록이다. PC가 둘 이상이면 합쳐서 task_id+at_utc+kind로 중복을 없앤다.
 */
import type { DataRecord, Json, RecordMap } from '../types';
import { parseUtc } from './dates';
import { isLiveTask } from './tasks';

export type AlertState = 'new' | 'seen' | 'snoozed' | 'done';
export type AlertSection = 'received' | 'snoozed' | 'done';

export const ALERT_STATE_ORDER: readonly AlertState[] = ['new', 'seen', 'snoozed', 'done'];
const KIND_LABELS: Record<string, string> = { duplicate: '중복 의심' }; // PC alert_inbox.KIND_LABELS

export interface AlertLine {
  /** 접힌 알림함 행의 gid들(최근 것 먼저). 행동 함수에는 아무 gid나 넘기면 같은 업무의 열린 행이 함께 바뀐다. */
  gids: string[];
  taskGid: string | null;
  title: string;
  kind: string;
  detail: string;
  at: Date | null;
  state: AlertState;
  section: AlertSection;
  source: string | null;
  count: number;
  snoozeUntil: Date | null;
}

export interface AlertsInbox {
  received: AlertLine[];
  snoozed: AlertLine[];
  done: AlertLine[];
  /** 새 알림이 있는 업무 수(PC 배지와 같다). */
  unread: number;
}

const text = (v: Json | undefined) => (typeof v === 'string' ? v : '');

/** 업무가 완료·보관·삭제되었으면 알림은 끝난 것으로 본다(PC reconcile). 미룸 시각이 지났으면 다시 '새' 알림. */
export function effectiveAlertState(records: RecordMap, rec: DataRecord, now: Date): AlertState {
  const raw = text(rec.fields.state);
  const state: AlertState = (ALERT_STATE_ORDER as readonly string[]).includes(raw) ? (raw as AlertState) : 'new';
  const taskGid = rec.fields.task_id;
  if (typeof taskGid === 'string') {
    const task = records.get(taskGid);
    if (task?.deleted || (task && isLiveTask(task) && (task.fields['tasks.completed_at'] != null || task.fields['task_archive.@row'] === true))) return 'done';
  }
  if (state === 'snoozed') {
    const until = parseUtc(rec.fields.snooze_until_utc);
    if (until && until.getTime() <= now.getTime()) return 'new';
  }
  return state;
}

export function alertsInbox(records: RecordMap, now: Date): AlertsInbox {
  const rows = [...records.values()]
    .filter((r) => r.entity === 'alert' && !r.deleted)
    .sort((a, b) => text(b.fields.intended_utc).localeCompare(text(a.fields.intended_utc)) || b.gid.localeCompare(a.gid));
  const folded = new Map<string, { line: AlertLine; states: Set<AlertState> }>();
  for (const rec of rows) {
    const state = effectiveAlertState(records, rec, now);
    const taskGid = typeof rec.fields.task_id === 'string' ? rec.fields.task_id : null;
    const key = `${taskGid ?? rec.gid}|${state === 'done'}`;
    let entry = folded.get(key);
    const kind = text(rec.fields.kind);
    if (!entry) {
      entry = {
        states: new Set(),
        line: {
          gids: [],
          taskGid,
          title: text(rec.fields.title),
          kind: KIND_LABELS[kind] ?? kind,
          detail: text(rec.fields.detail),
          at: parseUtc(rec.fields.intended_utc),
          state,
          section: 'received',
          source: typeof rec.fields.source === 'string' ? rec.fields.source : null,
          count: 0,
          snoozeUntil: null,
        },
      };
      folded.set(key, entry);
    }
    entry.line.gids.push(rec.gid);
    entry.line.count += 1;
    entry.states.add(state);
    if (state === 'snoozed' && !entry.line.snoozeUntil) entry.line.snoozeUntil = parseUtc(rec.fields.snooze_until_utc);
  }
  const out: AlertsInbox = { received: [], snoozed: [], done: [], unread: 0 };
  for (const { line, states } of folded.values()) {
    line.state = ALERT_STATE_ORDER.find((s) => states.has(s))!;
    line.section = line.state === 'done' ? 'done' : line.state === 'snoozed' ? 'snoozed' : 'received';
    out[line.section].push(line);
    if (line.state === 'new') out.unread += 1;
  }
  return out;
}

export interface PlanItem {
  taskGid: string;
  atUtc: string;
  at: Date;
  kind: string;
  title: string;
  detail: string;
  urgent: boolean;
}

export interface AlertPlanOptions {
  /** 이 시각 이후 항목만(기본: 전부). */
  after?: Date;
  /** 완료·보관·삭제된 업무의 항목을 뺀다(기본 true). 휴대폰이 방금 완료한 업무의 알림이 남지 않게 한다. */
  skipClosedTasks?: boolean;
}

export function alertPlan(records: RecordMap, options: AlertPlanOptions = {}): PlanItem[] {
  const { after, skipClosedTasks = true } = options;
  const seen = new Set<string>();
  const items: PlanItem[] = [];
  for (const rec of records.values()) {
    if (rec.entity !== 'alert_plan' || rec.deleted || !Array.isArray(rec.fields.items)) continue;
    for (const raw of rec.fields.items) {
      if (!raw || typeof raw !== 'object' || Array.isArray(raw)) continue;
      const item = raw as Record<string, Json>;
      const taskGid = item.task_id;
      const atUtc = item.at_utc;
      const at = parseUtc(atUtc);
      if (typeof taskGid !== 'string' || typeof atUtc !== 'string' || !at) continue;
      const kind = text(item.kind);
      const key = `${taskGid}|${atUtc}|${kind}`;
      if (seen.has(key)) continue;
      if (after && at.getTime() <= after.getTime()) continue;
      if (skipClosedTasks) {
        const task = records.get(taskGid);
        if (task && (task.deleted || task.fields['tasks.completed_at'] != null || task.fields['task_archive.@row'] === true)) continue;
      }
      seen.add(key);
      items.push({ taskGid, atUtc, at, kind, title: text(item.title), detail: text(item.detail), urgent: item.urgent === true });
    }
  }
  return items.sort((a, b) => a.at.getTime() - b.at.getTime() || a.taskGid.localeCompare(b.taskGid) || a.kind.localeCompare(b.kind));
}
