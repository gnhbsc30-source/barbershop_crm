import {useEffect, useRef, useState} from 'react';
import {ApiError, customerApi, customerPost} from './api';
import {timeOf} from './appointment-time';
import type {ResourceId} from './transport';

type Slot = {start_datetime: string; end_datetime: string};
type Original = Slot & {
  appointment_id: ResourceId; staff_name: string; total_price: string; total_duration_minutes: number;
};
type Result = {error: boolean; message: string};
type Load = {kind: 'loading'} | {kind: 'ready'; slots: Slot[]} | {kind: 'error'; message: string};

function When({value}: {value: string}) {
  return <bdi dir="ltr">{value.slice(8, 10)}/{value.slice(5, 7)}/{value.slice(0, 4)} · {timeOf(value)}</bdi>;
}

export function CustomerRescheduling({slug, csrfToken, item, version, onSessionLost, onExit, onResult}: {
  slug: string; csrfToken: string; item: Original; version: string; onSessionLost: () => void;
  onExit: (refresh: boolean) => void; onResult: (result: Result) => void;
}) {
  const path = '/appointments/' + item.appointment_id;
  const [day, setDay] = useState(item.start_datetime.slice(0, 10));
  const [selected, setSelected] = useState('');
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{day: string; revision: number; load: Load}>();
  const [review, setReview] = useState<Slot>();
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState(false);
  const active = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const load: Load = result?.day === day && result.revision === revision ? result.load : {kind: 'loading'};

  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => { heading.current?.focus(); }, [review]);
  useEffect(() => {
    if (!day) return;
    const controller = new AbortController();
    customerApi<{slots: Slot[]}>(slug, path + '/reschedule-slots?date=' + encodeURIComponent(day), controller.signal, version)
      .then(data => {
        if (!controller.signal.aborted) setResult({day, revision, load: {kind: 'ready', slots: data.slots}});
      }, failure => {
        if (controller.signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) {
          onSessionLost();
          return;
        }
        const code = failure instanceof ApiError ? failure.message : '';
        const message = code === 'PAST_DATETIME' || code === 'BOOKING_WINDOW_EXCEEDED'
          ? 'התאריך מחוץ לטווח ההזמנות.'
          : code === 'CUSTOMER_RESCHEDULING_CLOSED'
            ? 'חלף המועד לשינוי באפליקציה. פנו למספרה.'
            : ['APPOINTMENT_VERSION_MISMATCH', 'APPOINTMENT_STATUS_FINAL', 'APPOINTMENT_NOT_FOUND'].includes(code)
              ? 'התור השתנה. חזרו לרשימת התורים ובדקו את מצבו המעודכן.'
              : ['STAFF_NOT_FOUND', 'BOOKED_SERVICE_INACTIVE'].includes(code)
                ? 'לא ניתן לשנות את התור באפליקציה כרגע. פנו למספרה.'
                : 'לא ניתן לטעון שעות כרגע. אפשר לנסות שוב.';
        setResult({day, revision, load: {kind: 'error', message}});
      });
    return () => controller.abort();
  }, [slug, path, day, version, revision, onSessionLost]);

  async function confirm() {
    if (!review || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    try {
      await customerPost<void>(slug, path + '/rescheduling', csrfToken,
        {confirm: true, start_datetime: review.start_datetime}, controller.signal, version);
      if (!controller.signal.aborted) onResult({error: false, message: 'מועד התור שונה. המועד החדש מופיע בתורים שלי.'});
    } catch (failure) {
      if (controller.signal.aborted) return;
      const error = failure instanceof ApiError ? failure : undefined;
      if (error?.status === 401 || error?.message === 'CSRF_FAILED') {
        onSessionLost();
        return;
      }
      if (error?.message === 'APPOINTMENT_UNAVAILABLE') {
        setReview(undefined);
        setSelected('');
        setConflict(true);
        setRevision(current => current + 1);
        return;
      }
      onResult({error: true, message: error?.message === 'CUSTOMER_RESCHEDULING_CLOSED'
        ? 'חלף המועד לשינוי באפליקציה. פנו למספרה.'
        : error && [404, 409, 412].includes(error.status)
          ? 'לא ניתן לשנות את התור. בדקו את מצבו המעודכן לפני ניסיון נוסף.'
          : 'לא התקבל אישור לשינוי. בדקו את המועד שמופיע בתורים שלי לפני ניסיון נוסף.'});
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  const slots = load.kind === 'ready' ? load.slots : [];
  const chosen = slots.find(slot => slot.start_datetime === selected);
  return <section aria-labelledby="customer-move-heading">
    <h4 id="customer-move-heading" ref={heading} tabIndex={-1}>{review ? 'לאשר שינוי תור?' : 'בחירת מועד חדש'}</h4>
    <p>מועד נוכחי: <When value={item.start_datetime}/></p>
    {review ? <>
      <p>מועד חדש: <When value={review.start_datetime}/></p>
      <p><bdi>{item.staff_name}</bdi> · {item.total_duration_minutes} דקות · <bdi>{item.total_price} ₪</bdi>. השירותים והמחיר נשארים ללא שינוי.</p>
      <p>התור המקורי נשאר שמור עד שהשינוי מאושר.</p>
      <div className="filters">
        <button type="button" disabled={busy} onClick={() => void confirm()}>{busy ? 'מעדכנים…' : 'אישור שינוי תור'}</button>
        <button type="button" disabled={busy} onClick={() => setReview(undefined)}>חזרה לבחירת מועד</button>
      </div>
    </> : <>
      {conflict && <p role="alert">השעה החדשה כבר לא פנויה. לא שינינו את התור המקורי.</p>}
      <div className="filters"><label>תאריך חדש
        <input type="date" value={day} onChange={event => {
          setSelected(''); setConflict(false); setRevision(current => current + 1); setDay(event.target.value);
        }}/>
      </label>
      {day && (load.kind === 'loading' ? <p role="status">טוענים שעות פנויות…</p>
        : load.kind === 'error' ? <>
          <p role="alert">{load.message}</p>
          <button type="button" onClick={() => setRevision(current => current + 1)}>רענון שעות</button>
        </> : slots.length ? <label>שעה חדשה
          <select value={selected} onChange={event => setSelected(event.target.value)}>
            <option value="">בחרו שעה</option>
            {slots.map(slot => <option key={slot.start_datetime} value={slot.start_datetime}>{timeOf(slot.start_datetime)}</option>)}
          </select>
        </label> : <p role="status">אין שעות פנויות ביום הזה. אפשר לבחור תאריך אחר.</p>)}</div>
      <div className="filters">
        <button type="button" disabled={!chosen} onClick={() => {setConflict(false); setReview(chosen);}}>לבדיקת המועד החדש</button>
        <button type="button" onClick={() => onExit(load.kind === 'error')}>חזרה בלי לשנות</button>
      </div>
    </>}
  </section>;
}
