import { normalizeServerUrl, pairingFromInput, parsePairingUri } from '../src/data/qr';

describe('연결 QR', () => {
  it('PC가 만든 주소를 읽는다', () => {
    expect(parsePairingUri('schedulehelper://pair?server=https%3A%2F%2Fsync.example.com&code=ABCD2345')).toEqual({ server: 'https://sync.example.com', code: 'ABCD2345' });
    expect(parsePairingUri('schedulehelper://pair?server=http://192.168.0.5:8080/&code=abcd-2345')).toEqual({ server: 'http://192.168.0.5:8080', code: 'ABCD2345' });
    expect(parsePairingUri('  schedulehelper://pair?code=ABCD2345&server=https://x.io/sync  ')).toEqual({ server: 'https://x.io/sync', code: 'ABCD2345' });
  });

  it('형식이 틀리면 null', () => {
    for (const bad of ['', 'https://example.com', 'schedulehelper://pair', 'schedulehelper://pair?server=ftp://x&code=ABCD2345',
      'schedulehelper://pair?server=http://x', 'schedulehelper://pair?server=http://x&code=SHORT', 'schedulehelper://other?server=http://x&code=ABCD2345']) {
      expect(parsePairingUri(bad)).toBeNull();
    }
  });

  it('주소 다듬기와 손 입력', () => {
    expect(normalizeServerUrl('HTTPS://Example.com///')).toBe('https://Example.com');
    expect(normalizeServerUrl('example.com')).toBeNull();
    expect(pairingFromInput('http://10.0.0.2:8080', 'abcd 2345')).toEqual({ server: 'http://10.0.0.2:8080', code: 'ABCD2345' });
    expect(pairingFromInput('nope', 'ABCD2345')).toBeNull();
  });
});
