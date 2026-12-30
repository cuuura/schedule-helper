/** 서버 API 클라이언트(fetch). 서버 명세: docs/qa/SYNC-PHASE2.md, server/app.py. */
import type { Bundle, ChangesReply, PushReply, ServerDevice, SnapshotReply } from './types';

export type FetchLike = (url: string, init?: { method?: string; headers?: Record<string, string>; body?: string; signal?: AbortSignal }) => Promise<{
  ok: boolean;
  status: number;
  text(): Promise<string>;
}>;

/** 401: 토큰이 무효(PC에서 연결 해제 등). 앱은 '연결 끊김' 상태로 바꾼다. */
export class AuthError extends Error {
  readonly kind = 'auth';
}
/** 서버에 닿지 못함(꺼짐·네트워크 없음·시간 초과). */
export class NetworkError extends Error {
  readonly kind = 'network';
}
export class HttpError extends Error {
  readonly kind = 'http';
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

export const REQUEST_TIMEOUT_MS = 15000;

export interface ClaimResult {
  account_id: string;
  device_id: string;
  token: string;
}

export class ServerClient {
  constructor(
    readonly baseUrl: string,
    private readonly token: string | null,
    private readonly fetchImpl: FetchLike = globalThis.fetch as unknown as FetchLike,
    private readonly timeoutMs = REQUEST_TIMEOUT_MS,
  ) {}

  private async request<T>(method: string, path: string, body?: unknown, auth = true): Promise<T> {
    // 서버 앞 프록시·Cloudflare가 기본 값(okhttp/…)을 봇으로 막으므로(403) 앱 이름을 보낸다.
    const headers: Record<string, string> = { Accept: 'application/json', 'User-Agent': 'ScheduleHelper-Mobile' };
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (auth) {
      if (!this.token) throw new AuthError('연결 토큰이 없습니다.');
      headers.Authorization = `Bearer ${this.token}`;
    }
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), this.timeoutMs) : null;
    let response;
    try {
      response = await this.fetchImpl(this.baseUrl + path, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller?.signal,
      });
    } catch (error) {
      throw new NetworkError(controller?.signal.aborted ? '서버가 응답하지 않습니다.' : '서버에 연결할 수 없습니다.');
    } finally {
      if (timer) clearTimeout(timer);
    }
    const text = await response.text();
    if (response.status === 401 && auth) throw new AuthError('연결이 해제되었습니다. 다시 연결하세요.');
    if (!response.ok) {
      let detail = `서버 오류(${response.status})`;
      try {
        const parsed = JSON.parse(text) as { detail?: unknown };
        if (typeof parsed.detail === 'string') detail = parsed.detail;
      } catch {
        /* 본문이 JSON이 아니면 기본 문구 */
      }
      throw new HttpError(response.status, detail);
    }
    try {
      return (text ? JSON.parse(text) : {}) as T;
    } catch {
      throw new HttpError(response.status, '서버 응답을 읽을 수 없습니다.');
    }
  }

  /** 연결 코드로 이 휴대폰을 등록한다(토큰 없이 부른다). */
  static claim(baseUrl: string, code: string, name: string, fetchImpl?: FetchLike): Promise<ClaimResult> {
    return new ServerClient(baseUrl, null, fetchImpl).request<ClaimResult>('POST', '/v1/pairings/claim', { code, name, kind: 'phone' }, false);
  }

  snapshot(): Promise<SnapshotReply> {
    return this.request<SnapshotReply>('GET', '/v1/snapshot');
  }
  changes(after: number): Promise<ChangesReply> {
    return this.request<ChangesReply>('GET', `/v1/changes?after=${Math.max(0, Math.floor(after))}`);
  }
  push(bundle: Bundle): Promise<PushReply> {
    return this.request<PushReply>('POST', '/v1/changes', bundle);
  }
  async devices(): Promise<ServerDevice[]> {
    return (await this.request<{ devices: ServerDevice[] }>('GET', '/v1/devices')).devices;
  }
  health(): Promise<{ status: string; version: string }> {
    return this.request('GET', '/v1/health', undefined, false);
  }
}
