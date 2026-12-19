/**
 * 알림 예약 계산(순수 함수). expo 모듈을 import하지 않는다.
 * PC가 계산한 알림 예정(alert_plan)을 휴대폰의 로컬 예약 알림으로 바꾸는 규칙만 담는다.
 */
import type { PlanItem } from '../data/models/alerts';
import type { DataRecord, RecordMap } from '../data/types';

export type NotifyMode = 'all' | 'pc_off' | 'off';

export const WINDOW_DAYS = 14;
/** Android는 앱당 예약 알람 수에 실용 한계(약 50)가 있어 가까운 것부터 이만큼만 예약한다. */
export const MAX_SCHEDULED = 60;
/** PC가 이 시간 안에 서버에 접속했으면 '켜져 있다'고 본다. pc_off에서는 이 창 안에 울릴 알림을 취소한다. */
export const PC_ONLINE_MINUTES = 30;
export const ID_PREFIX = 'sh1-';

export const CHANNEL_URGENT = 'deadline';
export const CHANNEL_GENERAL = 'general';

/** 예약하고 싶은 알림 한 건. */
export interface Wanted {
  id: string;
  atMs: number;
  taskGid: string;
  title: string;
  body: string;
  kind: string;
  urgent: boolean;
  /** 내용 지문. 같은 id인데 제목·내용이 바뀌었으면 다시 예약한다. */
  sig: string;
}

/** 지금 OS에 예약돼 있는 우리 알림(content.data에서 읽은 값). */
export interface Existing {
  id: string;
  atMs: number;
  sig: string;
}

export interface Suppression {
  /** 이 업무의 이 시각(at_utc) 알림은 이미 확인(done)했다. */
  doneAt: Set<string>;
  /** 업무별 미룸 끝 시각(ms). 그 시각 전에 울릴 항목은 건너뛴다. */
  snoozeUntil: Map<string, number>;
}

function fnv1a(text: string, seed: number): number {
  let h = seed >>> 0;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h >>> 0;
}

/** 같은 (업무, 시각, 종류)는 항상 같은 id. 64비트 상당의 16진 문자열. */
export function notificationId(taskGid: string, atUtc: string, kind: string): string {
  const text = `${taskGid}\u0000${atUtc}\u0000${kind}`;
  return ID_PREFIX + fnv1a(text, 0x811c9dc5).toString(16).padStart(8, '0') + fnv1a(text, 0x9747b28c).toString(16).padStart(8, '0');
}

export const isOurId = (id: string) => id.startsWith(ID_PREFIX);

export function signature(title: string, body: string, urgent: boolean): string {
  return fnv1a(`${title}\u0000${body}\u0000${urgent ? 1 : 0}`, 0x811c9dc5).toString(16);
}

export function pcOnline(lastSeen: Date | null | undefined, now: Date): boolean {
  if (!lastSeen) return false;
  return now.getTime() - lastSeen.getTime() <= PC_ONLINE_MINUTES * 60000;
}

export function toWanted(item: PlanItem): Wanted {
  const body = item.detail || item.kind;
  return {
    id: notificationId(item.taskGid, item.atUtc, item.kind),
    atMs: item.at.getTime(),
    taskGid: item.taskGid,
    title: item.title || item.kind || '업무 알림',
    body,
    kind: item.kind,
    urgent: item.urgent,
    sig: signature(item.title, body, item.urgent),
  };
}

export interface ScheduleInput {
  plan: readonly PlanItem[];
  existing: readonly Existing[];
  now: Date;
  mode: NotifyMode;
  /** pc_off에서만 쓴다: 지금 PC가 켜져 있는가(최근 접속). */
  pcOnline?: boolean;
  suppressions?: Suppression;
  cap?: number;
}

export interface ScheduleDiff {
  toSchedule: Wanted[];
  toCancel: string[];
}

