/** 화면 시험 공통: Core를 runtime에 꽂고, 라우터·카메라·안전 영역을 가짜로 바꾼다. */
import { Core } from '../src/data/core';
import { MemoryStorage } from '../src/data/storage';
import { MemoryTokenStore } from '../src/data/tokens';
import { FakeServer } from './helpers';

export const router = { push: jest.fn(), replace: jest.fn(), back: jest.fn() };
export const state: { core: Core | null; params: Record<string, string> } = { core: null, params: {} };

export async function unpairedCore(server = new FakeServer(), now: () => Date = () => new Date(2026, 11, 17, 9, 0)) {
  const core = await Core.create({ storage: new MemoryStorage(), tokens: new MemoryTokenStore(), fetch: server.fetch, now, autoSync: false, randomId: () => 'gen' });
  state.core = core;
  return { core, server };
}
