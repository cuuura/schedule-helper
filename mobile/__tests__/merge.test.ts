import { applyBundle, mergeChange } from '../src/data/merge';
import type { Bundle, Change, DataRecord } from '../src/data/types';
import { fixture, TASK_A, TASK_B } from './helpers';

const up = (hlc: string, fields: Record<string, any>, gid = 'g1'): Change => ({ seq: 1, gid, entity: 'task', op: 'upsert', fields, hlc });
const del = (hlc: string, gid = 'g1'): Change => ({ seq: 2, gid, entity: 'task', op: 'delete', fields: {}, hlc });

describe('mergeChange', () => {
  it('새 기록을 만들고 필드마다 시각을 적는다', () => {
    const { record, outcome } = mergeChange(undefined, up('0000000000002-0000-a', { x: 1, y: 2 }));
    expect(outcome).toBe('applied');
    expect(record).toMatchObject({ fields: { x: 1, y: 2 }, clocks: { x: '0000000000002-0000-a', y: '0000000000002-0000-a' }, deleted: false });
  });

  it('필드별 LWW: 더 새 시각만 이기고 다른 필드는 그대로', () => {
    const base = mergeChange(undefined, up('0000000000005-0000-a', { x: 'new', y: 'keep' })).record!;
    const older = mergeChange(base, up('0000000000003-0000-b', { x: 'old', z: 'added' }));
    expect(older.outcome).toBe('applied');
    expect(older.record!.fields).toEqual({ x: 'new', y: 'keep', z: 'added' });
    expect(older.record!.clocks.x).toBe('0000000000005-0000-a');
    const newer = mergeChange(older.record, up('0000000000009-0000-b', { x: 'newest' }));
    expect(newer.record!.fields.x).toBe('newest');
  });

  it('같은 시각 문자열이나 더 오래된 것만 있으면 skipped(기록 변화 없음)', () => {
    const base = mergeChange(undefined, up('0000000000005-0000-a', { x: 1 })).record!;
    expect(mergeChange(base, up('0000000000005-0000-a', { x: 2 }))).toEqual({ record: undefined, outcome: 'skipped' });
    expect(mergeChange(base, up('0000000000004-0009-a', { x: 2 })).outcome).toBe('skipped');
  });

  it('기기 ID는 시각이 같을 때 문자열 순서로 승부를 낸다', () => {
    const base = mergeChange(undefined, up('0000000000005-0000-a', { x: 'a' })).record!;
    expect(mergeChange(base, up('0000000000005-0000-b', { x: 'b' })).record!.fields.x).toBe('b');
  });

  it('삭제는 시각과 관계없이 이긴다', () => {
    const live = mergeChange(undefined, up('0000000000009-0000-a', { x: 1 })).record!;
    const gone = mergeChange(live, del('0000000000001-0000-b')); // 더 오래된 삭제도 이김
    expect(gone.outcome).toBe('applied');
    expect(gone.record).toMatchObject({ deleted: true, fields: {} });
  });

  it('지워진 기록에 오는 수정은 conflicts이고 되살리지 못한다', () => {
    const tomb = mergeChange(undefined, del('0000000000001-0000-b')).record!;
    expect(tomb.deleted).toBe(true);
    expect(mergeChange(tomb, up('0000000000099-0000-a', { x: 1 }))).toEqual({ record: undefined, outcome: 'conflicts' });
    expect(mergeChange(tomb, del('0000000000002-0000-b')).outcome).toBe('skipped');
  });

  it('입력 기록을 바꾸지 않는다', () => {
    const base = mergeChange(undefined, up('0000000000005-0000-a', { x: 1 })).record!;
    const copy = JSON.parse(JSON.stringify(base));
    mergeChange(base, up('0000000000009-0000-a', { x: 2 }));
    expect(base).toEqual(copy);
  });
});

describe('applyBundle', () => {
  it('changes_reply를 적용하면 PC가 보낸 업무·알림·알림 예정 기록이 생긴다', () => {
    const reply = fixture('changes_reply.json');
    const bundle: Bundle = reply.bundles[0];
    const result = applyBundle(new Map(), bundle, '0000000000000000000000000000000b');
    expect(result).toMatchObject({ applied: 4, skipped: 0, conflicts: 0 });
    const byGid = new Map(result.records.map((r) => [r.gid, r]));
    expect(byGid.get(TASK_A)!.fields['tasks.title']).toBe('보고서 제출');
    expect(byGid.get(TASK_A)!.fields['task_plan.due_time']).toBe('17:00');
    expect(byGid.get(TASK_B)!.fields['task_deadlines.due_date']).toBe('2026-12-18');
    expect(byGid.get('00000000000000000000000000000007')!.entity).toBe('alert');
    expect([...byGid.values()].filter((r) => r.entity === 'alert_plan')).toHaveLength(1);
    expect(result.maxHlc).toBe('1797382800005-0002-0000000000000000000000000000000a');
  });

  it('같은 묶음을 다시 적용해도 결과가 같다(멱등)', () => {
    const bundle: Bundle = fixture('bundle.json');
    const once = applyBundle(new Map(), bundle, 'x');
    const map = new Map(once.records.map((r) => [r.gid, r] as [string, DataRecord]));
    const twice = applyBundle(map, bundle, 'x');
    expect(twice.records).toHaveLength(0);
    expect(twice.skipped).toBe(4);
  });

  it('자기 기기가 만든 묶음은 무시한다', () => {
    const bundle: Bundle = fixture('bundle.json');
    const result = applyBundle(new Map(), bundle, bundle.device);
    expect(result).toMatchObject({ records: [], applied: 0, skipped: 0, conflicts: 0 });
  });

  it('한 묶음 안에서 수정 뒤 삭제가 오면 삭제가 남는다', () => {
    const bundle: Bundle = { format: 1, device: 'pc', generation: 'g', changes: [{ ...del('0000000000001-0000-pc'), seq: 1 }, { ...up('0000000000009-0000-pc', { x: 1 }), seq: 2 }] };
    const result = applyBundle(new Map(), bundle, 'me');
    expect(result.records).toHaveLength(1);
    expect(result.records[0].deleted).toBe(true);
    expect(result.conflicts).toBe(1);
  });
});
