import {apiResponse} from './api';

export function guestPost<T>(action: string, body: object, proof?: string, signal?: AbortSignal, version?: string) {
  const timeout = AbortSignal.timeout(10000);
  return apiResponse<T>('/guest-view/' + action, {method: 'POST', body: JSON.stringify(body),
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    headers: {'Content-Type': 'application/json', 'X-CSRF-Protection': '1',
      ...(proof ? {'X-CSRF-Token': proof} : {}), ...(version ? {'If-Match': version} : {})}});
}
