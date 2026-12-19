import { HttpError, NetworkError, normalizeCode, normalizeServerUrl, type PairingInput } from '@/data';

/** 입력한 서버 주소·코드의 검사. 문제가 있으면 항목별 한국어 안내를 돌려준다. */
export function validatePairingForm(server: string, code: string): { value: PairingInput | null; serverError?: string; codeError?: string } {
  const url = normalizeServerUrl(server);
  const normalized = normalizeCode(code);
  const serverError = url ? undefined : '서버 주소는 http:// 또는 https://로 시작해야 합니다.';
  const codeError = /^[A-Z0-9]{8}$/.test(normalized) ? undefined : '연결 코드는 영문·숫자 8자리입니다.';
  return { value: url && !codeError ? { server: url, code: normalized } : null, serverError, codeError };
}

/** 연결 실패를 사용자에게 보여 줄 한국어 문장으로. */
export function pairingErrorMessage(error: unknown): string {
  if (error instanceof NetworkError) return '서버에 연결할 수 없습니다. 주소와 네트워크를 확인해 주세요.';
  if (error instanceof HttpError && [400, 401, 403, 404, 409, 410].includes(error.status)) return '코드가 맞지 않거나 이미 쓰였거나 만료되었습니다. PC에서 새 코드를 만들어 주세요.';
  if (error instanceof Error && error.message) return error.message;
  return '연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.';
}
