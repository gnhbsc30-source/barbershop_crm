import {decodeJson, encodeJson} from './transport';
import type {ResourceId} from './transport';

export class ApiError extends Error {
  readonly status: number;
  readonly retryAfter: number;
  readonly conflicts: string[];

  constructor(status: number, code: string, retryAfter = 0, conflicts: string[] = []) {
    super(code);
    this.status = status;
    this.retryAfter = retryAfter;
    this.conflicts = conflicts;
  }
}

export type Session = {
  principal: {role: 'CUSTOMER' | 'OWNER' | 'STAFF'; subject: string; business_id: ResourceId};
  expires_at: string;
  csrf_token: string;
};

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return (await apiResponse<T>(path, init)).value;
}

export async function apiResponse<T>(path: string, init?: RequestInit): Promise<{value: T; headers: Headers}> {
  const response = await fetch('/api/v1' + path, {...init, credentials: 'same-origin', cache: 'no-store'});
  if (response.status === 204) return {value: undefined as T, headers: response.headers};
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const retryAfter = Number(response.headers.get('Retry-After'));
    throw new ApiError(response.status, body?.error?.code ?? 'HTTP_ERROR',
      Number.isSafeInteger(retryAfter) && retryAfter > 0 ? retryAfter : 0, Array.isArray(body?.conflicts) ? body.conflicts.filter((v: unknown) => typeof v === "string") : []);
  }
  return {value: decodeJson(await response.text()) as T, headers: response.headers};
}

export function customerApi<T>(slug: string, path: string, signal: AbortSignal, version?: string): Promise<T> {
  return api<T>('/customer' + path, {signal, headers: {'X-Barbershop-Slug': slug, ...(version ? {'If-Match': version} : {})}});
}

export function customerPost<T>(slug: string, path: string, csrfToken: string, payload: unknown, signal: AbortSignal, version?: string): Promise<T> {
  return api<T>('/customer' + path, {
    method: 'POST', signal, body: encodeJson(payload),
    headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken, 'X-Barbershop-Slug': slug, ...(version ? {'If-Match': version} : {})},
  });
}

// Serialize application sign-ins across tabs when Web Locks is supported.
// The lock spans receipt of Set-Cookie, even if JSON parsing fails afterward.
export function demoSignIn(accessCode: FormDataEntryValue | null, preserveSession = false) {
  const signIn = () => api<Session>('/auth/dev-session', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-CSRF-Protection': '1'},
    body: JSON.stringify({access_code: accessCode, ...(preserveSession ? {preserve_session: true} : {})}),
  });
  return navigator.locks ? navigator.locks.request('barbershop-demo-sign-in', signIn) : signIn();
}
