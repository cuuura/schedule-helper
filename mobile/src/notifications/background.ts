/** 15분 주기 백그라운드 작업: 동기화 → 재예약(pc_off 창 갱신 포함). 모듈이 import될 때 작업을 정의해야 한다. */
import * as BackgroundTask from 'expo-background-task';
import * as TaskManager from 'expo-task-manager';
import { getCore } from '../data';
import { reschedule } from './scheduler';

export const BACKGROUND_TASK = 'schedulehelper-notifications';

if (!TaskManager.isTaskDefined(BACKGROUND_TASK)) {
  TaskManager.defineTask(BACKGROUND_TASK, async () => {
    try {
      const core = await getCore();
      await core.syncNow();
      await reschedule(core);
      return BackgroundTask.BackgroundTaskResult.Success;
    } catch {
      return BackgroundTask.BackgroundTaskResult.Failed;
    }
  });
}

export async function registerBackgroundTask(): Promise<void> {
  try {
    if ((await BackgroundTask.getStatusAsync()) === BackgroundTask.BackgroundTaskStatus.Restricted) return;
    if (await TaskManager.isTaskRegisteredAsync(BACKGROUND_TASK)) return;
    await BackgroundTask.registerTaskAsync(BACKGROUND_TASK, { minimumInterval: 15 });
  } catch {
    // 개발 빌드가 아닌 환경 등에서 등록이 안 되어도 앱은 계속 동작한다.
  }
}
