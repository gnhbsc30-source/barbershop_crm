import {useEffect, useState} from 'react';
import {ApiError} from './api';
import {ownerRequest} from './owner-api';
import {useOwnerAction} from './owner-common';
import {labelDay, timeOf} from './owner-date';
import {OwnerLink} from './owner-navigation';
import type {ResourceId} from './transport';

type Panel = {cutoff_hours: number; enabled: boolean; notices: {
  appointment_id: ResourceId; start_datetime: string; cancelled_at: string;
}[]};
const path = '/customer-cancellations';

export function OwnerCancellation({slug, base, navigate, csrf, onSessionLost}: {
  slug: string; base: string; navigate: (target: string) => void; csrf: string; onSessionLost: () => void;
}) {
  const [panel, setPanel] = useState<Panel>();
  const [value, setValue] = useState<string>();
  const [loadError, setLoadError] = useState(false);
  const [feedback, setFeedback] = useState<{message: string; error: boolean}>();
  const [revision, setRevision] = useState(0);
  const {act, busy} = useOwnerAction();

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
  }, [slug, onSessionLost, revision]);

  function save() {
    if (!panel || value === undefined || !/^\d{1,4}$/.test(value) || Number(value) > 2160 ||
        Number(value) === panel.cutoff_hours) return;
    void act(async signal => {
      setFeedback(undefined);
      try {
        await ownerRequest<void>(slug, path, signal, {method: 'PATCH', csrf, payload: {cutoff_hours: Number(value)}});
        if (signal.aborted) return;
        setPanel(current => current && {...current, cutoff_hours: Number(value)});
        setValue(undefined);
        setRevision(current => current + 1);
        setFeedback({message: 'מדיניות הביטול נשמרה.', error: false});
      } catch (failure) {
        if (signal.aborted) return;
        if (failure instanceof ApiError && (failure.status === 401 || failure.message === 'CSRF_FAILED')) onSessionLost();
        else {
          setRevision(current => current + 1);
          setFeedback({message: 'לא התקבל אישור לשמירה. בדקו את ההגדרה לפני ניסיון נוסף.', error: true});
        }
      }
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
    <button type="button" disabled={busy} onClick={() => setRevision(current => current + 1)}>רענון התראות</button>
    {panel && <details>
      <summary>מדיניות ביטול ללקוחות</summary>
      {!panel.enabled && <p>ביטול עצמי כבוי למספרה זו.</p>}
      <form onSubmit={event => { event.preventDefault(); save(); }}>
        <label className="owner-stack-label">כמה שעות מראש אפשר לבטל?
          <input type="number" min="0" max="2160" step="1" required value={value ?? panel.cutoff_hours}
            disabled={busy} onChange={event => setValue(event.target.value)}/>
        </label>
        <p>לדוגמה, 4 שעות מאפשרות לבטל עד ארבע שעות לפני התור, כולל בדיוק בגבול.</p>
        <button disabled={busy || value === undefined || Number(value) === panel.cutoff_hours}>שמירת מדיניות ביטול</button>
        {feedback && <p role={feedback.error ? 'alert' : 'status'}>{feedback.message}</p>}
      </form>
    </details>}
  </section>;
}
