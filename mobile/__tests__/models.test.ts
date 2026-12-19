import { applyBundle } from '../src/data/merge';
import { alertPlan, alertsInbox } from '../src/data/models/alerts';
import { monthView, taskDetail, todayView } from '../src/data/models/tasks';
import type { DataRecord, RecordMap } from '../src/data/types';
import { ALERT, fixture, TASK_A, TASK_B } from './helpers';

function load(extra: DataRecord[] = []): Map<string, DataRecord> {
  const map = new Map<string, DataRecord>();
  for (const r of applyBundle(map, fixture('bundle.json'), 'me').records) map.set(r.gid, r);
  for (const r of extra) map.set(r.gid, r);
  return map;
}
const rec = (gid: string, entity: string, fields: Record<string, any>): DataRecord => ({ gid, entity, fields, clocks: {}, deleted: false });
const local = (y: number, m: number, d: number, h = 9, min = 0) => new Date(y, m - 1, d, h, min);
const titles = (items: { title: string }[]) => items.map((t) => t.title);

describe('todayView', () => {
  const records = load();
  it('마감 전: 오늘 + 다가오는 7일', () => {
    const v = todayView(records, local(2026, 12, 17, 9));
    expect(v.date).toBe('2026-12-17');
    expect(titles(v.today)).toEqual(['보고서 제출']);
    expect(v.overdue).toEqual([]);
    expect(v.upcoming.map((d) => [d.date, titles(d.tasks)])).toEqual([['2026-12-18', ['자료 정리']]]);
  });
  it('시각이 지난 오늘 업무와 어제까지의 날짜 업무는 지연', () => {
    expect(titles(todayView(records, local(2026, 12, 17, 18)).overdue)).toEqual(['보고서 제출']);
    const v = todayView(records, local(2026, 12, 19, 8));
    expect(titles(v.overdue)).toEqual(['보고서 제출', '자료 정리']);
    expect(v.today).toEqual([]);
  });
  it('시각 없는 마감일은 그날 하루 종일 지연이 아니다', () => {
    const v = todayView(records, local(2026, 12, 18, 23, 30));
    expect(titles(v.today)).toEqual(['자료 정리']);
  });
  it('7일 밖은 제외, 완료·보관은 제외, 마감일 없음은 따로', () => {
    const map = load([
      rec('far', 'task', { 'tasks.title': '먼 일', 'task_deadlines.due_date': '2026-12-30' }),
      rec('arch', 'task', { 'tasks.title': '보관', 'task_deadlines.due_date': '2026-12-17', 'task_archive.@row': true }),
      rec('none', 'task', { 'tasks.title': '기한 없음' }),
      rec(TASK_B, 'task', { ...load().get(TASK_B)!.fields, 'tasks.completed_at': '2026-12-17T01:00:00.000000+00:00' }),
    ]);
    const v = todayView(map, local(2026, 12, 17, 9));
    expect(v.upcoming).toEqual([]);
    expect(titles(v.today)).toEqual(['보고서 제출']);
    expect(titles(v.undated)).toEqual(['기한 없음']);
  });
});

describe('monthView·taskDetail', () => {
  it('12월 달력: 17일, 18일에 업무', () => {
    const m = monthView(load(), 2026, 12);
    expect(m.days).toHaveLength(31);
    expect(m.firstWeekday).toBe(2); // 2026-12-01은 화요일
    expect(m.days[16]).toMatchObject({ date: '2026-12-17', open: 1, done: 0 });
    expect(titles(m.days[17].tasks)).toEqual(['자료 정리']);
    expect(monthView(load(), 2027, 1).days.every((d) => d.tasks.length === 0)).toBe(true);
  });

  it('분류 이름은 category 기록의 gid 참조로 푼다', () => {
    const map = load([rec('cat1', 'category', { name: '학사', color: '#112233' })]);
    const a = map.get(TASK_A)!;
    map.set(TASK_A, { ...a, fields: { ...a.fields, 'work_category_tasks.@row': true, 'work_category_tasks.category_id': 'cat1' } });
    const d = taskDetail(map, TASK_A)!;
    expect(d).toMatchObject({ title: '보고서 제출', categoryName: '학사', categoryColor: '#112233', status: '할 일', dueTime: '17:00', completionCheck: '‘보고서 제출’ 업무를 완료하셨나요?' });
    expect(d.alertGids).toEqual([ALERT]);
    // 분류 기록이 없으면 task_board.category 글자
    const b = map.get(TASK_B)!;
    map.set(TASK_B, { ...b, fields: { ...b.fields, 'task_board.category': '행정' } });
    expect(taskDetail(map, TASK_B)!.categoryName).toBe('행정');
  });

  it('완료는 completed_at, 상태는 task_board.state, 삭제된 업무는 null', () => {
    const map = load();
    const a = map.get(TASK_A)!;
    map.set(TASK_A, { ...a, fields: { ...a.fields, 'task_board.state': '하는 중' } });
    expect(taskDetail(map, TASK_A)!.status).toBe('하는 중');
    map.set(TASK_A, { ...a, fields: { ...a.fields, 'tasks.completed_at': '2026-12-17T01:00:00.000000+00:00' } });
    expect(taskDetail(map, TASK_A)).toMatchObject({ completed: true, status: '완료' });
    map.set(TASK_A, { ...a, fields: {}, deleted: true });
    expect(taskDetail(map, TASK_A)).toBeNull();
    expect(taskDetail(map, 'nope')).toBeNull();
  });
});

