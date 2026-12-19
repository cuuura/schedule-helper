/** 날짜·시각 도우미(순수). 마감일(YYYY-MM-DD)과 시각(HH:MM)은 PC와 같은 현지 시각, 나머지는 UTC 문자열이다. */

const pad = (n: number, width = 2) => String(n).padStart(width, '0');

export function localDate(now: Date): string {
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** 'YYYY-MM-DD'에 일수를 더한다(현지 달력 기준, 서머타임 영향 없음). */
export function addDays(date: string, days: number): string {
  const [y, m, d] = date.split('-').map(Number);
  const moved = new Date(Date.UTC(y, m - 1, d + days));
  return `${moved.getUTCFullYear()}-${pad(moved.getUTCMonth() + 1)}-${pad(moved.getUTCDate())}`;
}

export function daysInMonth(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

/** 마감 시각(현지). 시각이 없으면 null. */
export function dueMoment(date: string, time: string | null): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  const t = time ? /^(\d{1,2}):(\d{2})/.exec(time) : null;
  if (!m || !t) return null;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(t[1]), Number(t[2]), 0, 0);
}

/** PC가 쓰는 UTC 글자('…00.1230000Z', '…+00:00', 'Z' 모두)를 Date로. 읽을 수 없으면 null. */
export function parseUtc(value: unknown): Date | null {
  if (typeof value !== 'string' || !value) return null;
  const m = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})$/.exec(value);
  if (!m) return null;
  const ms = (m[2] ?? '').slice(0, 3).padEnd(3, '0');
  const time = Date.parse(`${m[1]}.${ms}${m[3]}`);
  return Number.isNaN(time) ? null : new Date(time);
}

/** 휴대폰이 쓰는 completed_at: PC의 `datetime.isoformat(timespec="microseconds")`와 같은 모양. */
export function completedStamp(now: Date): string {
  return now.toISOString().replace(/\.(\d{3})Z$/, '.$1000+00:00');
}

/** 알림함 시각: PC alert_inbox.stamp와 같은 모양(소수 7자리 + Z). 문자열 비교가 시간순이다. */
export function alertStamp(at: Date): string {
  return at.toISOString().replace(/\.(\d{3})Z$/, '.$10000Z');
}
