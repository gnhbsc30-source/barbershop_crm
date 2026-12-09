import {useEffect, useRef, useState} from 'react';
import {api, ApiError} from './api';
import {useOwnerAction} from './owner-common';
import {labelDay, timeOf, validDay} from './owner-date';
import type {ResourceId} from './transport';

type Slot = {start_datetime: string; end_datetime: string};
type Entry = {appointment_id: ResourceId; start_datetime: string; move_version: string};

export function StaffMove({slug, csrf, appointment, today, close, onSessionLost, onResult}: {
  slug: string; csrf: string; appointment: Entry; today: string;
  close: () => void; onSessionLost: () => void; onResult: (message: string, day?: string) => void;
}) {
  const [day, setDay] = useState(appointment.start_datetime.slice(0, 10));
  const [slots, setSlots] = useState<Slot[]>();
  const [choice, setChoice] = useState<Slot>();
  const [error, setError] = useState('');
  const heading = useRef<HTMLHeadingElement>(null);
  const {act, busy} = useOwnerAction();
  const ready = validDay(day) && day >= today;
  const endpoint = '/staff/appointments/' + appointment.appointment_id;
  const headers = {'X-Barbershop-Slug':slug,'If-Match':appointment.move_version};

  useEffect(() => {heading.current?.focus();}, []);

  function failureMessage(failure: unknown): string | undefined {
    if (failure instanceof ApiError) {
      if (failure.status === 401 || failure.message === 'CSRF_FAILED') {
        onSessionLost();
        return '';
      }
      if (failure.status === 403) return 'הרשאת ההזזה אינה פעילה. היומן רוענן.';
      if ([404,409,412].includes(failure.status)) return 'התור או הזמינות השתנו. בודקים מחדש את היומן.';
    }
    return undefined;
  }

  function find() {
    if (!ready || busy) return;
    setError('');
    setSlots(undefined);
    setChoice(undefined);
    void act(async signal => {
      try {
        const result = await api<{slots: Slot[]}>(endpoint + '/move-slots?' + new URLSearchParams({date:day}), {signal, headers});
        if (!signal.aborted) setSlots(result.slots);
      } catch (failure) {
        if (signal.aborted) return;
        const message = failureMessage(failure);
        if (message) onResult(message);
        else if (message === undefined) setError('לא ניתן להציג שעות פנויות לתאריך הזה.');
      }
    });
  }

  function submit() {
    if (!choice || busy) return;
    const selected = choice.start_datetime;
    void act(async signal => {
      try {
        await api<void>(endpoint + '/move', {signal, method:'PATCH',
          headers:{...headers,'X-CSRF-Token':csrf,'Content-Type':'application/json'},
          body:JSON.stringify({confirm:true,start_datetime:selected})});
        if (!signal.aborted) onResult('התור הוזז.', selected.slice(0, 10));
      } catch (failure) {
        if (signal.aborted) return;
        const message = failureMessage(failure);
        if (message !== '') onResult(message ?? 'לא התקבל אישור לשינוי. בדקו ביומן לפני ניסיון נוסף.');
      }
    });
  }

  return <section className="booking-summary" aria-labelledby="staff-move-title">
    <h3 id="staff-move-title" tabIndex={-1} ref={heading}>הזזת תור</h3>
    <p>המועד הנוכחי: {labelDay(appointment.start_datetime.slice(0, 10))}, <bdi>{timeOf(appointment.start_datetime)}</bdi>.</p>
    <label>מועד חדש<input type="date" dir="ltr" min={today} value={day} disabled={busy}
      onChange={event => {setDay(event.currentTarget.value);setSlots(undefined);setChoice(undefined);setError('');}}/></label>
    <button type="button" disabled={!ready || busy} onClick={find}>בדיקת שעות פנויות</button>
    {busy && <p role="status">בודקים מול השרת…</p>}
    {error && <p role="alert">{error}</p>}
    {slots?.length === 0 && <p>אין שעות פנויות ביום הזה.</p>}
    {Boolean(slots?.length) && <div className="owner-controls" role="group" aria-label="שעות פנויות">
      {slots?.map(slot => <button key={slot.start_datetime} type="button" disabled={busy}
        aria-pressed={choice === slot} onClick={() => setChoice(slot)}><bdi>{timeOf(slot.start_datetime)}</bdi></button>)}
    </div>}
    {choice && <p>המועד החדש: {labelDay(day)}, <bdi>{timeOf(choice.start_datetime)}</bdi>.</p>}
    <div className="owner-controls">
      {choice && <button type="button" disabled={busy} onClick={submit}>אישור הזזת תור</button>}
      <button type="button" disabled={busy} onClick={close}>חזרה ליומן</button>
    </div>
  </section>;
}
