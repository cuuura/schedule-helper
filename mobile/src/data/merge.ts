/**
 * 병합 규칙(순수 함수, sqlite 없음). PC의 sync_journal.apply_bundle과 같다.
 *  - 필드마다 마지막 쓴 사람이 이긴다: HLC 문자열이 더 큰 값만 반영한다.
 *  - 삭제(op=delete, `@deleted`)는 시각과 관계없이 항상 이긴다. 지워진 기록에 오는 수정은 conflicts.
 *  - 자기 기기가 만든 묶음은 무시한다.
 */
import { DELETED, type Bundle, type Change, type DataRecord, type RecordMap } from './types';

export type Outcome = 'applied' | 'skipped' | 'conflicts';

export interface MergeResult {
  record: DataRecord | undefined; // 바뀐 기록(바뀌지 않았으면 undefined)
  outcome: Outcome;
}

export function mergeChange(existing: DataRecord | undefined, change: Change): MergeResult {
  if (change.op === 'delete') {
    if (existing?.deleted) return { record: undefined, outcome: 'skipped' };
    return {
      record: { gid: change.gid, entity: change.entity, fields: {}, clocks: { [DELETED]: change.hlc }, deleted: true },
      outcome: 'applied',
    };
  }
  if (existing?.deleted) return { record: undefined, outcome: 'conflicts' };
  const fields = { ...(existing?.fields ?? {}) };
  const clocks = { ...(existing?.clocks ?? {}) };
  let touched = false;
  for (const [name, value] of Object.entries(change.fields ?? {})) {
    const known = clocks[name];
    if (known !== undefined && change.hlc <= known) continue;
    fields[name] = value;
    clocks[name] = change.hlc;
    touched = true;
  }
  if (!touched) return { record: undefined, outcome: 'skipped' };
  return { record: { gid: change.gid, entity: change.entity, fields, clocks, deleted: false }, outcome: 'applied' };
}

export interface BundleResult {
  records: DataRecord[]; // 바뀐 기록만(같은 gid는 마지막 상태 하나)
  applied: number;
  skipped: number;
  conflicts: number;
  maxHlc: string | null; // 받은 변경 중 가장 큰 HLC(로컬 HLC 끌어올리기용)
}

/** 묶음 하나를 기존 기록 위에 적용한다. 입력 기록은 바꾸지 않는다. */
export function applyBundle(records: RecordMap, bundle: Bundle, ownDevice: string | null): BundleResult {
  const result: BundleResult = { records: [], applied: 0, skipped: 0, conflicts: 0, maxHlc: null };
  if (bundle.device === ownDevice) return result;
  const touched = new Map<string, DataRecord>();
  // PC처럼 seq 순서로 적용한다(같은 필드의 같은 hlc는 없으므로 순서는 결과에 영향이 없고 결정적일 뿐이다).
  const changes = [...bundle.changes].sort((a, b) => a.seq - b.seq);
  for (const change of changes) {
    const current = touched.get(change.gid) ?? records.get(change.gid);
    const { record, outcome } = mergeChange(current, change);
    result[outcome] += 1;
    if (record) touched.set(change.gid, record);
    if (result.maxHlc === null || change.hlc > result.maxHlc) result.maxHlc = change.hlc;
  }
  result.records = [...touched.values()];
  return result;
}
