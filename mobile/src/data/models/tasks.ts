/**
 * 업무 읽기 모델(순수 함수). 필드 이름은 PC 내보내기 그대로다(`표.열`).
 *  - 완료: `tasks.completed_at`이 null이 아니면 완료(PC도 같다). 상태 열 `task_board.state`는 '할 일' / '하는 중' / '기다리는 중'만
 *    가지며 '완료'라는 값은 없다. 휴대폰이 완료하면 completed_at만 쓰고, 기다리는 중이던 업무는 PC의 close_waiting처럼 보드 행도 되돌린다.
 *  - 분류: `work_category_tasks.category_id`(분류 gid) → `category` 기록의 name·color. 없으면 `task_board.category`(이름 글자).
 */
import type { DataRecord, Json, RecordMap } from '../types';
import { addDays, daysInMonth, dueMoment, localDate } from './dates';

export type TaskStatus = '할 일' | '하는 중' | '기다리는 중' | '완료';

export interface TaskItem {
  gid: string;
  title: string;
  dueDate: string | null; // YYYY-MM-DD
  dueTime: string | null; // HH:MM
  completedAt: string | null;
  completed: boolean;
  status: TaskStatus;
  priority: number; // 0~2
  categoryGid: string | null;
  categoryName: string | null;
  categoryColor: string | null;
  archived: boolean;
  recheckDate: string | null;
}

export interface TaskDetail extends TaskItem {
  createdAt: string | null;
  memo: string | null;
  importance: number | null;
  links: string[];
  completionCheck: string | null;
  condition: string | null;
  leadDays: number | null;
  /** 이 업무의 알림함 행 gid(최근 것 먼저). */
  alertGids: string[];
  fields: Readonly<Record<string, Json>>;
}

const str = (v: Json | undefined): string | null => (typeof v === 'string' && v !== '' ? v : null);
const num = (v: Json | undefined): number | null => (typeof v === 'number' ? v : null);

export function isLiveTask(rec: DataRecord | undefined): rec is DataRecord {
  return !!rec && !rec.deleted && rec.entity === 'task';
}

function isArchived(rec: DataRecord): boolean {
  return rec.fields['task_archive.@row'] === true;
}

export function taskItem(records: RecordMap, rec: DataRecord): TaskItem {
  const f = rec.fields;
  const completedAt = str(f['tasks.completed_at']);
  const boardState = str(f['task_board.state']);
  const categoryGid = str(f['work_category_tasks.category_id']);
  const category = categoryGid ? records.get(categoryGid) : undefined;
  const live = category && !category.deleted ? category : undefined;
  return {
    gid: rec.gid,
    title: str(f['tasks.title']) ?? '(제목 없음)',
    dueDate: f['task_deadlines.@row'] === false ? null : str(f['task_deadlines.due_date']),
    dueTime: str(f['task_plan.due_time']),
    completedAt,
    completed: completedAt !== null,
    status: completedAt !== null ? '완료' : boardState === '하는 중' || boardState === '기다리는 중' ? boardState : '할 일',
    priority: num(f['task_plan.priority']) ?? 0,
    categoryGid,
    categoryName: str(live?.fields.name) ?? str(f['task_board.category']),
    categoryColor: str(live?.fields.color),
    archived: isArchived(rec),
    recheckDate: str(f['task_board.recheck_date']),
  };
}

export function allTasks(records: RecordMap, opts: { includeArchived?: boolean } = {}): TaskItem[] {
  const out: TaskItem[] = [];
  for (const rec of records.values()) {
    if (!isLiveTask(rec) || rec.fields['tasks.title'] === undefined) continue;
    const item = taskItem(records, rec);
    if (item.archived && !opts.includeArchived) continue;
    out.push(item);
  }
  return out;
}

const byTime = (a: TaskItem, b: TaskItem) =>
  (a.dueTime ?? '99:99').localeCompare(b.dueTime ?? '99:99') || b.priority - a.priority || a.title.localeCompare(b.title, 'ko');

export interface TodayView {
  date: string;
  /** 마감이 지난 미완료(날짜만 있으면 어제까지, 시각이 있으면 그 시각이 지난 것). 오래된 것 먼저. */
  overdue: TaskItem[];
  /** 오늘 마감(아직 지나지 않은 것). */
  today: TaskItem[];
  /** 내일부터 7일. 업무가 있는 날만. */
  upcoming: { date: string; tasks: TaskItem[] }[];
  /** 마감일 없는 미완료. */
  undated: TaskItem[];
}

