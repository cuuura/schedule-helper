import { ACTION_COMPLETE, ACTION_CONFIRM, ACTION_DEFAULT, ACTION_SNOOZE, mapResponse, openAlertGid, runAction, type ActionCore } from '../src/notifications/actions';
import {
  computeSchedule,
  desiredNotifications,
  MAX_SCHEDULED,
  notificationId,
  pcOnline,
  snoozeItems,
  suppressionsFrom,
  type Existing,
  type NotifyMode,
} from '../src/notifications/plan';
import type { PlanItem } from '../src/data/models/alerts';
import type { DataRecord } from '../src/data/types';

const NOW = new Date('2026-12-17T00:00:00Z');
const min = (n: number) => new Date(NOW.getTime() + n * 60000);
const item = (task: string, at: Date, over: Partial<PlanItem> = {}): PlanItem => ({
  taskGid: task,
  atUtc: at.toISOString().replace('.000Z', 'Z'),
  at,
  kind: '마감',
  title: `업무 ${task}`,
  detail: '상세',
  urgent: false,
  ...over,
});
const diff = (plan: PlanItem[], over: { existing?: Existing[]; mode?: NotifyMode; pcOnline?: boolean; cap?: number } = {}) =>
  computeSchedule({ plan, existing: over.existing ?? [], now: NOW, mode: over.mode ?? 'all', pcOnline: over.pcOnline, cap: over.cap });
const rec = (gid: string, entity: string, fields: Record<string, any>): DataRecord => ({ gid, entity, fields, clocks: {}, deleted: false });

describe('identifier', () => {
  it('같은 입력은 같은 id, 하나라도 다르면 다른 id', () => {
    const a = notificationId('t1', '2026-12-17T08:00:00Z', '마감');
    expect(notificationId('t1', '2026-12-17T08:00:00Z', '마감')).toBe(a);
    expect(a).toMatch(/^sh1-[0-9a-f]{16}$/);
    expect(new Set([a, notificationId('t2', '2026-12-17T08:00:00Z', '마감'), notificationId('t1', '2026-12-17T08:01:00Z', '마감'), notificationId('t1', '2026-12-17T08:00:00Z', '다른')]).size).toBe(4);
  });
  it('필드 경계가 섞이지 않는다', () => {
    expect(notificationId('ab', 'c', 'd')).not.toBe(notificationId('a', 'bc', 'd'));
  });
});

describe('computeSchedule', () => {
  it('새 항목은 예약, 이미 예약된 같은 항목은 그대로, 사라진 항목은 취소', () => {
    const a = item('a', min(60));
    const b = item('b', min(120));
    const first = diff([a, b]);
    expect(first.toSchedule.map((w) => w.taskGid)).toEqual(['a', 'b']);
    const existing: Existing[] = first.toSchedule.map((w) => ({ id: w.id, atMs: w.atMs, sig: w.sig }));
    expect(diff([a, b], { existing })).toEqual({ toSchedule: [], toCancel: [] });
    const next = diff([b], { existing });
    expect(next.toCancel).toEqual([first.toSchedule[0].id]);
    expect(next.toSchedule).toEqual([]);
  });
  it('제목이 바뀌면 같은 id로 다시 예약', () => {
    const a = item('a', min(60));
    const w = diff([a]).toSchedule[0];
    const next = diff([{ ...a, title: '바뀜' }], { existing: [{ id: w.id, atMs: w.atMs, sig: w.sig }] });
    expect(next.toSchedule.map((x) => x.id)).toEqual([w.id]);
    expect(next.toCancel).toEqual([]);
  });
  it('지난 시각·14일 밖은 건너뛰고 예약된 지난 것은 취소', () => {
    const d = diff([item('past', min(-5)), item('in', min(14 * 1440 - 1)), item('out', min(14 * 1440 + 1))], { existing: [{ id: 'sh1-old', atMs: 1, sig: '' }] });
    expect(d.toSchedule.map((w) => w.taskGid)).toEqual(['in']);
    expect(d.toCancel).toEqual(['sh1-old']);
  });
  it('상한을 넘으면 가까운 것부터', () => {
    const plan = Array.from({ length: 80 }, (_, i) => item(`t${String(i).padStart(2, '0')}`, min(10 + (79 - i))));
    const d = diff(plan);
    expect(d.toSchedule).toHaveLength(MAX_SCHEDULED);
    expect(d.toSchedule[0].taskGid).toBe('t79');
    expect(Math.max(...d.toSchedule.map((w) => w.atMs))).toBe(min(10 + 59).getTime());
    expect(diff(plan, { cap: 3 }).toSchedule).toHaveLength(3);
  });
  it('같은 id 중복은 한 번', () => {
    const a = item('a', min(60));
    expect(diff([a, { ...a }]).toSchedule).toHaveLength(1);
  });
  it('모드 off는 모두 취소', () => {
    const d = diff([item('a', min(60))], { mode: 'off', existing: [{ id: 'sh1-x', atMs: 1, sig: '' }] });
    expect(d).toEqual({ toSchedule: [], toCancel: ['sh1-x'] });
  });
});

