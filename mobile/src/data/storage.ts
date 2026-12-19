/**
 * 저장소 경계. 동기화·행동 코드는 이 인터페이스만 쓴다(expo-sqlite 구현: sqliteStorage.ts, 시험용: MemoryStorage).
 * `commit`은 한 번에 원자적으로 반영된다(기록 + meta + outbox).
 */
import type { DataRecord, Fields, NewOutboxEntry, OutboxEntry } from './types';

export const META = {
  serverUrl: 'server_url',
  deviceId: 'device_id',
  accountId: 'account_id',
  lastServerSeq: 'last_server_seq',
  hlc: 'hlc',
  generation: 'generation',
  lastSyncUtc: 'last_sync_utc',
  lastError: 'last_error',
  authState: 'auth_state', // 'ok' | 'unauthorized'
  rejectedLog: 'rejected_log', // JSON
} as const;

export interface Commit {
  records?: readonly DataRecord[];
  meta?: Record<string, string | null>; // null이면 지운다
  outbox?: readonly NewOutboxEntry[];
  deleteOutboxThrough?: number;
  /** 기기를 새로 연결할 때: 기록과 outbox를 모두 비운다(meta는 meta로 따로 지정). */
  clearAll?: boolean;
}

export interface Storage {
  init(): Promise<void>;
  getMeta(key: string): Promise<string | null>;
  loadRecords(): Promise<DataRecord[]>;
  listOutbox(): Promise<OutboxEntry[]>;
  /** 새로 쌓인 outbox 항목(번호 포함)을 돌려준다. 번호는 지운 뒤에도 다시 쓰지 않는다. */
  commit(batch: Commit): Promise<OutboxEntry[]>;
}

export class MemoryStorage implements Storage {
  private meta = new Map<string, string>();
  private records = new Map<string, DataRecord>();
  private outbox: OutboxEntry[] = [];
  private nextSeq = 1;

  async init(): Promise<void> {}
  async getMeta(key: string) {
    return this.meta.get(key) ?? null;
  }
  async loadRecords() {
    return [...this.records.values()].map(clone);
  }
  async listOutbox() {
    return this.outbox.map((e) => ({ ...e, fields: { ...e.fields } as Fields }));
  }
  async commit(batch: Commit) {
    if (batch.clearAll) {
      this.records.clear();
      this.outbox = [];
    }
    for (const r of batch.records ?? []) this.records.set(r.gid, clone(r));
    for (const [k, v] of Object.entries(batch.meta ?? {})) {
      if (v === null) this.meta.delete(k);
      else this.meta.set(k, v);
    }
    if (batch.deleteOutboxThrough !== undefined) this.outbox = this.outbox.filter((e) => e.seq > batch.deleteOutboxThrough!);
    const added = (batch.outbox ?? []).map((e) => ({ ...e, seq: this.nextSeq++ }));
    this.outbox.push(...added);
    return added;
  }
}

function clone(r: DataRecord): DataRecord {
  return JSON.parse(JSON.stringify(r)) as DataRecord;
}
