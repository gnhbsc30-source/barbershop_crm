import {useEffect, useRef, useState} from 'react';
import {api, ApiError} from './api';
import {labelDay, shiftDay, timeOf, validDay} from './owner-date';
import {statuses} from './owner-common';
import {mergeStaffCalendarPage} from './staff-calendar-page';
import {StaffMove} from './staff-move';
import type {ResourceId} from './transport';

type Entry = {
  appointment_id: ResourceId;
  customer_name: string;
  start_datetime: string;
  end_datetime: string;
  status: keyof typeof statuses;
  service_names: string[];
  move_version?: string;
};
type Page = {appointments: Entry[]; next_cursor: string | null};

export function StaffCalendar({readOnly, slug, today, csrf, onSessionLost}: {readOnly: boolean; slug: string; today: string; csrf: string; onSessionLost: () => void}) {
  const [day, setDay] = useState(today);
  const [editing, setEditing] = useState<(Entry & {move_version: string})>();
  const [moveStatus, setMoveStatus] = useState('');
  const [page, setPage] = useState<Page>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const pending = useRef<AbortController | undefined>(undefined);
  const moreButton = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const focusNext = useRef<string | undefined>(undefined);

  function load(selected: string, previous?: Page) {
    if (previous && (!previous.next_cursor || pending.current)) return;
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setLoading(true);
    setError(false);
    const query = new URLSearchParams({
      from_date: selected, to_date_exclusive: shiftDay(selected, 1), limit: '25',
    });
    if (previous?.next_cursor) query.set('cursor', previous.next_cursor);
    api<Page>('/staff/appointments?' + query, {
      signal: controller.signal, headers: {'X-Barbershop-Slug': slug},
    }).then(result => {
      if (controller.signal.aborted) return;
      if (previous && document.activeElement === moreButton.current) {
        focusNext.current = result.appointments[0]?.appointment_id;
        if (!focusNext.current && !result.next_cursor) heading.current?.focus();
      }
      setPage(previous ? {...result, appointments: mergeStaffCalendarPage(previous.appointments, result.appointments)} : result);
    }).catch(failure => {
      if (controller.signal.aborted) return;
      if (failure instanceof ApiError && (failure.status === 401 || failure.status === 403)) {
        setPage(undefined);
        onSessionLost();
      } else setError(true);
    }).finally(() => {
      if (controller.signal.aborted) return;
      pending.current = undefined;
      setLoading(false);
    });
  }

  useEffect(() => {
    load(day);
    return () => { pending.current?.abort(); pending.current = undefined; };
  }, [day, slug, onSessionLost]);

  useEffect(() => {
    if (!focusNext.current) return;
    document.getElementById('staff-entry-' + focusNext.current)?.focus();
    focusNext.current = undefined;
  }, [page]);

  function select(next: string) {
    if (next === day || !validDay(next) || next > '9999-12-30') return;
    pending.current?.abort();
    pending.current = undefined;
    setPage(undefined);
    setError(false);
    setLoading(true);
    setDay(next);
  }

  return <section className="owner-panel">
    <h2 ref={heading} tabIndex={-1}>היומן שלי</h2>
    <p>התורים שלך בלבד.</p>
    {moveStatus && <p role="status">{moveStatus}</p>}
    {editing && <StaffMove slug={slug} csrf={csrf} today={today} appointment={editing} onSessionLost={onSessionLost}
      close={() => {
        const id = editing.appointment_id;
        setEditing(undefined);
        requestAnimationFrame(() => document.getElementById('staff-move-' + id)?.focus());
      }} onResult={(message, target) => {
        setEditing(undefined);
        setMoveStatus(message);
        if (target && target !== day) select(target); else {setPage(undefined); load(day);}
        requestAnimationFrame(() => heading.current?.focus());
      }}/>}
    <fieldset className="staff-calendar-controls" disabled={Boolean(editing)}>
    <div className="owner-controls">
      <button type="button" onClick={() => select(shiftDay(day, -1))} disabled={day === '0001-01-01'}>היום הקודם</button>
      <button type="button" onClick={() => select(today)}>היום</button>
      <button type="button" onClick={() => select(shiftDay(day, 1))} disabled={day === '9999-12-30'}>היום הבא</button>
      <label>בחירת תאריך<input type="date" dir="ltr" min="0001-01-01" max="9999-12-30" value={day}
        onChange={event => select(event.currentTarget.value)}/></label>
    </div>
    <h3>{labelDay(day)}</h3>
    {loading && <p role="status">טוענים תורים…</p>}
    {error && <div>
      <p role="alert">לא ניתן לטעון את {page ? 'יתר התורים' : 'היומן'} כרגע.</p>
      {!page && <button type="button" onClick={() => load(day)}>ניסיון חוזר</button>}
    </div>}
    {page?.appointments.length === 0 && !loading && !error && <p>אין לך תורים בתאריך הזה.</p>}
    {page && page.appointments.length > 0 && <ol className="staff-appointments" role="list">
      {page.appointments.map(entry => <li key={entry.appointment_id} id={'staff-entry-' + entry.appointment_id} tabIndex={-1}>
        <bdi>{timeOf(entry.start_datetime)} – {timeOf(entry.end_datetime)}</bdi>
        <strong><bdi>{entry.customer_name}</bdi></strong>
        <span>{entry.service_names.join(' · ')}</span>
        <small>{statuses[entry.status] ?? 'סטטוס לא ידוע'}</small>
        {!readOnly && entry.move_version && <button type="button" id={'staff-move-' + entry.appointment_id}
          onClick={() => {
            setMoveStatus('');
            if (entry.move_version) setEditing({...entry, move_version: entry.move_version});
          }}>הזזת תור<span className="visually-hidden">{' של ' + entry.customer_name}</span></button>}
      </li>)}
    </ol>}
    {page?.next_cursor && <button type="button" ref={moreButton} aria-disabled={loading}
      onClick={() => { if (!loading) load(day, page); }}>{error ? 'לנסות לטעון עוד שוב' : 'תורים נוספים'}</button>}
    </fieldset>
  </section>;
}