export const UPCOMING_DAYS = 7;

export function todayView(records: RecordMap, now: Date): TodayView {
  const date = localDate(now);
  const last = addDays(date, UPCOMING_DAYS);
  const view: TodayView = { date, overdue: [], today: [], upcoming: [], undated: [] };
  const days = new Map<string, TaskItem[]>();
  for (const task of allTasks(records)) {
    if (task.completed) continue;
    if (!task.dueDate) {
      view.undated.push(task);
      continue;
    }
    const moment = dueMoment(task.dueDate, task.dueTime);
    if (task.dueDate < date || (task.dueDate === date && moment !== null && moment.getTime() < now.getTime())) view.overdue.push(task);
    else if (task.dueDate === date) view.today.push(task);
    else if (task.dueDate <= last) days.set(task.dueDate, [...(days.get(task.dueDate) ?? []), task]);
  }
  view.overdue.sort((a, b) => (a.dueDate! + (a.dueTime ?? '')).localeCompare(b.dueDate! + (b.dueTime ?? '')) || byTime(a, b));
  view.today.sort(byTime);
  view.undated.sort((a, b) => b.priority - a.priority || a.title.localeCompare(b.title, 'ko'));
  view.upcoming = [...days.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([d, tasks]) => ({ date: d, tasks: tasks.sort(byTime) }));
  return view;
}

export interface MonthDay {
  date: string;
  tasks: TaskItem[]; // 완료 포함, 시각순
  open: number;
  done: number;
}

export interface MonthView {
  year: number;
  month: number; // 1~12
  firstWeekday: number; // 1일의 요일(0=일)
  days: MonthDay[];
}

export function monthView(records: RecordMap, year: number, month: number): MonthView {
  const count = daysInMonth(year, month);
  const prefix = `${year}-${String(month).padStart(2, '0')}-`;
  const days: MonthDay[] = Array.from({ length: count }, (_, i) => ({ date: prefix + String(i + 1).padStart(2, '0'), tasks: [], open: 0, done: 0 }));
  for (const task of allTasks(records)) {
    if (!task.dueDate?.startsWith(prefix)) continue;
    const day = days[Number(task.dueDate.slice(8, 10)) - 1];
    if (!day) continue;
    day.tasks.push(task);
    if (task.completed) day.done += 1;
    else day.open += 1;
  }
  for (const day of days) day.tasks.sort(byTime);
  return { year, month, firstWeekday: new Date(Date.UTC(year, month - 1, 1)).getUTCDay(), days };
}

function parseLinks(value: Json | undefined): string[] {
  if (typeof value !== 'string') return [];
  try {
    const parsed: unknown = JSON.parse(value);
    const urls = (Array.isArray(parsed) ? parsed : []).map((x) => (typeof x === 'string' ? x : (x as { url?: unknown } | null)?.url));
    return urls.filter((u): u is string => typeof u === 'string' && u !== '');
  } catch {
    return [];
  }
}

export function taskDetail(records: RecordMap, gid: string): TaskDetail | null {
  const rec = records.get(gid);
  if (!isLiveTask(rec)) return null;
  const f = rec.fields;
  const alertGids = [...records.values()]
    .filter((r) => r.entity === 'alert' && !r.deleted && r.fields.task_id === gid)
    .sort((a, b) => String(b.fields.intended_utc ?? '').localeCompare(String(a.fields.intended_utc ?? '')))
    .map((r) => r.gid);
  return {
    ...taskItem(records, rec),
    createdAt: str(f['tasks.created_at']),
    memo: f['task_memo.@row'] === false ? null : str(f['task_memo.memo']),
    importance: f['task_importance.@row'] === false ? null : num(f['task_importance.level']),
    links: f['task_links.@row'] === false ? [] : parseLinks(f['task_links.links']),
    completionCheck: str(f['task_plan.completion_check']),
    condition: str(f['task_plan.condition']),
    leadDays: num(f['task_plan.lead_days']),
    alertGids,
    fields: f,
  };
}
