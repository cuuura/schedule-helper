/** 휴대폰이 쓴 변경(outbox)을 서버로 보낼 묶음으로 만든다. 모양은 tests/fixtures/sync/phone_write_bundle.json과 같다. */
import { BUNDLE_FORMAT, type Bundle, type OutboxEntry, type PushReply, type RejectedLogEntry } from './types';

export const MAX_REJECTED_LOG = 30;

export function buildBundle(device: string, generation: string, entries: readonly OutboxEntry[]): Bundle {
  return {
    format: BUNDLE_FORMAT,
    device,
    generation,
    changes: [...entries]
      .sort((a, b) => a.seq - b.seq)
      .map((e) => ({ seq: e.seq, gid: e.gid, entity: e.entity, op: 'upsert' as const, fields: e.fields, hlc: e.hlc })),
  };
}

/** 서버가 확인한 번호까지는 outbox에서 지운다(받아들여졌든 `rejected`든 버린다). */
export function acknowledgedThrough(reply: PushReply, entries: readonly OutboxEntry[]): number {
  const through = Number.isInteger(reply.accepted_through) ? reply.accepted_through : 0;
  const last = entries.reduce((max, e) => Math.max(max, e.seq), 0);
  return Math.min(through, last);
}

/** 서버가 버린 변경을 짧은 기록에 보태 최근 MAX_REJECTED_LOG건만 남긴다. */
export function appendRejected(log: readonly RejectedLogEntry[], reply: PushReply, atIso: string): RejectedLogEntry[] {
  const items = reply.rejected?.items ?? [];
  const added = items.map((i) => ({ at: atIso, gid: i.gid, entity: i.entity, field: i.field ?? null, reason: i.reason }));
  return [...log, ...added].slice(-MAX_REJECTED_LOG);
}
