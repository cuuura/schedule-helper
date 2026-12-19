/** 미루기 선택지(분). '내일 아침 9시'는 지금부터 내일 09:00(현지)까지의 분 수. */
export interface SnoozeChoice {
  key: string;
  label: string;
  minutes: number;
}

export function minutesUntilTomorrow9(now: Date): number {
  const target = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, 9, 0, 0, 0);
  return Math.max(1, Math.round((target.getTime() - now.getTime()) / 60000));
}

export function snoozeChoices(now: Date): SnoozeChoice[] {
  return [
    { key: '1h', label: '1시간', minutes: 60 },
    { key: '3h', label: '3시간', minutes: 180 },
    { key: 'tomorrow', label: '내일 아침 9시', minutes: minutesUntilTomorrow9(now) },
  ];
}
