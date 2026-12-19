// STUB — replaced by the notifications module
import { useState } from 'react';

export type NotifyMode = 'all' | 'pc_off' | 'off';

export function useNotifyMode(): [NotifyMode, (m: NotifyMode) => void] {
  return useState<NotifyMode>('all');
}

export async function requestNotificationPermission(): Promise<boolean> {
  return false;
}
