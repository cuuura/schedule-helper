/** 연결 QR: `schedulehelper://pair?server=<URL>&code=<코드>` (PC가 만든다. docs/qa/SYNC-PHASE2.md). */

export interface PairingInput {
  server: string;
  code: string;
}

const SCHEME = /^schedulehelper(?:-[a-z0-9]+)?:\/\/pair\?(.*)$/i;

/** 서버 주소를 `http(s)://host[:port][/path]` 꼴(끝 슬래시 없음)로 다듬는다. 잘못된 주소는 null. */
export function normalizeServerUrl(value: string): string | null {
  const text = value.trim();
  const m = /^(https?):\/\/([^\s/?#]+)((?:\/[^\s?#]*)?)$/i.exec(text);
  if (!m) return null;
  return `${m[1].toLowerCase()}://${m[2]}${m[3].replace(/\/+$/, '')}`;
}

export function normalizeCode(value: string): string {
  return value.replace(/[\s-]/g, '').toUpperCase();
}

function decode(value: string): string {
  try {
    return decodeURIComponent(value.replace(/\+/g, ' '));
  } catch {
    return value;
  }
}

/** QR 글자를 읽는다. 형식이 맞지 않으면 null. */
export function parsePairingUri(uri: string): PairingInput | null {
  const m = SCHEME.exec(uri.trim());
  if (!m) return null;
  const params: Record<string, string> = {};
  for (const part of m[1].split('&')) {
    const eq = part.indexOf('=');
    if (eq <= 0) continue;
    params[decode(part.slice(0, eq))] = decode(part.slice(eq + 1));
  }
  const server = normalizeServerUrl(params.server ?? '');
  const code = normalizeCode(params.code ?? '');
  if (!server || !/^[A-Z0-9]{8}$/.test(code)) return null;
  return { server, code };
}

/** 서버 주소와 코드를 손으로 입력한 경우의 검사. */
export function pairingFromInput(server: string, code: string): PairingInput | null {
  const url = normalizeServerUrl(server);
  const normalized = normalizeCode(code);
  if (!url || !/^[A-Z0-9]{8}$/.test(normalized)) return null;
  return { server: url, code: normalized };
}
