/**
 * React 훅 계층. Core가 열리기 전에는 `ready=false`이고 읽기 모델은 빈 값이다.
 * 모든 훅은 데이터가 바뀌면 다시 그려진다(Core.subscribe).
 */
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { AppState } from 'react-native';
import type { Core, SyncStatus } from './core';
import type { AlertPlanOptions } from './models/alerts';
import { getCore, peekCore } from './runtime';

const noop = () => () => undefined;

/** Core를 연다(앱 시작 때 한 번). 열리면 연결된 경우 동기화하고, 앱이 앞으로 올 때마다 다시 동기화한다. */
export function useCore(): Core | null {
  const [core, setCore] = useState<Core | null>(peekCore());
  useEffect(() => {
    let alive = true;
    void getCore().then((c) => alive && setCore(c));
    return () => {
      alive = false;
    };
  }, []);
  return core;
}

/** 한 번만 호출하는 앱 수명 훅: 시작·포그라운드 복귀 때 동기화. 루트 레이아웃에서 부른다. */
export function useAutoSync(): void {
  const core = useCore();
  useEffect(() => {
    if (!core) return undefined;
    void core.syncNow();
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'active') void core.syncNow();
    });
    return () => sub.remove();
  }, [core]);
}

function useVersion(core: Core | null): number {
  return useSyncExternalStore(core ? core.subscribe : noop, core ? core.getVersion : () => 0);
}

/** 읽기 모델 하나를 구독한다. `select`는 Core를 받아 순수 모델을 돌려준다. */
export function useModel<T>(select: (core: Core) => T, fallback: T, deps: readonly unknown[] = []): T {
  const core = useCore();
  const version = useVersion(core);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useMemo(() => (core ? select(core) : fallback), [core, version, ...deps]);
}

const EMPTY_TODAY = { date: '', overdue: [], today: [], upcoming: [], undated: [] };
const EMPTY_INBOX = { received: [], snoozed: [], done: [], unread: 0 };
const EMPTY_STATUS: SyncStatus = { connection: 'unpaired', serverUrl: null, syncing: false, lastSyncUtc: null, error: null, pendingChanges: 0, rejected: [] };

export const useTodayView = () => useModel((c) => c.todayView(), EMPTY_TODAY);
export const useMonthView = (year: number, month: number) =>
  useModel((c) => c.monthView(year, month), { year, month, firstWeekday: 0, days: [] }, [year, month]);
export const useTaskDetail = (gid: string) => useModel((c) => c.taskDetail(gid), null, [gid]);
export const useAlertsInbox = () => useModel((c) => c.alertsInbox(), EMPTY_INBOX);
export const useAlertPlan = (options?: AlertPlanOptions) => useModel((c) => c.alertPlan(options), [], [options?.after?.getTime(), options?.skipClosedTasks]);
export const useSyncStatus = () => useModel((c) => c.syncStatus(), EMPTY_STATUS);

/** 행동 함수 묶음(Core가 열리기 전에는 null). */
export function useActions() {
  const core = useCore();
  return useMemo(
    () =>
      core && {
        completeTask: (gid: string) => core.completeTask(gid),
        snoozeAlert: (gid: string, minutes: number) => core.snoozeAlert(gid, minutes),
        confirmAlert: (gid: string) => core.confirmAlert(gid),
        markAlertSeen: (gid: string) => core.markAlertSeen(gid),
        syncNow: () => core.syncNow(),
        pair: (input: Parameters<Core['pair']>[0], name?: string) => core.pair(input, name),
        disconnect: () => core.disconnect(),
        pcLastSeen: () => core.pcLastSeen(),
      },
    [core],
  );
}

export function useReady(): boolean {
  return useCore() !== null;
}

/** 서버가 알려 주는 PC 마지막 접속 시각을 한 번 가져오는 훅(알림 담당용 예). */
export function usePcLastSeen(): Date | null | undefined {
  const core = useCore();
  const [value, setValue] = useState<Date | null | undefined>(undefined);
  const refresh = useCallback(() => core?.pcLastSeen().then(setValue), [core]);
  useEffect(() => {
    void refresh();
  }, [refresh]);
  return value;
}