/** 예약해야 할 목록(모드·창·상한 적용 후). */
export function desiredNotifications(input: ScheduleInput): Wanted[] {
  const { plan, now, mode, suppressions, cap = MAX_SCHEDULED } = input;
  if (mode === 'off') return [];
  const nowMs = now.getTime();
  const endMs = nowMs + WINDOW_DAYS * 86400000;
  const quietEnd = mode === 'pc_off' && input.pcOnline ? nowMs + PC_ONLINE_MINUTES * 60000 : -1;
  const seen = new Set<string>();
  const out: Wanted[] = [];
  for (const item of plan) {
    const w = toWanted(item);
    if (w.atMs <= nowMs || w.atMs > endMs) continue;
    if (w.atMs <= quietEnd) continue;
    if (suppressions?.doneAt.has(`${w.taskGid}|${item.atUtc}`)) continue;
    const until = suppressions?.snoozeUntil.get(w.taskGid);
    if (until !== undefined && until > w.atMs && item.kind !== SNOOZE_KIND) continue;
    if (seen.has(w.id)) continue;
    seen.add(w.id);
    out.push(w);
  }
  out.sort((a, b) => a.atMs - b.atMs || a.id.localeCompare(b.id));
  return out.slice(0, cap);
}

export function computeSchedule(input: ScheduleInput): ScheduleDiff {
  const wanted = desiredNotifications(input);
  const wantedIds = new Set(wanted.map((w) => w.id));
  const have = new Map(input.existing.map((e) => [e.id, e]));
  const toCancel = input.existing.filter((e) => !wantedIds.has(e.id)).map((e) => e.id);
  const toSchedule = wanted.filter((w) => {
    const e = have.get(w.id);
    return !e || e.sig !== w.sig || e.atMs !== w.atMs;
  });
  return { toSchedule, toCancel };
}

// ---- 알림함 기록 → 건너뛸 항목, 미룸 재알림 ----
export const SNOOZE_KIND = '미룬 알림';

const str = (v: unknown) => (typeof v === 'string' ? v : '');
const ms = (v: unknown) => {
  const t = typeof v === 'string' ? Date.parse(v) : NaN;
  return Number.isFinite(t) ? t : null;
};

/** 알림함(alert) 행에서 '이미 확인했다 / 이 시각까지 미뤘다'를 읽는다. 끝난(완료·삭제) 업무는 alertPlan이 이미 뺀다. */
export function suppressionsFrom(records: RecordMap | Iterable<DataRecord>): Suppression {
  const rows = records instanceof Map ? [...records.values()] : [...(records as Iterable<DataRecord>)];
  const doneAt = new Set<string>();
  const snoozeUntil = new Map<string, number>();
  for (const r of rows) {
    if (r.entity !== 'alert' || r.deleted) continue;
    const task = r.fields.task_id;
    if (typeof task !== 'string') continue;
    const state = str(r.fields.state);
    if (state === 'done') {
      const at = str(r.fields.intended_utc);
      if (at) doneAt.add(`${task}|${at}`);
    } else if (state === 'snoozed') {
      const until = ms(r.fields.snooze_until_utc);
      if (until !== null && until > (snoozeUntil.get(task) ?? 0)) snoozeUntil.set(task, until);
    }
  }
  return { doneAt, snoozeUntil };
}

/** 미룬 알림은 PC 계획에 없으므로 미룸 끝 시각에 한 번 더 울리는 항목을 만든다. */
export function snoozeItems(records: RecordMap | Iterable<DataRecord>, now: Date): PlanItem[] {
  const rows = records instanceof Map ? [...records.values()] : [...(records as Iterable<DataRecord>)];
  const best = new Map<string, PlanItem>();
  for (const r of rows) {
    if (r.entity !== 'alert' || r.deleted || str(r.fields.state) !== 'snoozed' || typeof r.fields.task_id !== 'string') continue;
    const untilStr = str(r.fields.snooze_until_utc);
    const until = ms(untilStr);
    if (until === null || until <= now.getTime()) continue;
    const prev = best.get(r.fields.task_id);
    if (prev && prev.at.getTime() >= until) continue;
    best.set(r.fields.task_id, {
      taskGid: r.fields.task_id,
      atUtc: untilStr,
      at: new Date(until),
      kind: SNOOZE_KIND,
      title: str(r.fields.title),
      detail: str(r.fields.detail),
      urgent: false,
    });
  }
  return [...best.values()];
}
