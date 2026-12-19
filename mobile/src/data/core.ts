/**
 * 데이터 코어: 저장소 + 서버 동기화 + 휴대폰 쓰기(행동)를 한 곳에 묶는다. UI는 hooks.ts로 이것을 쓴다.
 * 순수 규칙은 merge.ts / hlc.ts / outbox.ts / models/*에 있고, 여기는 순서와 저장만 맡는다.
 */
import { AuthError, ServerClient, type FetchLike } from './client';
import { initialHlc, observeHlc, tickHlc } from './hlc';
import { applyBundle, mergeChange } from './merge';
import { alertStamp, completedStamp, parseUtc } from './models/dates';
import { alertPlan, alertsInbox, type AlertPlanOptions } from './models/alerts';
import { monthView, taskDetail, todayView } from './models/tasks';
import { acknowledgedThrough, appendRejected, buildBundle } from './outbox';
import { normalizeServerUrl, type PairingInput } from './qr';
import { META, type Storage } from './storage';
import type { TokenStore } from './tokens';
import type { Bundle, DataRecord, Fields, NewOutboxEntry, RecordMap, RejectedLogEntry, ServerDevice } from './types';

export type ConnectionState = 'unpaired' | 'connected' | 'disconnected';

export interface SyncStatus {
  connection: ConnectionState;
  serverUrl: string | null;
  syncing: boolean;
  /** 마지막으로 서버와 주고받기에 성공한 시각(ISO). */
  lastSyncUtc: string | null;
  /** 마지막 시도의 오류 글자(성공하면 null). */
  error: string | null;
  /** 아직 서버에 보내지 못한 휴대폰 변경 수. */
  pendingChanges: number;
  rejected: RejectedLogEntry[];
}

export interface SyncOutcome {
  ok: boolean;
  skipped?: 'unpaired' | 'disconnected';
  pulled: number;
  pushed: number;
  error?: string;
}

export interface CoreOptions {
  storage: Storage;
  tokens: TokenStore;
  fetch?: FetchLike;
  now?: () => Date;
  randomId?: () => string;
  /** 행동 뒤 자동으로 동기화를 시작할지(기본 true). */
  autoSync?: boolean;
  deviceName?: string;
}

const MAX_PAGES = 200;

