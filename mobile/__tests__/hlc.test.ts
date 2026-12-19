import { formatHlc, initialHlc, observeHlc, parseHlc, tickHlc } from '../src/data/hlc';
import { fixture } from './helpers';

describe('HLC', () => {
  it('PC와 같은 형식이다(%013d-%04d-기기)', () => {
    expect(formatHlc(1797382860000, 0, 'b'.repeat(32))).toBe('1797382860000-0000-' + 'b'.repeat(32));
    expect(formatHlc(5, 12, 'dev')).toBe('0000000000005-0012-dev');
    for (const change of fixture('bundle.json').changes) {
      const p = parseHlc(change.hlc);
      expect(formatHlc(p.ms, p.counter, p.device)).toBe(change.hlc);
    }
  });

  it('시계가 앞서면 (시계, 0)', () => {
    expect(tickHlc(initialHlc('d'), 'd', 1000)).toBe('0000000001000-0000-d');
  });

  it('시계가 멈추거나 뒤로 가도 항상 커진다', () => {
    let last = tickHlc(initialHlc('d'), 'd', 5000);
    for (const now of [5000, 5000, 4000, 3000, 5001]) {
      const next = tickHlc(last, 'd', now);
      expect(next > last).toBe(true);
      last = next;
    }
  });

  it('카운터가 9999를 넘으면 ms를 올린다', () => {
    expect(tickHlc('0000000005000-9999-d', 'd', 4000)).toBe('0000000005001-0000-d');
  });

  it('받은 시각이 앞서면 끌어올리고 기기는 우리 것을 쓴다', () => {
    expect(observeHlc('0000000001000-0003-me', '0000000002000-0001-pc', 'me')).toBe('0000000002000-0001-me');
    expect(observeHlc('0000000003000-0000-me', '0000000002000-0001-pc', 'me')).toBe('0000000003000-0000-me');
    const after = tickHlc(observeHlc('0000000001000-0000-me', '0000000002000-0007-pc', 'me'), 'me', 1500);
    expect(after).toBe('0000000002000-0008-me');
  });

  it('형식이 아니면 거부한다', () => {
    expect(() => parseHlc('nope')).toThrow();
  });
});
