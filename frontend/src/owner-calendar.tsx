import {useCallback, useLayoutEffect, useRef, useState} from 'react';
import {catalogPath} from './owner-api';
import type {Appointment, Options} from './owner-api';
import {labelDay, shiftDay, timeOf, validDay} from './owner-date';
import {OwnerError, statuses, useOwnerRead} from './owner-common';
import {resourceId} from './transport';
import type {ResourceId} from './transport';
import {OwnerLink} from './owner-navigation';
import {OwnerCancellation} from './owner-cancellation';
import {OwnerBarberLinks} from './owner-barber-links';
import {useOwnerCalendarData} from './owner-calendar-data';

export type OwnerCalendarView = {date: string; range: number; staff?: ResourceId};

type Props = {
  readOnly: boolean;
  slug: string; base: string; navigate: (target: string) => void; initialDay: string; today: string; csrf: string; onSessionLost: () => void;
  initialView?: OwnerCalendarView; onViewChange: (view: OwnerCalendarView) => void;
};

export function OwnerCalendar({readOnly, slug, base, navigate, initialDay, today, csrf, onSessionLost, initialView, onViewChange}: Props) {
  const [view, setView] = useState<OwnerCalendarView>(() => initialView ?? {date: initialDay, range: 1});
  const {date, range, staff} = view;
  function change(patch: Partial<OwnerCalendarView>) {
    const next = {...view, ...patch};
    setView(next);
    onViewChange(next);
  }
  const next = validDay(date) ? shiftDay(date, range) : '';
  const options = useOwnerRead<Options>(slug, catalogPath(), onSessionLost);
  return <section className="owner-panel" aria-labelledby="owner-calendar-title">
    <header className="owner-heading">
      <div><h2 id="owner-calendar-title">יומן תורים</h2><p>התורים של המספרה, לפי תאריך ואיש צוות.</p></div>
      {!readOnly && <OwnerLink className="owner-link-button" base={base} target={'owner/book?date=' + (validDay(date) ? date : initialDay)}
        navigate={navigate}>קביעת תור חדש</OwnerLink>}
    </header>
    {!readOnly && <OwnerCancellation slug={slug} base={base} navigate={navigate} csrf={csrf} onSessionLost={onSessionLost}/>}
    <div className="owner-controls">
      <label>תאריך ביומן<input type="date" value={date} onChange={event => change({date: event.target.value})}/></label>
      <label>טווח תצוגה<select value={range} onChange={event => change({range: Number(event.target.value)})}><option value={1}>יום</option><option value={7}>שבעה ימים</option></select></label>
      <label>סינון צוות<select value={staff ?? ''} onChange={event => change({staff: event.target.value ? resourceId(event.target.value) : undefined})}>
        <option value="">כל אנשי הצוות</option>
        {options.data?.staff.map(member => <option key={member.staff_id} value={member.staff_id}>{member.staff_name}</option>)}
      </select></label>
    </div>
    <div className="owner-actions">
      <button type="button" disabled={!validDay(date) || !validDay(shiftDay(date, -range))} onClick={() => change({date: shiftDay(date, -range)})}>הקודם</button>
      <button type="button" onClick={() => change({date: today, range: 1})}>היום</button>
      <button type="button" disabled={!validDay(next) || !validDay(shiftDay(next, range))} onClick={() => change({date: next})}>הבא</button>
    </div>
    {!readOnly && <OwnerBarberLinks base={base} slug={slug} onSessionLost={onSessionLost}/>}
    {options.error !== undefined && <OwnerError message="לא ניתן לטעון את רשימת אנשי הצוות. אפשר להציג את היומן ללא סינון." retry={options.reload}/>}
    {validDay(next) ?
      <CalendarResults key={[date, next, staff].join('|')} slug={slug} base={base} navigate={navigate} date={date}
        end={next} staff={staff} onSessionLost={onSessionLost}/>
      : <p role="status">בחרו תאריך תקין להצגת התורים.</p>}
  </section>;
}

