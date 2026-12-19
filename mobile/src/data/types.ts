/** 동기화 묶음·기록의 공통 형식. PC의 schedule_helper/sync_journal.py, 서버의 server/app.py와 같다. */

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type Fields = Record<string, Json>;

export const BUNDLE_FORMAT = 1;
export const DELETED = '@deleted';

/** 한 기록(업무·알림·분류 …). 필드마다 마지막으로 쓴 논리 시각(HLC)을 clocks에 둔다. */
export interface DataRecord {
  gid: string;
  entity: string;
  fields: Fields;
  clocks: Record<string, string>;
  deleted: boolean;
}

export type RecordMap = ReadonlyMap<string, DataRecord>;

export interface Change {
  seq: number;
  gid: string;
  entity: string;
  op: 'upsert' | 'delete';
  fields: Fields;
  hlc: string;
}

export interface Bundle {
  format: number;
  device: string;
  generation: string;
  changes: Change[];
}

export interface OutboxEntry {
  seq: number;
  gid: string;
  entity: string;
  fields: Fields;
  hlc: string;
}

export type NewOutboxEntry = Omit<OutboxEntry, 'seq'>;

export interface RejectedItem {
  gid: string;
  entity: string;
  field: string | null;
  reason: string;
}

export interface PushReply {
  accepted_through: number;
  server_seq: number;
  applied: number;
  skipped: number;
  conflicts: number;
  rejected?: { count: number; items: RejectedItem[] };
}

export interface ChangesReply {
  bundles: Bundle[];
  server_seq: number;
  more: boolean;
}

export interface SnapshotReply {
  bundle: Bundle;
  server_seq: number;
}

export interface ServerDevice {
  id: string;
  name: string;
  kind: string; // 'pc' | 'mobile' | 'mcp'
  created_utc: string;
  last_seen_utc: string | null;
  current?: boolean;
}

/** 버려진 휴대폰 변경의 짧은 기록(설정 화면 '동기화 기록'용). */
export interface RejectedLogEntry {
  at: string; // ISO
  gid: string;
  entity: string;
  field: string | null;
  reason: string;
}
