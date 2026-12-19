/** 기기 토큰 보관. sqlite에는 절대 넣지 않고 expo-secure-store(Android Keystore)에만 둔다. */
export interface TokenStore {
  get(): Promise<string | null>;
  set(token: string): Promise<void>;
  clear(): Promise<void>;
}

export class MemoryTokenStore implements TokenStore {
  private token: string | null = null;
  async get() {
    return this.token;
  }
  async set(token: string) {
    this.token = token;
  }
  async clear() {
    this.token = null;
  }
}

export function createSecureTokenStore(key = 'schedulehelper.device_token'): TokenStore {
  // 지연 import: 순수 시험에서 네이티브 모듈을 끌어오지 않는다.
  const store = () => import('expo-secure-store');
  return {
    async get() {
      return (await store()).getItemAsync(key);
    },
    async set(token) {
      await (await store()).setItemAsync(key, token);
    },
    async clear() {
      await (await store()).deleteItemAsync(key);
    },
  };
}
