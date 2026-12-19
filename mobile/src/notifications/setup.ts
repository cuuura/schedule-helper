import * as Notifications from 'expo-notifications';
import { useRouter } from 'expo-router';
import { useEffect, useRef } from 'react';
import { AppState } from 'react-native';
import { useCore } from '../data';
import { mapResponse, runAction } from './actions';
import { registerBackgroundTask } from './background';
import { subscribeNotifyMode } from './mode';
import { configureNotifications, reschedule } from './scheduler';

const handled = new Set<string>();

/** 앱 시작에서 한 번(루트 레이아웃): 채널·버튼·핸들러, 응답 처리, 동기화 뒤 재예약, 백그라운드 작업 등록. */
export function useNotificationsSetup(): void {
  const core = useCore();
  const router = useRouter();
  const routerRef = useRef(router);
  routerRef.current = router;

  useEffect(() => {
    void configureNotifications().catch(() => undefined);
    void registerBackgroundTask();
  }, []);

  useEffect(() => {
    if (!core) return undefined;
    const respond = async (response: Notifications.NotificationResponse) => {
      const key = `${response.notification.request.identifier}|${response.actionIdentifier}|${response.notification.date}`;
      if (handled.has(key)) return;
      handled.add(key);
      const action = mapResponse(response.actionIdentifier, response.notification.request.content.data);
      if (action.type === 'open') routerRef.current.push({ pathname: '/task/[gid]', params: { gid: action.taskGid } });
      else await runAction(core, action);
      if (action.type !== 'ignore') Notifications.clearLastNotificationResponse();
    };
    const sub = Notifications.addNotificationResponseReceivedListener((r) => void respond(r));
    // 앱이 꺼져 있다가 알림 버튼·본문으로 시작된 경우
    void Notifications.getLastNotificationResponseAsync().then((r) => r && respond(r));

    let timer: ReturnType<typeof setTimeout> | null = null;
    const later = () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => void reschedule(core).catch(() => undefined), 1500);
    };
    const unsubCore = core.subscribe(later); // 동기화·행동으로 데이터가 바뀔 때마다
    const unsubMode = subscribeNotifyMode(later);
    const app = AppState.addEventListener('change', (s) => s === 'active' && later());
    later();
    return () => {
      sub.remove();
      unsubCore();
      unsubMode();
      app.remove();
      if (timer) clearTimeout(timer);
    };
  }, [core]);

}