function CalendarResults({slug, base, navigate, date, end, staff, onSessionLost}: {
  slug: string; base: string; navigate: (target: string) => void; date: string; end: string; staff?: ResourceId;
  onSessionLost: () => void;
}) {
  const query = new URLSearchParams({from_date: date, to_date_exclusive: end, limit: '50'});
  if (staff) query.set('staff_id', staff);
  const path = '/appointments?' + query.toString();
  const heading = useRef<HTMLHeadingElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const focus = useRef<{element: HTMLElement; row?: string} | null>(null);
  const captureFocus = useCallback(() => {
    const node = document.activeElement;
    focus.current = node instanceof HTMLElement && content.current?.contains(node)
      ? {element: node, row: node.closest<HTMLElement>('[data-appointment-id]')?.dataset.appointmentId}
      : null;
  }, []);
  const {pages, freshnessError, paginationError, busy, more, refresh} = useOwnerCalendarData(slug, path, onSessionLost, captureFocus);

  useLayoutEffect(() => {
    const previous = focus.current;
    focus.current = null;
    // Keep focus if it survived or the user moved it elsewhere. Reordering
    // a DOM node can make the browser blur it even if it is still connected.
    if (!previous || document.activeElement !== document.body) return;
    if (previous.element.isConnected) {
      previous.element.focus();
      return;
    }
    const replacement = previous.row
      ? content.current?.querySelector<HTMLAnchorElement>(`[data-appointment-id="${CSS.escape(previous.row)}"] a`)
      : undefined;
    (replacement ?? heading.current)?.focus();
  }, [pages]);

  const tail = pages.at(-1);
  const entries = new Map<ResourceId, Appointment>();
  for (const page of pages) for (const item of page.appointments) entries.set(item.appointment_id, item);
  const groups = new Map<string, Appointment[]>();
  for (const item of [...entries.values()].sort((a, b) => a.start_datetime.localeCompare(b.start_datetime))) {
    const day = item.start_datetime.slice(0, 10);
    groups.set(day, [...(groups.get(day) ?? []), item]);
  }

  return <>
    <h3 ref={heading} tabIndex={-1}>{labelDay(date)}{end !== shiftDay(date, 1) && <> עד {labelDay(shiftDay(end, -1))}</>}</h3>
    <div ref={content}>
    {freshnessError && <OwnerError message={freshnessError} retry={!pages.length ? refresh : undefined}/>}
    {!pages.length ? (!freshnessError && <p role="status">טוענים את התורים…</p>) : <>
        <p role="status">{entries.size ? `מוצגים ${entries.size} תורים.` : 'אין תורים בטווח שנבחר.'}</p>
        {[...groups].map(([day, appointments]) => <section key={day}>
          {groups.size > 1 && <h4>{labelDay(day)}</h4>}
          <ul className="owner-agenda">{appointments.map(item => <li key={item.appointment_id} data-appointment-id={item.appointment_id}>
            <bdi className="owner-time">{timeOf(item.start_datetime)}–{timeOf(item.end_datetime)}</bdi>
            <div><OwnerLink base={base} target={'owner/appointments/' + item.appointment_id + '?date=' + date}
                  navigate={navigate}><bdi>{item.customer_name}</bdi></OwnerLink>
              <p><bdi>{item.staff_name}</bdi> · {item.items.map(service => <bdi key={service.service_id}>{service.service_name} </bdi>)}</p>
              {groups.size === 1 && end !== shiftDay(date, 1) && <p>{labelDay(day)}</p>}
            </div>
            <span className="owner-state">{statuses[item.status]}</span>
          </li>)}</ul>
        </section>)}
        <div className="owner-actions">
          <button type="button" disabled={busy} onClick={refresh}>רענון יומן</button>
          {tail?.next_cursor && <button type="button" disabled={busy} onClick={more}>טעינת תורים נוספים</button>}
        </div>
        {paginationError && <OwnerError message={paginationError}/>}
      </>}
    </div>
  </>;
}
