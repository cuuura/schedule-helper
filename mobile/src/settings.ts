/**
 * 화면 설정(밝기, 완료한 업무 보이기)의 저장.
 * 저장 위치: expo-sqlite의 `expo-sqlite/kv-store`(앱 안의 작은 key-value 저장소, 새 의존성 없음).
 * 업무 자료용 data 계층의 meta 테이블과는 따로 둔다(연결을 끊거나 다시 연결해도 화면 설정은 남아야 하므로).
 * 저장소를 열 수 없으면(시험 등) 메모리에만 둔다.
 */
import { useSyncExternalStore } from 'react';

export type ThemeMode = 'system' | 'light' | 'dark';

export interface Settings {
  themeMode: ThemeMode;
  showCompleted: boolean;
}

const KEY = 'ui_settings_v1';
export const DEFAULT_SETTINGS: Settings = { themeMode: 'system', showCompleted: true };

interface KV {
  getItemSync(key: string): string | null;
  setItemSync(key: string, value: string): void;
}

let kv: KV | null | undefined;
function store(): KV | null {
  if (kv === undefined) {
    try {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      kv = (require('expo-sqlite/kv-store') as { default: KV }).default;
    } catch {
      kv = null;
    }
  }
  return kv;
}

function parse(raw: string | null): Settings {
  try {
    const v = JSON.parse(raw ?? '{}') as Partial<Settings>;
    return {
      themeMode: v.themeMode === 'light' || v.themeMode === 'dark' ? v.themeMode : 'system',
      showCompleted: typeof v.showCompleted === 'boolean' ? v.showCompleted : true,
    };
  } catch {
    return DEFAULT_SETTINGS;
  }
}

let current: Settings | null = null;
const listeners = new Set<() => void>();

export function getSettings(): Settings {
  if (!current) {
    try {
      current = parse(store()?.getItemSync(KEY) ?? null);
    } catch {
      current = DEFAULT_SETTINGS;
    }
  }
  return current;
}

export function updateSettings(patch: Partial<Settings>): void {
  current = { ...getSettings(), ...patch };
  try {
    store()?.setItemSync(KEY, JSON.stringify(current));
  } catch {
    // 저장에 실패해도 이번 실행 동안은 적용된다
  }
  listeners.forEach((l) => l());
}

/** 시험용: 메모리 값과 구독을 초기화한다. */
export function resetSettingsForTest(): void {
  current = DEFAULT_SETTINGS;
  listeners.forEach((l) => l());
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export function useSettings(): [Settings, (patch: Partial<Settings>) => void] {
  const s = useSyncExternalStore(subscribe, getSettings, getSettings);
  return [s, updateSettings];
}
