/** 화면에 쓰는 한국어 날짜·시각 글자(순수 함수). 날짜는 'YYYY-MM-DD', 시각은 현지 시간. */
import { addDays, dueMoment, localDate } from '@/data';
import type { TaskItem } from '@/data';

export const WEEKDAYS = ['일', '월', '화', '수', '목', '금', '토'] as const;

const parts = (date: string) => date.split('-').map(Number) as [number, number, number];

export function weekdayOf(date: string): number {
  const [y, m, d] = parts(date);
  return new Date(Date.UTC(y, m - 1, d)).getUTCDay();
}

/** 12월 19일 토요일 */
export function longDate(date: string): string {
  const [, m, d] = parts(date);
  return `${m}월 ${d}일 ${WEEKDAYS[weekdayOf(date)]}요일`;
}

/** 12월 19일(토) */
export function shortDate(date: string): string {
  const [, m, d] = parts(date);
  return `${m}월 ${d}일(${WEEKDAYS[weekdayOf(date)]})`;
}

/** 방금 / 3분 전 / 2시간 전 / 4일 전 */
export function agoLabel(from: Date, now: Date): string {
  const minutes = Math.max(0, Math.floor((now.getTime() - from.getTime()) / 60000));
  if (minutes < 1) return '방금';
  if (minutes < 60) return `${minutes}분 전`;
  if (minutes < 60 * 24) return `${Math.floor(minutes / 60)}시간 전`;
  return `${Math.floor(minutes / 1440)}일 전`;
}

/** '3분 전에 맞춤' / '방금 맞춤' */
export function syncedLabel(from: Date, now: Date): string {
  const ago = agoLabel(from, now);
  return ago === '방금' ? '방금 맞춤' : `${ago}에 맞춤`;
}

export function hhmm(at: Date): string {
  return `${String(at.getHours()).padStart(2, '0')}:${String(at.getMinutes()).padStart(2, '0')}`;
}

/** 오늘 15:00 / 어제 16:00 / 12월 17일(목) 09:00 */
export function dayTime(at: Date, now: Date): string {
  const day = localDate(at);
  const today = localDate(now);
  const prefix = day === today ? '오늘' : day === addDays(today, -1) ? '어제' : day === addDays(today, 1) ? '내일' : shortDate(day);
  return `${prefix} ${hhmm(at)}`;
}

export type DueState = 'overdue' | 'today' | null;

export function dueState(task: TaskItem, now: Date): DueState {
  if (task.completed || !task.dueDate) return null;
  const today = localDate(now);
  if (task.dueDate < today) return 'overdue';
  const moment = dueMoment(task.dueDate, task.dueTime);
  if (moment && moment.getTime() < now.getTime()) return 'overdue';
  return task.dueDate === today ? 'today' : null;
}

/** 오늘/어제/내일/12월 17일(목) */
export function dayName(date: string, now: Date): string {
  const today = localDate(now);
  return date === today ? '오늘' : date === addDays(today, -1) ? '어제' : date === addDays(today, 1) ? '내일' : shortDate(date);
}

/** 오늘 17:00 마감 · 2시간 남음 */
export function dueSentence(task: TaskItem, now: Date): string {
  if (!task.dueDate) return '마감일 없음';
  const day = dayName(task.dueDate, now);
  const moment = dueMoment(task.dueDate, task.dueTime);
  if (!moment || !task.dueTime) return `${day} 마감`;
  const minutes = Math.round((moment.getTime() - now.getTime()) / 60000);
  const abs = Math.abs(minutes);
  const span = abs >= 1440 ? `${Math.floor(abs / 1440)}일` : abs >= 60 ? `${Math.floor(abs / 60)}시간` : `${abs}분`;
  return `${day} ${task.dueTime} 마감 · ${span} ${minutes >= 0 ? '남음' : '지남'}`;
}

/** 교무 · 17:00까지 */
export function taskSubline(task: TaskItem): string {
  const time = task.dueTime ? `${task.dueTime}까지` : '시간 없음';
  return [task.categoryName, time].filter(Boolean).join(' · ');
}

// 고정 날짜 공휴일(양력). 음력 기반(설·추석·부처님오신날)과 대체공휴일은 자료가 없어 넣지 않았다.
const FIXED_HOLIDAYS = new Set(['01-01', '03-01', '05-05', '06-06', '08-15', '10-03', '10-09', '12-25']);
export const isHoliday = (date: string) => FIXED_HOLIDAYS.has(date.slice(5));