describe('pc_off', () => {
  const plan = [item('soon', min(10)), item('edge', min(30)), item('later', min(31))];
  it('PC가 켜져 있으면 앞으로 30분 안의 알림만 뺀다', () => {
    const d = diff(plan, { mode: 'pc_off', pcOnline: true });
    expect(d.toSchedule.map((w) => w.taskGid)).toEqual(['later']);
  });
  it('이미 예약된 30분 안 알림은 취소된다', () => {
    const all = diff(plan, { mode: 'pc_off', pcOnline: false });
    const existing = all.toSchedule.map((w) => ({ id: w.id, atMs: w.atMs, sig: w.sig }));
    const d = diff(plan, { mode: 'pc_off', pcOnline: true, existing });
    expect(d.toCancel).toHaveLength(2);
    expect(d.toSchedule).toEqual([]);
  });
  it('PC가 꺼지면 복원', () => {
    const d = diff(plan, { mode: 'pc_off', pcOnline: false });
    expect(d.toSchedule.map((w) => w.taskGid)).toEqual(['soon', 'edge', 'later']);
  });
  it('all 모드는 PC가 켜져 있어도 전부', () => {
    expect(diff(plan, { mode: 'all', pcOnline: true }).toSchedule).toHaveLength(3);
  });
  it('pcOnline: 30분 이내 접속만', () => {
    expect(pcOnline(min(-30), NOW)).toBe(true);
    expect(pcOnline(min(-31), NOW)).toBe(false);
    expect(pcOnline(null, NOW)).toBe(false);
  });
});

describe('확인·미룸 건너뛰기', () => {
  const rows = [
    rec('al1', 'alert', { task_id: 'a', state: 'done', intended_utc: '2026-12-17T01:00:00Z' }),
    rec('al2', 'alert', { task_id: 'b', state: 'snoozed', snooze_until_utc: '2026-12-17T03:00:00.0000000Z', title: '업무 b', detail: 'd' }),
  ];
  it('확인한 시각의 항목과 미룸 끝 전의 항목을 건너뛴다', () => {
    const plan = [item('a', new Date('2026-12-17T01:00:00Z')), item('a', new Date('2026-12-17T05:00:00Z')), item('b', new Date('2026-12-17T02:00:00Z')), item('b', new Date('2026-12-17T04:00:00Z'))];
    const got = desiredNotifications({ plan, existing: [], now: NOW, mode: 'all', suppressions: suppressionsFrom(rows) });
    expect(got.map((w) => [w.taskGid, new Date(w.atMs).toISOString()])).toEqual([
      ['b', '2026-12-17T04:00:00.000Z'],
      ['a', '2026-12-17T05:00:00.000Z'],
    ]);
  });
  it('미룬 알림은 미룸 끝에 한 번 더 울린다', () => {
    const s = snoozeItems(rows, NOW);
    expect(s).toHaveLength(1);
    expect(s[0].at.toISOString()).toBe('2026-12-17T03:00:00.000Z');
    expect(snoozeItems(rows, new Date('2026-12-17T04:00:00Z'))).toEqual([]);
    const got = desiredNotifications({ plan: s, existing: [], now: NOW, mode: 'all', suppressions: suppressionsFrom(rows) });
    expect(got).toHaveLength(1);
  });
});