describe('alertsInbox', () => {
  const NOW = new Date('2026-12-16T02:00:00Z');
  it('새 알림은 받은 알림, unread=1', () => {
    const inbox = alertsInbox(load(), NOW);
    expect(inbox.received).toHaveLength(1);
    expect(inbox.received[0]).toMatchObject({ gids: [ALERT], taskGid: TASK_A, title: '보고서 제출', kind: '마감 초과', state: 'new', count: 1 });
    expect(inbox.unread).toBe(1);
    expect(inbox.snoozed).toEqual([]);
  });
  it('미룸은 미룬 알림, 시각이 지나면 다시 받은 알림', () => {
    const map = load();
    const alert = map.get(ALERT)!;
    map.set(ALERT, { ...alert, fields: { ...alert.fields, state: 'snoozed', snooze_until_utc: '2026-12-16T03:00:00.0000000Z' } });
    expect(alertsInbox(map, NOW).snoozed).toHaveLength(1);
    expect(alertsInbox(map, NOW).snoozed[0].snoozeUntil!.toISOString()).toBe('2026-12-16T03:00:00.000Z');
    const later = alertsInbox(map, new Date('2026-12-16T03:00:01Z'));
    expect(later.snoozed).toEqual([]);
    expect(later.received).toHaveLength(1);
  });
  it('업무가 완료되면 지난 알림, 같은 업무의 행은 한 줄로 접힌다', () => {
    const map = load([rec('al2', 'alert', { task_id: TASK_A, kind: 'duplicate', title: '보고서 제출', detail: '', intended_utc: '2026-12-16T05:00:00.0000000Z', state: 'seen', source: 'delivered' })]);
    const folded = alertsInbox(map, NOW);
    expect(folded.received).toHaveLength(1);
    expect(folded.received[0]).toMatchObject({ count: 2, state: 'new', kind: '중복 의심' });
    expect(folded.received[0].gids).toEqual(['al2', ALERT]); // 최근 것 먼저
    const a = map.get(TASK_A)!;
    map.set(TASK_A, { ...a, fields: { ...a.fields, 'tasks.completed_at': '2026-12-16T01:30:00.000000+00:00' } });
    const done = alertsInbox(map, NOW);
    expect(done.received).toEqual([]);
    expect(done.done).toHaveLength(1);
    expect(done.done[0].count).toBe(2);
    expect(done.unread).toBe(0);
  });
});

describe('alertPlan', () => {
  it('fixture: 세 항목을 시각순으로', () => {
    const plan = alertPlan(load());
    expect(plan.map((p) => [p.taskGid, p.kind, p.urgent])).toEqual([
      [TASK_A, '마감 시각 도달', true],
      [TASK_B, '내일 마감 · 시각 미명시', false],
      [TASK_B, '오늘 마감 · 시각 미명시', false],
    ]);
  });
  it('PC가 둘이면 합치되 task_id+at_utc+kind가 같은 것은 한 번만', () => {
    const first = [...load().values()].find((r) => r.entity === 'alert_plan')!;
    const second = rec('plan2', 'alert_plan', {
      items: [
        ...(first.fields.items as any[]).slice(0, 1), // 중복
        { task_id: TASK_B, at_utc: '2026-12-17T10:00:00Z', kind: '마감 임박', title: '자료 정리', detail: '', urgent: false },
      ],
    });
    const plan = alertPlan(load([second]));
    expect(plan).toHaveLength(4);
    expect(plan.filter((p) => p.taskGid === TASK_A)).toHaveLength(1);
  });
  it('after 이후만, 완료된 업무는 뺀다', () => {
    const map = load();
    expect(alertPlan(map, { after: new Date('2026-12-17T08:00:00Z') })).toHaveLength(1);
    const a = map.get(TASK_A)!;
    map.set(TASK_A, { ...a, fields: { ...a.fields, 'tasks.completed_at': '2026-12-16T01:30:00.000000+00:00' } });
    expect(alertPlan(map).map((p) => p.taskGid)).toEqual([TASK_B, TASK_B]);
    expect(alertPlan(map, { skipClosedTasks: false })).toHaveLength(3);
  });
});
