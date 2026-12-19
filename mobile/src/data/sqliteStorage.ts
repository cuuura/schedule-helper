/** expo-sqlite 구현. 토큰은 여기에 두지 않는다(tokens.ts, expo-secure-store). */
import * as SQLite from 'expo-sqlite';
import type { Commit, Storage } from './storage';
import type { DataRecord, Fields, OutboxEntry } from './types';

const SCHEMA = `
CREATE TABLE IF NOT EXISTS records(
  gid TEXT PRIMARY KEY, entity TEXT NOT NULL, fields TEXT NOT NULL, clocks TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS records_entity ON records(entity);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, gid TEXT NOT NULL, entity TEXT NOT NULL, fields TEXT NOT NULL, hlc TEXT NOT NULL);
`;

export class SqliteStorage implements Storage {
  private db: SQLite.SQLiteDatabase | null = null;
  constructor(private readonly name = 'schedulehelper.db') {}

  private get conn(): SQLite.SQLiteDatabase {
    if (!this.db) throw new Error('SqliteStorage.init()을 먼저 부르세요.');
    return this.db;
  }

  async init(): Promise<void> {
    if (this.db) return;
    this.db = await SQLite.openDatabaseAsync(this.name);
    await this.db.execAsync('PRAGMA journal_mode = WAL;');
    await this.db.execAsync(SCHEMA);
  }

  async getMeta(key: string) {
    const row = await this.conn.getFirstAsync<{ value: string }>('SELECT value FROM meta WHERE key=?', key);
    return row?.value ?? null;
  }

  async loadRecords(): Promise<DataRecord[]> {
    const rows = await this.conn.getAllAsync<{ gid: string; entity: string; fields: string; clocks: string; deleted: number }>(
      'SELECT gid,entity,fields,clocks,deleted FROM records',
    );
    return rows.map((r) => ({
      gid: r.gid,
      entity: r.entity,
      fields: JSON.parse(r.fields) as Fields,
      clocks: JSON.parse(r.clocks) as Record<string, string>,
      deleted: r.deleted === 1,
    }));
  }

  async listOutbox(): Promise<OutboxEntry[]> {
    const rows = await this.conn.getAllAsync<{ seq: number; gid: string; entity: string; fields: string; hlc: string }>(
      'SELECT seq,gid,entity,fields,hlc FROM outbox ORDER BY seq',
    );
    return rows.map((r) => ({ seq: r.seq, gid: r.gid, entity: r.entity, fields: JSON.parse(r.fields) as Fields, hlc: r.hlc }));
  }

  async commit(batch: Commit): Promise<OutboxEntry[]> {
    const added: OutboxEntry[] = [];
    await this.conn.withExclusiveTransactionAsync(async (tx) => {
      if (batch.clearAll) {
        await tx.runAsync('DELETE FROM records');
        await tx.runAsync('DELETE FROM outbox'); // AUTOINCREMENT 번호는 sqlite_sequence가 유지해 다시 쓰이지 않는다
      }
      for (const r of batch.records ?? []) {
        await tx.runAsync(
          'INSERT OR REPLACE INTO records(gid,entity,fields,clocks,deleted) VALUES (?,?,?,?,?)',
          r.gid, r.entity, JSON.stringify(r.fields), JSON.stringify(r.clocks), r.deleted ? 1 : 0,
        );
      }
      for (const [key, value] of Object.entries(batch.meta ?? {})) {
        if (value === null) await tx.runAsync('DELETE FROM meta WHERE key=?', key);
        else await tx.runAsync('INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)', key, value);
      }
      if (batch.deleteOutboxThrough !== undefined) await tx.runAsync('DELETE FROM outbox WHERE seq<=?', batch.deleteOutboxThrough);
      for (const e of batch.outbox ?? []) {
        const res = await tx.runAsync('INSERT INTO outbox(gid,entity,fields,hlc) VALUES (?,?,?,?)', e.gid, e.entity, JSON.stringify(e.fields), e.hlc);
        added.push({ ...e, seq: res.lastInsertRowId });
      }
    });
    return added;
  }
}
