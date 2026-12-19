const mockStore = new Map<string, string>();
jest.mock('expo-sqlite/kv-store', () => ({
  __esModule: true,
  default: { getItemSync: (k: string) => mockStore.get(k) ?? null, setItemSync: (k: string, v: string) => void mockStore.set(k, v) },
}));

import { getNotifyMode, resetNotifyModeCache, setNotifyMode, subscribeNotifyMode } from '../src/notifications/mode';

describe('알림 모드 저장', () => {
  beforeEach(() => {
    mockStore.clear();
    resetNotifyModeCache();
  });
  it('기본은 all', () => expect(getNotifyMode()).toBe('all'));
  it('저장하고 다시 읽는다, 구독자에게 알린다', () => {
    const fn = jest.fn();
    const off = subscribeNotifyMode(fn);
    setNotifyMode('pc_off');
    expect(fn).toHaveBeenCalledTimes(1);
    setNotifyMode('pc_off');
    expect(fn).toHaveBeenCalledTimes(1);
    resetNotifyModeCache();
    expect(getNotifyMode()).toBe('pc_off');
    off();
  });
  it('알 수 없는 저장값은 all', () => {
    mockStore.set('notify_mode', 'weird');
    expect(getNotifyMode()).toBe('all');
  });
});