describe('알림 응답 → 행동', () => {
  const data = { sh: 1, taskGid: 'T1' };
  it('mapResponse', () => {
    expect(mapResponse(ACTION_CONFIRM, data)).toEqual({ type: 'confirm', taskGid: 'T1' });
    expect(mapResponse(ACTION_SNOOZE, data)).toEqual({ type: 'snooze', taskGid: 'T1' });
    expect(mapResponse(ACTION_COMPLETE, data)).toEqual({ type: 'complete', taskGid: 'T1' });
    expect(mapResponse(ACTION_DEFAULT, data)).toEqual({ type: 'open', taskGid: 'T1' });
    expect(mapResponse('x', data)).toEqual({ type: 'ignore' });
    expect(mapResponse(ACTION_CONFIRM, { taskGid: 'T1' })).toEqual({ type: 'ignore' }); // 우리 알림이 아님
    expect(mapResponse(ACTION_CONFIRM, undefined)).toEqual({ type: 'ignore' });
  });
  const makeCore = (rows: DataRecord[]) => {
    const core = {
      records: () => new Map(rows.map((r) => [r.gid, r])),
      completeTask: jest.fn(async () => true),
      snoozeAlert: jest.fn(async () => 2),
      confirmAlert: jest.fn(async () => 1),
    };
    return core satisfies ActionCore;
  };
  const alerts = [
    rec('old', 'alert', { task_id: 'T1', state: 'done', intended_utc: '2026-12-16T00:00:00Z' }),
    rec('mid', 'alert', { task_id: 'T1', state: 'seen', intended_utc: '2026-12-17T00:00:00Z' }),
    rec('new', 'alert', { task_id: 'T1', state: 'new', intended_utc: '2026-12-18T00:00:00Z' }),
    rec('other', 'alert', { task_id: 'T2', state: 'new', intended_utc: '2026-12-19T00:00:00Z' }),
  ];
  it('열린 알림 행을 찾는다', () => {
    expect(openAlertGid(alerts, 'T1')).toBe('new');
    expect(openAlertGid(alerts, 'none')).toBeNull();
  });
  it('확인 → confirmAlert(알림 gid)', async () => {
    const core = makeCore(alerts);
    expect(await runAction(core, { type: 'confirm', taskGid: 'T1' })).toBe(true);
    expect(core.confirmAlert).toHaveBeenCalledWith('new');
  });
  it('미루기 → snoozeAlert(gid, 60)', async () => {
    const core = makeCore(alerts);
    await runAction(core, { type: 'snooze', taskGid: 'T1' });
    expect(core.snoozeAlert).toHaveBeenCalledWith('new', 60);
  });
  it('완료 → 알림 행이 없어도 업무 gid로 completeTask', async () => {
    const core = makeCore([]);
    await runAction(core, { type: 'complete', taskGid: 'T9' });
    expect(core.completeTask).toHaveBeenCalledWith('T9');
  });
  it('열린 알림이 없으면 확인·미루기는 아무것도 하지 않는다', async () => {
    const core = makeCore([]);
    expect(await runAction(core, { type: 'confirm', taskGid: 'T1' })).toBe(false);
    expect(await runAction(core, { type: 'snooze', taskGid: 'T1' })).toBe(false);
    expect(core.confirmAlert).not.toHaveBeenCalled();
    expect(core.snoozeAlert).not.toHaveBeenCalled();
  });
  it('데이터 계층 예외는 삼킨다', async () => {
    const core = makeCore(alerts);
    core.confirmAlert.mockRejectedValueOnce(new Error('x'));
    expect(await runAction(core, { type: 'confirm', taskGid: 'T1' })).toBe(false);
  });
});
