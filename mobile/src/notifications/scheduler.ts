/** expo-notifications와 맞물리는 부분: 채널·버튼·예약 반영·권한. 계산은 plan.ts. */
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';
import { getCore } from '../data';
import type { Core } from '../data';
import { ACTION_COMPLETE, ACTION_CONFIRM, ACTION_SNOOZE, CATEGORY_ID } from './actions';
import { getNotifyMode } from './mode';
import {
  CHANNEL_GENERAL,
  CHANNEL_URGENT,
  computeSchedule,
  isOurId,
  pcOnline,
  snoozeItems,
  suppressionsFrom,
  type Existing,
  type Wanted,
} from './plan';

let lastPcSeen: Date | null = null;
let lastPcCheck = 0;

/** 포그라운드 표시 판단용(네트워크 없이). 마지막으로 확인한 PC 접속 시각. */
export function cachedPcOnline(now = new Date()): boolean {
  return pcOnline(lastPcSeen, now);
}

let configured = false;
export async function configureNotifications(): Promise<void> {
  if (configured) return;
  configured = true;
  Notifications.setNotificationHandler({
    handleNotification: async (notification) => {
      const mode = getNotifyMode();
      const quiet = mode === 'off' || (mode === 'pc_off' && cachedPcOnline());
      const urgent = notification.request.content.data?.urgent === true;
      return {
        shouldShowBanner: !quiet,
        shouldShowList: !quiet,
        shouldPlaySound: !quiet,
        shouldSetBadge: false,
        priority: urgent ? Notifications.AndroidNotificationPriority.HIGH : Notifications.AndroidNotificationPriority.DEFAULT,
      };
    },
  });
  if (Platform.OS === 'android') {
    await Notifications.setNotificationChannelAsync(CHANNEL_URGENT, {
      name: '마감 알림',
      importance: Notifications.AndroidImportance.HIGH,
      vibrationPattern: [0, 250, 250, 250],
    });
    await Notifications.setNotificationChannelAsync(CHANNEL_GENERAL, {
      name: '일반 알림',
      importance: Notifications.AndroidImportance.DEFAULT,
    });
  }
  await Notifications.setNotificationCategoryAsync(CATEGORY_ID, [
    { identifier: ACTION_CONFIRM, buttonTitle: '확인', options: { opensAppToForeground: false } },
    { identifier: ACTION_SNOOZE, buttonTitle: '1시간 미루기', options: { opensAppToForeground: false } },
    { identifier: ACTION_COMPLETE, buttonTitle: '완료', options: { opensAppToForeground: false } },
  ]);
}

async function scheduledOurs(): Promise<Existing[]> {
  const all = await Notifications.getAllScheduledNotificationsAsync();
  const out: Existing[] = [];
  for (const r of all) {
    if (!isOurId(r.identifier)) continue;
    const data = (r.content.data ?? {}) as Record<string, unknown>;
    out.push({ id: r.identifier, atMs: typeof data.atMs === 'number' ? data.atMs : 0, sig: typeof data.sig === 'string' ? data.sig : '' });
  }
  return out;
}

async function schedule(w: Wanted): Promise<void> {
  await Notifications.scheduleNotificationAsync({
    identifier: w.id,
    content: {
      title: w.title,
      body: w.body,
      data: { sh: 1, taskGid: w.taskGid, atMs: w.atMs, sig: w.sig, urgent: w.urgent, kind: w.kind },
      categoryIdentifier: CATEGORY_ID,
      sound: true,
    },
    trigger: { type: Notifications.SchedulableTriggerInputTypes.DATE, date: new Date(w.atMs), channelId: w.urgent ? CHANNEL_URGENT : CHANNEL_GENERAL },
  });
}

export interface RescheduleResult {
  scheduled: number;
  cancelled: number;
  skipped?: 'no-permission' | 'unpaired';
}

let chain: Promise<unknown> = Promise.resolve();

/** 예약을 현재 모드·데이터에 맞춘다. 겹쳐 불러도 한 번에 하나씩 돈다. */
export function reschedule(core?: Core, now: () => Date = () => new Date()): Promise<RescheduleResult> {
  const run = chain.then(() => doReschedule(core, now()));
  chain = run.catch(() => undefined);
  return run;
}

async function doReschedule(coreIn: Core | undefined, now: Date): Promise<RescheduleResult> {
  await configureNotifications();
  const mode = getNotifyMode();
  const existing = await scheduledOurs();
  if (mode === 'off') {
    await Promise.all(existing.map((e) => Notifications.cancelScheduledNotificationAsync(e.id)));
    return { scheduled: 0, cancelled: existing.length };
  }
  const perm = await Notifications.getPermissionsAsync();
  if (!perm.granted) return { scheduled: 0, cancelled: 0, skipped: 'no-permission' };
  const core = coreIn ?? (await getCore());
  if (mode === 'pc_off') {
    // 서버에 닿지 못하면 null → 꺼진 것으로 보고 알린다(알림을 놓치는 쪽이 더 나쁘다).
    lastPcSeen = await core.pcLastSeen();
    lastPcCheck = now.getTime();
  }
  const records = core.records();
  const plan = [...core.alertPlan({ after: now }), ...snoozeItems(records, now)];
  const diff = computeSchedule({
    plan,
    existing,
    now,
    mode,
    pcOnline: pcOnline(lastPcSeen, now),
    suppressions: suppressionsFrom(records),
  });
  await Promise.all(diff.toCancel.map((id) => Notifications.cancelScheduledNotificationAsync(id)));
  for (const w of diff.toSchedule) await schedule(w);
  return { scheduled: diff.toSchedule.length, cancelled: diff.toCancel.length };
}

export function lastPcCheckMs(): number {
  return lastPcCheck;
}

/**
 * 알림 권한 요청. Android 13+는 POST_NOTIFICATIONS 런타임 권한, Android 12+는 정확한 알람(SCHEDULE_EXACT_ALARM; 13+는 USE_EXACT_ALARM 선언으로 자동 허용).
 * 알림 권한이 허용되면 true. 정확한 알람이 거부돼도 알림은 대략적 시각(몇 분 이내)으로 울리므로 true를 돌려준다.
 */
export async function requestNotificationPermission(): Promise<boolean> {
  await configureNotifications();
  let status = await Notifications.getPermissionsAsync();
  if (!status.granted && status.canAskAgain !== false) status = await Notifications.requestPermissionsAsync();
  if (!status.granted) return false;
  if (Platform.OS === 'android') {
    try {
      const exact = await Notifications.getExactAlarmPermissionsAsync();
      if (!exact.granted && exact.canAskAgain) await Notifications.requestExactAlarmPermissionsAsync();
    } catch {
      // 정확한 알람을 못 얻어도 알림 자체는 동작한다.
    }
  }
  void reschedule().catch(() => undefined);
  return true;
}

export async function hasExactAlarm(): Promise<boolean> {
  try {
    return (await Notifications.getExactAlarmPermissionsAsync()).granted;
  } catch {
    return false;
  }
}
