/**
 * 논리 시각(HLC). PC와 같은 문자열 `%013d-%04d-<기기ID>`라서 문자열 비교가 곧 순서다.
 * 순수 함수만 둔다(저장은 호출자가 meta `hlc`에).
 */

const MAX_COUNTER = 9999;

export interface HlcParts {
  ms: number;
  counter: number;
  device: string;
}

export function formatHlc(ms: number, counter: number, device: string): string {
  return `${String(ms).padStart(13, '0')}-${String(counter).padStart(4, '0')}-${device}`;
}

export function parseHlc(hlc: string): HlcParts {
  const m = /^(\d{13})-(\d{4})-(.*)$/.exec(hlc);
  if (!m) throw new Error(`HLC 형식이 아닙니다: ${hlc}`);
  return { ms: Number(m[1]), counter: Number(m[2]), device: m[3] };
}

/** 처음 쓰는 기기의 초기 상태. */
export function initialHlc(device: string): string {
  return formatHlc(0, 0, device);
}

/** 다음 논리 시각: 시계가 앞서면 (시계, 0), 아니면 같은 ms에 카운터를 올린다. 항상 last보다 크다. */
export function tickHlc(last: string, device: string, nowMs: number): string {
  let { ms, counter } = parseHlc(last);
  const now = Math.floor(nowMs);
  if (now > ms) {
    ms = now;
    counter = 0;
  } else {
    counter += 1;
    if (counter > MAX_COUNTER) {
      ms += 1;
      counter = 0;
    }
  }
  return formatHlc(ms, counter, device);
}

/** 받은 시각이 로컬 마지막 시각보다 앞서면 끌어올린다(PC의 _observe). 기기 ID는 우리 것을 쓴다. */
export function observeHlc(last: string, received: string, device: string): string {
  const a = parseHlc(last);
  const b = parseHlc(received);
  if (b.ms > a.ms || (b.ms === a.ms && b.counter > a.counter)) return formatHlc(b.ms, b.counter, device);
  return formatHlc(a.ms, a.counter, device);
}
