import {useState} from 'react';
import {ApiError} from './api';
import {ownerRequest} from './owner-api';
import type {ResourceId} from './transport';
import {useOwnerAction} from './owner-common';

type Resolution = {saved: true; appointment_id: ResourceId; start_datetime: string}
  | {saved: false; appointment_id: null; start_datetime: null};

const validAttempt = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;

export function ownerAttemptScope(slug: string, subject: string) {
  return 'barbershop:owner-booking:' + encodeURIComponent(slug) + ':' + encodeURIComponent(subject);
}

export function pendingOwnerAttempt(scope: string) {
  try {
    const value = sessionStorage.getItem(scope);
    return value && validAttempt.test(value) ? value : undefined;
  } catch {
    return undefined;
  }
}

export function beginOwnerAttempt(scope: string) {
  // Do not send a write unless its identifier is recoverable after a reload.
  if (sessionStorage.getItem(scope) !== null) throw new Error('OWNER_ATTEMPT_PENDING');
  const key = crypto.randomUUID();
  sessionStorage.setItem(scope, key);
  return key;
}

export function clearOwnerAttempt(scope: string, key: string) {
  try {
    if (sessionStorage.getItem(scope) === key) sessionStorage.removeItem(scope);
  } catch {
    // If a receipt is still stored, a later resolution remains safe.
  }
}

export function OwnerRecovery({slug, csrf, attempt, onSessionLost, onDone}: {
  slug: string; csrf: string; attempt: string; onSessionLost: () => void;
  onDone: (result: Resolution) => void;
}) {
  const [result, setResult] = useState<Resolution>();
  const [error, setError] = useState(false);
  const {act, busy} = useOwnerAction();

  function resolve() {
    void act(async signal => {
      setError(false);
      try {
        const {value} = await ownerRequest<Resolution>(slug, '/appointment-attempts/resolve', signal,
          {method: 'POST', csrf, attempt});
        if (!signal.aborted) setResult(value);
      } catch (failure) {
        if (signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) onSessionLost();
        else setError(true);
      }
    });
  }

  return <section className="owner-panel" aria-labelledby="owner-resolution-title">
    <h2 id="owner-resolution-title">בדיקת ניסיון הזמנה</h2>
    {!result && <p role="alert">לא התקבל אישור לניסיון ההזמנה הקודם. בדקו את התוצאה לפני שקובעים תור חדש.</p>}
    {error && <p role="alert">לא ניתן לבדוק את התוצאה כרגע. נסו לבדוק שוב לפני קביעת תור נוסף.</p>}
    {result ? <>
      <p role="status">{result.saved ? 'התור כבר נשמר. אין צורך לקבוע אותו שוב.' : 'לא נקבע תור. אפשר להתחיל הזמנה חדשה.'}</p>
      <button type="button" onClick={() => onDone(result)}>{result.saved ? 'פתיחת התור שנשמר' : 'חזרה ליומן'}</button>
    </> : <button type="button" disabled={busy} onClick={resolve}>{busy ? 'בודקים…' : 'בדיקת ניסיון ההזמנה'}</button>}
  </section>;
}
