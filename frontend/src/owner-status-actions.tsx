import {useEffect, useRef} from 'react';
import {ApiError} from './api';
import {ownerRequest} from './owner-api';
import type {Detail} from './owner-api';
import {ownerError, useOwnerAction} from './owner-common';
import {availableStatusActions} from './owner-status';
import type {FinalStatus} from './owner-status';

export type DetailFeedback = {kind: 'status' | 'alert'; message: string};

const actionText: Record<FinalStatus, {label: string; confirmation: string; success: string}> = {
  CANCELLED: {label: 'ביטול תור', confirmation: 'השעה תתפנה והתור יישאר בהיסטוריה.', success: 'התור בוטל.'},
  COMPLETED: {label: 'סימון הגיע', confirmation: 'התור יסומן כהושלם.', success: 'ההגעה סומנה.'},
  NO_SHOW: {label: 'סימון לא הגיע', confirmation: 'התור יסומן כלא הגיע.', success: 'סומן שהלקוח לא הגיע.'},
};

export function OwnerStatusActions({slug, path, csrf, etag, appointment, onSessionLost, reload, feedback,
  actions, choice, setChoice}: {
  slug: string; path: string; csrf: string; etag: string; appointment: Detail; onSessionLost: () => void;
  reload: () => void; feedback: (value: DetailFeedback | undefined) => void;
  actions: FinalStatus[]; choice: FinalStatus | undefined; setChoice: (value: FinalStatus | undefined) => void;
}) {
  const confirmation = useRef<HTMLHeadingElement>(null);
  const triggers = useRef<Partial<Record<FinalStatus, HTMLButtonElement | null>>>({});
  const restore = useRef<FinalStatus | undefined>(undefined);
  const {act, busy} = useOwnerAction();
  useEffect(() => {
    if (choice) confirmation.current?.focus();
    else if (restore.current) {
      (triggers.current[restore.current] ?? confirmation.current)?.focus();
      restore.current = undefined;
    }
  }, [choice]);

  function back() {
    restore.current = choice;
    setChoice(undefined);
  }

  function submit(status: FinalStatus) {
    if (!availableStatusActions(appointment.start_datetime, new Date()).includes(status)) return;
    void act(async signal => {
      feedback(undefined);
      try {
        await ownerRequest<Detail>(slug, path + '/status', signal, {method: 'PATCH', csrf, etag, payload: {status}});
        if (!signal.aborted) {
          feedback({kind: 'status', message: actionText[status].success});
          setChoice(undefined);
          reload();
        }
      } catch (error) {
        if (signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) {onSessionLost(); return;}
        const known = error instanceof ApiError && error.status < 500;
        feedback({kind: 'alert', message: known ? ownerError(error, 'לא ניתן לעדכן את מצב התור.')
          : 'לא התקבל אישור לעדכון. בדקו את מצב התור לפני ניסיון נוסף.'});
        back();
        if (!known || (error instanceof ApiError && [404, 409, 412].includes(error.status))) reload();
      }
    });
  }

  if (!choice) return <div>
    <h3 tabIndex={-1} ref={confirmation}>מצב התור</h3>
    <div className="owner-actions">
      {actions.map(status => <button key={status} type="button" ref={element => {triggers.current[status] = element;}}
        onClick={() => {feedback(undefined); setChoice(status);}}>{actionText[status].label}</button>)}
    </div>
    {actions.includes('COMPLETED') && !actions.includes('NO_SHOW') &&
      <p>אפשר לסמן ״לא הגיע״ מחמש דקות אחרי תחילת התור.</p>}
  </div>;
  return <div>
    <h3 tabIndex={-1} ref={confirmation}>אישור {actionText[choice].label}</h3>
    <p>{actionText[choice].confirmation} לא ניתן לשנות את הסימון לאחר האישור.</p>
    {!busy && !actions.includes(choice) && <p role="status">הפעולה כבר לא זמינה.</p>}
    <div className="owner-actions">
      <button type="button" disabled={busy || !actions.includes(choice)} onClick={() => submit(choice)}>אישור שינוי מצב</button>
      <button type="button" disabled={busy} onClick={back}>חזרה ללא שינוי</button>
    </div>
  </div>;
}
