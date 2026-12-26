import {useEffect, useRef, useState} from 'react';
import {ApiError} from './api';
import {ownerRequest} from './owner-api';
import type {Appointment} from './owner-api';
import {labelDay, timeOf} from './owner-date';

export const statuses: Record<Appointment['status'], string> = {
  BOOKED: 'נקבע', COMPLETED: 'הושלם', CANCELLED: 'בוטל', NO_SHOW: 'לא הגיע',
};

export function ownerError(error: unknown, fallback: string) {
  if (!(error instanceof ApiError)) return fallback;
  const messages: Record<string, string> = {
    APPOINTMENT_UNAVAILABLE: 'השעה אינה פנויה. אפשר לבחור מועד אחר.',
    BOOKING_QUOTE_CHANGED: 'המחיר או משך השירות השתנו. יש לבדוק מחדש ולאשר את הפרטים המעודכנים.',
    APPOINTMENT_STATUS_NOT_AVAILABLE: 'הפעולה אינה זמינה בשעה זו לפי שעון המספרה.',
    APPOINTMENT_STATUS_FINAL: 'מצב התור כבר סופי ואינו ניתן לשינוי.',
    APPOINTMENT_NOT_EDITABLE: 'כבר לא ניתן להזיז את התור הזה.',
    APPOINTMENT_VERSION_MISMATCH: 'התור עודכן במקום אחר. טענו את הפרטים מחדש לפני שינוי נוסף.',
    BOOKED_SERVICE_INACTIVE: 'אחד משירותי התור אינו פעיל, ולכן לא ניתן להזיז אותו.',
    CUSTOMER_PHONE_ALREADY_EXISTS: 'המספר כבר שייך ללקוח במספרה. אפשר לאתר אותו בחיפוש לקוח קיים.',
    STAFF_NOT_FOUND: 'איש הצוות אינו זמין לבחירה.',
    SERVICE_NOT_SUPPORTED: 'איש הצוות אינו נותן את כל השירותים שנבחרו.',
    APPOINTMENT_NOT_FOUND: 'התור לא נמצא.',
  };
  return messages[error.message] ?? fallback;
}

export function useOwnerRead<T>(slug: string, path: string | null, onSessionLost: () => void, verifyScope?: (signal:AbortSignal)=>Promise<boolean>) {
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{path: string; revision: number; data?: T; headers?: Headers; error?: unknown}>();
  useEffect(() => {
    if (!path) return;
    const request = new AbortController();
    ownerRequest<T>(slug, path, request.signal).then(({value, headers}) => {
      if (!request.signal.aborted) setResult({path, revision, data: value, headers});
    }, async error => {
      if (request.signal.aborted) return;
      if (error instanceof ApiError && (error.status === 401 || (verifyScope && [403,404].includes(error.status)))) {
        setResult(undefined);onSessionLost();return;
      }
      if(verifyScope)setResult(undefined);
      if(verifyScope&&!await verifyScope(request.signal)){
        if(!request.signal.aborted){setResult(undefined);onSessionLost();}
        return;
      }
      if(!request.signal.aborted)setResult({path, revision, error});
    });
    return () => request.abort();
  }, [slug, path, revision, onSessionLost,verifyScope]);
  return {...(result?.path === path && result.revision === revision ? result : undefined),
    reload: () => setRevision(value => value + 1)};
}

// Prevent a second submission synchronously and ignore results from a disposed view.
export function useOwnerAction() {
  const request = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => () => request.current?.abort(), []);
  async function act(run: (signal: AbortSignal) => Promise<void>) {
    if (request.current) return;
    const current = new AbortController();
    request.current = current;
    setBusy(true);
    try { await run(current.signal); }
    finally {
      request.current = null;
      if (!current.signal.aborted) setBusy(false);
    }
  }
  return {act, busy};
}

export function OwnerError({message, retry}: {message: string; retry?: () => void}) {
  return <div><p role="alert">{message}</p>{retry && <button type="button" onClick={retry}>נסו שוב</button>}</div>;
}

export function AppointmentWhen({appointment}: {appointment: Appointment}) {
  return <p>{labelDay(appointment.start_datetime.slice(0, 10))} ·{' '}
    <bdi>{timeOf(appointment.start_datetime)}–{timeOf(appointment.end_datetime)}</bdi></p>;
}
