import {useEffect, useState} from 'react';
import {ApiError} from './api';
import {ownerRequest} from './owner-api';
import {useOwnerAction} from './owner-common';
import {labelDay, timeOf} from './owner-date';
import {OwnerLink} from './owner-navigation';
import type {ResourceId} from './transport';

export type RescheduleNotice = {
  notice_id: ResourceId; appointment_id: ResourceId; staff_id: ResourceId;
  previous_start: string; previous_end: string; new_start: string; new_end: string;
};
type Panel = {cutoff_hours: number; enabled: boolean; reschedule_notices: RescheduleNotice[]; notices: {
  appointment_id: ResourceId; start_datetime: string; cancelled_at: string;
}[]};
type Verification = {cutoff: number; acknowledged: boolean};
type Outcome = 'saved' | 'verified' | 'different';
const path = '/customer-cancellations';
const messages: Record<Outcome, string> = {
  saved: 'מדיניות הביטול נשמרה.',
  verified: 'השרת אישר שסף הביטול תואם לערך שהוזן.',
  different: 'הערך שהוזן לא בתוקף. סף הביטול השמור מוצג למעלה.',
};

export function OwnerCancellation({slug, base, navigate, csrf, onSessionLost, onNotices, onMoves}: {
  slug: string; base: string; navigate: (target: string) => void; csrf: string; onSessionLost: () => void;
  onNotices: (ids: ResourceId[]) => void;
  onMoves: (notices: RescheduleNotice[]) => void;
}) {
  const [panel, setPanel] = useState<Panel>();
  const [value, setValue] = useState<string>();
  const [loadError, setLoadError] = useState(false);
  const [feedback, setFeedback] = useState<Outcome | Verification>();
  const [refreshRequest, setRefreshRequest] = useState<{verification?: Verification}>({});
  const pending = typeof feedback === 'object' ? feedback : undefined;
  const policyKnown = !loadError && !pending;
  const draft = feedback === 'saved' || feedback === 'verified' ? undefined : value;
  const {act, busy} = useOwnerAction();
  const canSave = !busy && policyKnown && panel !== undefined && draft !== undefined &&
    /^\d{1,4}$/.test(draft) && Number(draft) <= 2160 && Number(draft) !== panel.cutoff_hours;

  useEffect(() => {
    let active: AbortController | undefined;
    function refresh() {
      if (active || document.visibilityState === 'hidden') return;
      const controller = new AbortController();
      active = controller;
      ownerRequest<Panel>(slug, path, controller.signal).then(({value}) => {
        if (!controller.signal.aborted) {
          setPanel(value);
          setLoadError(false);
          onNotices(value.notices.map(notice => notice.appointment_id));
          onMoves(value.reschedule_notices);
          // A read started for an earlier write cannot resolve a newer one.
          const verification = refreshRequest.verification;
          if (verification) {
            const outcome = value.cutoff_hours !== verification.cutoff ? 'different'
              : verification.acknowledged ? 'saved' : 'verified';
            setFeedback(current => current === verification ? outcome : current);
          }
        }
      }, failure => {
        if (controller.signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) onSessionLost();
        else setLoadError(true);
      }).finally(() => { active = undefined; });
    }
    refresh();
    const timer = window.setInterval(refresh, 30_000);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      active?.abort();
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [slug, onSessionLost, onNotices, onMoves, refreshRequest]);

  function save() {
    if (!canSave) return;
    const cutoff = Number(draft);
    void act(async signal => {
      setFeedback(undefined);
      let acknowledged = false;
      try {
        await ownerRequest<void>(slug, path, signal, {method: 'PATCH', csrf, payload: {cutoff_hours: cutoff}});
        acknowledged = true;
      } catch (failure) {
        if (signal.aborted) return;
        if (failure instanceof ApiError && (failure.status === 401 || failure.message === 'CSRF_FAILED')) {
          onSessionLost();
          return;
        }
      }
      if (signal.aborted) return;
      const verification = {cutoff, acknowledged};
      setFeedback(verification);
      setRefreshRequest({verification});
    });
  }

  return <section className="booking-summary" aria-labelledby="owner-cancellations-title">
    <h3 id="owner-cancellations-title">התראות על ביטולי לקוחות</h3>
    {loadError && <p role="alert">לא ניתן לעדכן את רשימת הביטולים כרגע.</p>}
    {!panel && !loadError && <p role="status">טוענים התראות…</p>}
    {panel && (panel.notices.length ? <ul>{panel.notices.map(notice => {
      const day = notice.start_datetime.slice(0, 10);
      return <li key={notice.appointment_id}>לקוח ביטל תור ב{labelDay(day)} בשעה <bdi>{timeOf(notice.start_datetime)}</bdi>.{' '}
        <OwnerLink base={base} target={'owner/appointments/' + notice.appointment_id + '?date=' + day} navigate={navigate}>פרטי התור שבוטל</OwnerLink>
      </li>;
    })}</ul> : <p>אין ביטולים מצד לקוחות.</p>)}
    {Boolean(panel?.reschedule_notices.length) && <>
      <h3>התראות על שינויי תורים</h3>
      <ul>{panel?.reschedule_notices.map(notice => {
        const previousDay = notice.previous_start.slice(0, 10);
        const newDay = notice.new_start.slice(0, 10);
        return <li key={notice.notice_id}>לקוח שינה תור: מ{labelDay(previousDay)} בשעה <bdi>{timeOf(notice.previous_start)}</bdi>{' '}
          ל{labelDay(newDay)} בשעה <bdi>{timeOf(notice.new_start)}</bdi>.{' '}
          <OwnerLink base={base} target={'owner/appointments/' + notice.appointment_id + '?date=' + newDay}
            navigate={navigate}>פרטי התור ששונה</OwnerLink>
        </li>;
      })}</ul>
    </>}
    <button type="button" disabled={busy} onClick={() => setRefreshRequest(current => ({...current}))}>רענון התראות</button>
    {panel && <details>
      <summary>מדיניות ביטול ללקוחות</summary>
      <p role="status">{busy ? 'שומרים את מדיניות הביטול…'
        : policyKnown ? `סף הביטול השמור: ${panel.cutoff_hours} שעות.`
        : 'לא ניתן לאמת כרגע את סף הביטול השמור.'}</p>
      {policyKnown && !panel.enabled && <p>ביטול עצמי כבוי למספרה זו.</p>}
      <form onSubmit={event => { event.preventDefault(); save(); }}>
        <label className="owner-stack-label">כמה שעות מראש אפשר לבטל?
          <input type="number" min="0" max="2160" step="1" required value={draft ?? panel.cutoff_hours}
            disabled={busy || Boolean(pending)} onChange={event => {
              setValue(event.target.value);
              setFeedback(undefined);
            }}/>
        </label>
        <p>אותו סף חל גם על שינוי תור. לדוגמה, 4 שעות מאפשרות לבטל או לשנות עד ארבע שעות לפני התור, כולל בדיוק בגבול.</p>
        <button disabled={!canSave}>שמירת מדיניות ביטול</button>
        {pending && <p role="status">
          {pending.acknowledged ? 'השמירה אושרה.' : 'לא התקבל אישור לשמירה.'}{' '}
          {loadError ? 'רעננו התראות כדי לבדוק את הסף לפני ניסיון נוסף.' : 'בודקים מהו הסף השמור.'}
        </p>}
        {typeof feedback === 'string' && <p role={feedback === 'different' ? 'alert' : 'status'}>{messages[feedback]}</p>}
      </form>
    </details>}
  </section>;
}