function defaultRandomId(): string {
  const bytes = new Uint8Array(16);
  const c = (globalThis as { crypto?: { getRandomValues?: (a: Uint8Array) => Uint8Array } }).crypto;
  if (c?.getRandomValues) c.getRandomValues(bytes);
  else for (let i = 0; i < 16; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  return [...bytes].map((b) => b.toString(16).padStart(2, '0')).join('');
}

export class Core {
  private map: Map<string, DataRecord> = new Map();
  private listeners = new Set<() => void>();
  private version = 0;
  private locked: Promise<unknown> = Promise.resolve();
  private running: Promise<SyncOutcome> | null = null;
  private again = false;

  private serverUrl: string | null = null;
  private deviceId: string | null = null;
  private hlc: string | null = null;
  private generation: string | null = null;
  private lastServerSeq: number | null = null;
  private lastSyncUtc: string | null = null;
  private lastError: string | null = null;
  private authOk = true;
  private hasToken = false;
  private pending = 0;
  private rejected: RejectedLogEntry[] = [];

  private readonly storage: Storage;
  private readonly tokens: TokenStore;
  private readonly fetchImpl?: FetchLike;
  private readonly now: () => Date;
  private readonly randomId: () => string;
  private readonly autoSync: boolean;
  private readonly deviceName: string;

  private constructor(o: CoreOptions) {
    this.storage = o.storage;
    this.tokens = o.tokens;
    this.fetchImpl = o.fetch;
    this.now = o.now ?? (() => new Date());
    this.randomId = o.randomId ?? defaultRandomId;
    this.autoSync = o.autoSync ?? true;
    this.deviceName = o.deviceName ?? '휴대폰';
  }

  static async create(options: CoreOptions): Promise<Core> {
    const core = new Core(options);
    await core.storage.init();
    await core.load();
    return core;
  }

  private async load() {
    const s = this.storage;
    this.map = new Map((await s.loadRecords()).map((r) => [r.gid, r]));
    this.serverUrl = await s.getMeta(META.serverUrl);
    this.deviceId = await s.getMeta(META.deviceId);
    this.hlc = await s.getMeta(META.hlc);
    this.generation = await s.getMeta(META.generation);
    const seq = await s.getMeta(META.lastServerSeq);
    this.lastServerSeq = seq === null ? null : Number(seq);
    this.lastSyncUtc = await s.getMeta(META.lastSyncUtc);
    this.lastError = await s.getMeta(META.lastError);
    this.authOk = (await s.getMeta(META.authState)) !== 'unauthorized';
    this.hasToken = (await this.tokens.get()) !== null;
    try {
      this.rejected = JSON.parse((await s.getMeta(META.rejectedLog)) ?? '[]') as RejectedLogEntry[];
    } catch {
      this.rejected = [];
    }
    this.pending = (await s.listOutbox()).length;
    this.bump();
  }

  // ---- 구독(React의 useSyncExternalStore용) ----
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
  getVersion = (): number => this.version;
  private bump() {
    this.version += 1;
    for (const l of [...this.listeners]) l();
  }

  private exclusive<T>(fn: () => Promise<T>): Promise<T> {
    const run = this.locked.then(fn, fn);
    this.locked = run.catch(() => undefined);
    return run;
  }

  // ---- 읽기 ----
  records(): RecordMap {
    return this.map;
  }
  todayView(now = this.now()) {
    return todayView(this.map, now);
  }
  monthView(year: number, month: number) {
    return monthView(this.map, year, month);
  }
  taskDetail(gid: string) {
    return taskDetail(this.map, gid);
  }
  alertsInbox(now = this.now()) {
    return alertsInbox(this.map, now);
  }
  alertPlan(options?: AlertPlanOptions) {
    return alertPlan(this.map, options);
  }
  connection(): ConnectionState {
    if (!this.deviceId || !this.serverUrl) return 'unpaired';
    return this.authOk && this.hasToken ? 'connected' : 'disconnected';
  }
  syncStatus(): SyncStatus {
    return {
      connection: this.connection(),
      serverUrl: this.serverUrl,
      syncing: this.running !== null,
      lastSyncUtc: this.lastSyncUtc,
      error: this.lastError,
      pendingChanges: this.pending,
      rejected: this.rejected,
    };
  }

  // ---- 연결 ----
  /** 연결 코드로 이 휴대폰을 등록하고 첫 동기화(snapshot)를 시작한다. 이전 계정의 자료는 비운다. */
  async pair(input: PairingInput, name = this.deviceName): Promise<SyncOutcome> {
    const server = normalizeServerUrl(input.server);
    if (!server) throw new Error('서버 주소가 올바르지 않습니다.');
    const claimed = await ServerClient.claim(server, input.code, name, this.fetchImpl);
    await this.tokens.set(claimed.token);
    const generation = this.randomId();
    await this.exclusive(async () => {
      await this.storage.commit({
        clearAll: true,
        meta: {
          [META.serverUrl]: server,
          [META.deviceId]: claimed.device_id,
          [META.accountId]: claimed.account_id,
          [META.hlc]: initialHlc(claimed.device_id),
          [META.generation]: generation,
          [META.lastServerSeq]: null,
          [META.lastSyncUtc]: null,
          [META.lastError]: null,
          [META.authState]: 'ok',
          [META.rejectedLog]: null,
        },
      });
      this.map = new Map();
      this.serverUrl = server;
      this.deviceId = claimed.device_id;
      this.hlc = initialHlc(claimed.device_id);
      this.lastServerSeq = null;
      this.lastSyncUtc = null;
      this.lastError = null;
      this.authOk = true;
      this.hasToken = true;
      this.pending = 0;
      this.rejected = [];
      this.generation = generation;
      this.bump();
    });
    return this.syncNow();
  }

  /** 이 휴대폰에서 연결을 끊고 받은 자료를 지운다(서버의 기기 목록에서는 PC에서 해제한다). */
  async disconnect(): Promise<void> {
    await this.tokens.clear();
    await this.exclusive(async () => {
      await this.storage.commit({
        clearAll: true,
        meta: Object.fromEntries(Object.values(META).map((k) => [k, null])),
      });
      this.map = new Map();
      this.serverUrl = this.deviceId = this.hlc = this.generation = this.lastSyncUtc = this.lastError = null;
      this.lastServerSeq = null;
      this.authOk = true;
      this.hasToken = false;
      this.pending = 0;
      this.rejected = [];
      this.bump();
    });
  }

  private async client(): Promise<ServerClient | null> {
    const token = await this.tokens.get();
    this.hasToken = token !== null;
    if (!this.serverUrl || !token) return null;
    return new ServerClient(this.serverUrl, token, this.fetchImpl);
  }

  // ---- 동기화 ----
  /** 서버와 주고받는다(받기 → 보내기). 동시에 여러 번 불러도 한 번에 하나만 돌고, 도는 중에 부르면 끝난 뒤 한 번 더 돈다. 예외를 던지지 않는다. */
  syncNow(): Promise<SyncOutcome> {
    if (this.running) {
      this.again = true;
      return this.running;
    }
    const run = (async () => {
      let outcome = await this.syncOnce();
      while (this.again && outcome.ok) {
        this.again = false;
        outcome = await this.syncOnce();
      }
      return outcome;
    })().finally(() => {
      this.running = null;
      this.again = false;
      this.bump();
    });
    this.running = run;
    this.bump();
    return run;
  }

  private async syncOnce(): Promise<SyncOutcome> {
    if (!this.deviceId || !this.serverUrl) return { ok: false, skipped: 'unpaired', pulled: 0, pushed: 0 };
    const client = await this.client();
    if (!client || !this.authOk) return { ok: false, skipped: 'disconnected', pulled: 0, pushed: 0 };
    let pulled = 0;
    let pushed = 0;
    try {
      pulled = await this.pull(client);
      pushed = await this.push(client);
      await this.exclusive(async () => {
        this.lastSyncUtc = this.now().toISOString();
        this.lastError = null;
        await this.storage.commit({ meta: { [META.lastSyncUtc]: this.lastSyncUtc, [META.lastError]: null } });
      });
      return { ok: true, pulled, pushed };
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      await this.exclusive(async () => {
        this.lastError = message;
        const meta: Record<string, string | null> = { [META.lastError]: message };
        if (error instanceof AuthError) {
          this.authOk = false;
          meta[META.authState] = 'unauthorized';
        }
        await this.storage.commit({ meta });
      });
      if (error instanceof AuthError) await this.tokens.clear();
      this.hasToken = (await this.tokens.get()) !== null;
      return { ok: false, pulled, pushed, error: message };
    } finally {
      this.bump();
    }
  }

  /** 받은 묶음들을 병합해 저장하고 서버 번호를 올린다. */
  private async applyIncoming(bundles: readonly Bundle[], serverSeq: number): Promise<number> {
    return this.exclusive(async () => {
      const working = new Map(this.map);
      const changed = new Map<string, DataRecord>();
      let hlc = this.hlc ?? initialHlc(this.deviceId!);
      let applied = 0;
      for (const bundle of bundles) {
        const result = applyBundle(working, bundle, this.deviceId);
        for (const rec of result.records) {
          working.set(rec.gid, rec);
          changed.set(rec.gid, rec);
        }
        applied += result.applied;
        if (result.maxHlc) hlc = observeHlc(hlc, result.maxHlc, this.deviceId!);
      }
      await this.storage.commit({ records: [...changed.values()], meta: { [META.hlc]: hlc, [META.lastServerSeq]: String(serverSeq) } });
      this.map = working;
      this.hlc = hlc;
      this.lastServerSeq = serverSeq;
      if (changed.size) this.bump();
      return applied;
    });
  }

  private async pull(client: ServerClient): Promise<number> {
    let applied = 0;
    if (this.lastServerSeq === null) {
      const snap = await client.snapshot();
      applied += await this.applyIncoming([snap.bundle], snap.server_seq);
    }
    for (let page = 0; page < MAX_PAGES; page += 1) {
      const after = this.lastServerSeq ?? 0;
      const reply = await client.changes(after);
      applied += await this.applyIncoming(reply.bundles, Math.max(reply.server_seq, after));
      if (!reply.more || reply.server_seq <= after) break;
    }
    return applied;
  }

  private async push(client: ServerClient): Promise<number> {
    const entries = await this.storage.listOutbox();
    if (!entries.length) {
      this.pending = 0;
      return 0;
    }
    const reply = await client.push(buildBundle(this.deviceId!, this.generation!, entries));
    return this.exclusive(async () => {
      const through = acknowledgedThrough(reply, entries);
      this.rejected = appendRejected(this.rejected, reply, this.now().toISOString());
      await this.storage.commit({ deleteOutboxThrough: through, meta: { [META.rejectedLog]: JSON.stringify(this.rejected) } });
      this.pending = (await this.storage.listOutbox()).length;
      return entries.filter((e) => e.seq <= through).length;
    });
  }

  // ---- PC 마지막 접속(알림 담당이 'PC가 꺼져 있을 때만' 알릴 때 쓴다) ----
  /** 서버가 아는 PC 기기들의 가장 최근 `last_seen_utc`(Date). PC가 없거나 서버에 닿지 못하면 null. */
  async pcLastSeen(): Promise<Date | null> {
    const client = await this.client();
    if (!client || !this.authOk) return null;
    try {
      return pcLastSeenFrom(await client.devices());
    } catch (error) {
      if (error instanceof AuthError) await this.markUnauthorized();
      return null;
    }
  }

  private async markUnauthorized() {
    await this.tokens.clear();
    this.hasToken = false;
    this.authOk = false;
    await this.exclusive(() => this.storage.commit({ meta: { [META.authState]: 'unauthorized' } }));
    this.bump();
  }

  // ---- 휴대폰이 쓸 수 있는 행동(낙관적 반영 + outbox + 동기화) ----
  /** 업무 완료: `tasks.completed_at`. 기다리는 중이던 업무는 PC의 close_waiting처럼 보드 행도 이전 상태로 되돌린다. 이미 완료면 false. */
  async completeTask(gid: string): Promise<boolean> {
    return this.exclusive(async () => {
      const rec = this.map.get(gid);
      if (!rec || rec.deleted || rec.entity !== 'task') throw new Error('알 수 없는 업무입니다.');
      if (rec.fields['tasks.completed_at'] != null) return false;
      const fields: Fields = { 'tasks.completed_at': completedStamp(this.now()) };
      if (rec.fields['task_board.state'] === '기다리는 중') {
        const prior = rec.fields['task_board.waiting_prior_state'];
        Object.assign(fields, {
          'task_board.state': prior === '하는 중' ? '하는 중' : '할 일',
          'task_board.recheck_date': null,
          'task_board.waiting_prior_state': null,
          'task_board.waiting_revision': null,
        });
      }
      await this.writeLocal([{ gid, entity: 'task', fields }]);
      return true;
    }).then((changed) => {
      if (changed) this.kick();
      return changed;
    });
  }

  /** 알림 미루기: 같은 업무의 열린(새·확인) 알림 행을 모두 `snoozed` + `snooze_until_utc`로. 바뀐 행 수. */
  snoozeAlert(gid: string, minutes: number): Promise<number> {
    if (!Number.isFinite(minutes) || minutes <= 0) return Promise.reject(new Error('미룰 시간은 1분 이상이어야 합니다.'));
    const until = alertStamp(new Date(this.now().getTime() + minutes * 60000));
    return this.alertWrite(gid, { state: 'snoozed', snooze_until_utc: until });
  }

  /** 알림 확인(닫기): 같은 업무의 열린 알림 행을 `done`으로. 바뀐 행 수. */
  confirmAlert(gid: string): Promise<number> {
    return this.alertWrite(gid, { state: 'done', snooze_until_utc: null });
  }

  /** 알림을 읽음(`seen`)으로만 표시한다(알림함에는 남는다). */
  markAlertSeen(gid: string): Promise<number> {
    return this.alertWrite(gid, { state: 'seen' }, ['new']);
  }

  private async alertWrite(gid: string, fields: Fields, from: readonly string[] = ['new', 'seen', 'snoozed']): Promise<number> {
    const count = await this.exclusive(async () => {
      const target = this.map.get(gid);
      if (!target || target.deleted || target.entity !== 'alert') throw new Error('알 수 없는 알림입니다.');
      const task = target.fields.task_id;
      const rows = [...this.map.values()].filter(
        (r) => r.entity === 'alert' && !r.deleted && (r.gid === gid || (typeof task === 'string' && r.fields.task_id === task)) && from.includes(String(r.fields.state)),
      );
      if (!rows.length) return 0;
      await this.writeLocal(rows.map((r) => ({ gid: r.gid, entity: 'alert', fields })));
      return rows.length;
    });
    if (count) this.kick();
    return count;
  }

  /** 낙관적 반영: 항목마다 HLC를 찍어 기록과 outbox를 한 번에 저장한다. 잠금 안에서만 부른다. */
  private async writeLocal(items: readonly { gid: string; entity: string; fields: Fields }[]): Promise<void> {
    if (!this.deviceId || !this.hlc) throw new Error('휴대폰이 연결되지 않았습니다.');
    const records: DataRecord[] = [];
    const outbox: NewOutboxEntry[] = [];
    const working = new Map(this.map);
    let hlc = this.hlc;
    for (const item of items) {
      hlc = tickHlc(hlc, this.deviceId, this.now().getTime());
      const { record } = mergeChange(working.get(item.gid), { seq: 0, gid: item.gid, entity: item.entity, op: 'upsert', fields: item.fields, hlc });
      if (!record) continue;
      working.set(item.gid, record);
      records.push(record);
      outbox.push({ gid: item.gid, entity: item.entity, fields: item.fields, hlc });
    }
    if (!records.length) return;
    await this.storage.commit({ records, outbox, meta: { [META.hlc]: hlc } });
    this.map = working;
    this.hlc = hlc;
    this.pending += outbox.length;
    this.bump();
  }

  private kick() {
    if (this.autoSync && this.connection() === 'connected') void this.syncNow();
  }
}

export function pcLastSeenFrom(devices: readonly ServerDevice[]): Date | null {
  let best: Date | null = null;
  for (const d of devices) {
    if (d.kind !== 'pc') continue;
    const at = parseUtc(d.last_seen_utc);
    if (at && (!best || at > best)) best = at;
  }
  return best;
}
