import fs from 'fs';
import path from 'path';
import { Core } from '../src/data/core';
import type { FetchLike } from '../src/data/client';
import { MemoryStorage } from '../src/data/storage';
import { MemoryTokenStore } from '../src/data/tokens';
import type { Bundle, ChangesReply, PushReply } from '../src/data/types';

const DIR = path.join(__dirname, '..', '..', 'tests', 'fixtures', 'sync');

export function fixture<T = any>(name: string): T {
  return JSON.parse(fs.readFileSync(path.join(DIR, name), 'utf-8')) as T;
}

export const PHONE_DEVICE = '0000000000000000000000000000000b';
export const TASK_A = '00000000000000000000000000000005'; // 보고서 제출, 12/17 17:00
export const TASK_B = '00000000000000000000000000000006'; // 자료 정리, 12/18
export const ALERT = '00000000000000000000000000000007';

export interface Call {
  method: string;
  path: string;
  headers: Record<string, string>;
  body: any;
}

/** 서버 흉내: 경로별 응답 함수를 바꿔 끼운다. */
export class FakeServer {
  calls: Call[] = [];
  handlers: Record<string, (call: Call) => { status?: number; body?: unknown }> = {};
  down = false;
  fetch: FetchLike = async (url, init) => {
    if (this.down) throw new Error('연결 거부');
    const u = new URL(url);
    const call: Call = {
      method: init?.method ?? 'GET',
      path: u.pathname + u.search,
      headers: init?.headers ?? {},
      body: init?.body ? JSON.parse(init.body) : undefined,
    };
    this.calls.push(call);
    const handler = this.handlers[`${call.method} ${u.pathname}`];
    if (!handler) return { ok: false, status: 404, text: async () => '{"detail":"없음"}' };
    const { status = 200, body = {} } = handler(call);
    return { ok: status < 400, status, text: async () => JSON.stringify(body) };
  };
  constructor() {
    const reply: ChangesReply = fixture('changes_reply.json');
    const snapshotBundle: Bundle = reply.bundles[0];
    this.handlers['POST /v1/pairings/claim'] = () => ({ body: { account_id: 'acc', device_id: PHONE_DEVICE, token: 'secret-token-123' } });
    this.handlers['GET /v1/snapshot'] = () => ({ body: { bundle: snapshotBundle, server_seq: reply.server_seq, ...snapshotBundle } });
    this.handlers['GET /v1/changes'] = () => ({ body: { bundles: [], server_seq: reply.server_seq, more: false } });
    this.handlers['POST /v1/changes'] = (call) => ({
      body: { accepted_through: Math.max(...call.body.changes.map((c: any) => c.seq)), server_seq: 9, applied: call.body.changes.length, skipped: 0, conflicts: 0, rejected: { count: 0, items: [] } } satisfies PushReply,
    });
  }
}

export const NOW = new Date('2026-12-16T02:00:00Z');

export async function pairedCore(server = new FakeServer(), now: () => Date = () => NOW) {
  const storage = new MemoryStorage();
  const tokens = new MemoryTokenStore();
  const core = await Core.create({ storage, tokens, fetch: server.fetch, now, autoSync: false, randomId: () => 'fixture-phone-generation' });
  const outcome = await core.pair({ server: 'http://pc.local:8080', code: 'ABCD2345' });
  return { core, storage, tokens, server, outcome };
}
