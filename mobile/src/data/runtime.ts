/** 앱 실행 중 하나뿐인 Core(sqlite + secure-store). 화면은 이것을 직접 쓰지 말고 hooks.ts를 쓴다. */
import { Core } from './core';
import { SqliteStorage } from './sqliteStorage';
import { createSecureTokenStore } from './tokens';

let instance: Promise<Core> | null = null;
let ready: Core | null = null;

export function getCore(): Promise<Core> {
  if (!instance) {
    instance = Core.create({ storage: new SqliteStorage(), tokens: createSecureTokenStore() }).then((core) => {
      ready = core;
      return core;
    });
  }
  return instance;
}

/** 이미 열렸으면 Core, 아니면 null(렌더 중에 쓴다). */
export function peekCore(): Core | null {
  return ready;
}
