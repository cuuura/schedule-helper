import Storage from 'expo-sqlite/kv-store';
import { useSyncExternalStore } from 'react';
import type { NotifyMode } from './plan';

export type { NotifyMode };
const KEY = 'notify_mode';
const MODES: readonly NotifyMode[] = ['all', 'pc_off', 'off'];

let cached: NotifyMode | null = null;
const listeners = new Set<() => void>();

export function getNotifyMode(): NotifyMode {
  if (cached) return cached;
  let value: string | null = null;
  try {
    value = Storage.getItemSync(KEY);
  } catch {
    value = null;
  }
  cached = (MODES as readonly string[]).includes(value ?? '') ? (value as NotifyMode) : 'all';
  return cached;
}

export function setNotifyMode(mode: NotifyMode): void {
  if (!MODES.includes(mode) || mode === getNotifyMode()) return;
  cached = mode;
  try {
    Storage.setItemSync(KEY, mode);
  } catch {
    // 저장에 실패해도 이번 실행에서는 값이 유지된다.
  }
  listeners.forEach((l) => l());
}

export function subscribeNotifyMode(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** 알림 모드(저장됨, 기본 'all'). */
export function useNotifyMode(): [NotifyMode, (m: NotifyMode) => void] {
  const mode = useSyncExternalStore(subscribeNotifyMode, getNotifyMode, () => 'all' as NotifyMode);
  return [mode, setNotifyMode];
}

/** 시험용. */
export function resetNotifyModeCache(): void {
  cached = null;
}
