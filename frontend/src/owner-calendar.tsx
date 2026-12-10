import {useCallback, useEffect, useLayoutEffect, useRef, useState} from 'react';
import {catalogPath} from './owner-api';
import type {Appointment, Options} from './owner-api';
import {businessNow, labelDay, shiftDay, timeOf, validDay} from './owner-date';
import {OwnerError, statuses, useOwnerRead} from './owner-common';
import {resourceId} from './transport';
import type {ResourceId} from './transport';
import {OwnerLink} from './owner-navigation';
import {OwnerCancellation} from './owner-cancellation';
import {OwnerBarberLinks} from './owner-barber-links';
import {useOwnerCalendarData} from './owner-calendar-data';
import './owner-calendar-design.css';

export type OwnerCalendarView = {date: string; range: number; staff?: ResourceId};

type Props = {
  slug: string; base: string; navigate: (target: string) => void; initialDay: string; today: string; csrf: string; onSessionLost: () => void;
  initialView?: OwnerCalendarView; onViewChange: (view: OwnerCalendarView) => void;
};

export function OwnerCalendar({slug, base, navigate, initialDay, today, csrf, onSessionLost, initialView, onViewChange}: Props) {
  const [view, setView] = useState<OwnerCalendarView>(() => initialView ?? {date: initialDay, range: 1});
  const {date, range, staff} = view;
  function change(patch: Partial<OwnerCalendarView>) {
    const next = {...view, ...patch};
    setView(next);
    onViewChange(next);
  }
  const next = validDay(date) ? shiftDay(date, range) : '';
  const options = useOwnerRead<Options>(slug, catalogPath(), onSessionLost);
  return <section className="owner-panel owner-calendar" aria-labelledby="owner-calendar-title">
    <header className="owner-heading">
      <div><p className="owner-calendar__eyebrow">ניהול המספרה</p><h2 id="owner-calendar-title">יומן תורים</h2><p>התורים של המספרה, לפי תאריך ואיש צוות.</p></div>
      <OwnerLink className="owner-link-button" base={base} target={'owner/book?date=' + (validDay(date) ? date : initialDay)}
        navigate={navigate}>קביעת תור חדש</OwnerLink>
    </header>
    <div className="owner-calendar__toolbar">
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
    </div>
    {options.error !== undefined && <OwnerError message="לא ניתן לטעון את רשימת אנשי הצוות. אפשר להציג את היומן ללא סינון." retry={options.reload}/>}
    {validDay(next) ?
      <CalendarResults key={[date, next, staff].join('|')} slug={slug} base={base} navigate={navigate} date={date}
        end={next} staff={staff} onSessionLost={onSessionLost}/>
      : <p role="status">בחרו תאריך תקין להצגת התורים.</p>}
    <div className="owner-calendar__tools">
      <OwnerCancellation slug={slug} base={base} navigate={navigate} csrf={csrf} onSessionLost={onSessionLost}/>
      <OwnerBarberLinks base={base} slug={slug} onSessionLost={onSessionLost}/>
    </div>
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
  const removedOverviewFocus = useRef<HTMLElement | null>(null);
  const trackOverviewFocus = useCallback((element: HTMLElement | null) => {
    if (!element) return;
    // Ref cleanup runs before React removes the focused DOM. Capture only
    // this removal, not where the owner was when a pending refresh began.
    return () => {
      const active = document.activeElement;
      if (active instanceof HTMLElement && element.contains(active)) {
        removedOverviewFocus.current = active;
      }
    };
  }, []);
  useLayoutEffect(() => {
    const removed = removedOverviewFocus.current;
    removedOverviewFocus.current = null;
    if (removed && !removed.isConnected && document.activeElement === document.body) {
      heading.current?.focus();
    }
  });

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

  const [now, setNow] = useState(() => businessNow(new Date()));
  useEffect(() => {
    const update = () => setNow(businessNow(new Date()));
    const timer = window.setInterval(update, 15_000);
    document.addEventListener('visibilitychange', update);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', update);
    };
  }, []);

  const tail = pages.at(-1);
  const entries = new Map<ResourceId, Appointment>();
  for (const page of pages) for (const item of page.appointments) entries.set(item.appointment_id, item);
  const groups = new Map<string, Appointment[]>();
  const ordered = [...entries.values()].sort((a, b) => a.start_datetime.localeCompare(b.start_datetime));
  for (const item of ordered) {
    const day = item.start_datetime.slice(0, 10);
    groups.set(day, [...(groups.get(day) ?? []), item]);
  }

  const daily = end === shiftDay(date, 1);
  const nextBooked = ordered.find(item => item.status === 'BOOKED' &&
    item.start_datetime.slice(0, 10) === date && item.start_datetime >= now);
  return <>
    {daily && pages.length > 0 && !freshnessError && <div className="owner-calendar__overview" ref={trackOverviewFocus}>
      <section className="owner-calendar__next" aria-labelledby="owner-next-title">
        <h3 id="owner-next-title">{date === now.slice(0, 10) ? 'התור הבא היום' : 'התור הבא ביום שנבחר'}</h3>
        {nextBooked ? <>
          <p className="owner-calendar__next-time"><bdi dir="ltr">{timeOf(nextBooked.start_datetime)}</bdi></p>
          <p><bdi>{nextBooked.customer_name + ' · ' + nextBooked.staff_name}</bdi></p>
          <span key={nextBooked.appointment_id} ref={trackOverviewFocus}>
            <OwnerLink base={base} target={'owner/appointments/' + nextBooked.appointment_id + '?date=' + date}
              navigate={navigate}>לפרטי התור הבא</OwnerLink>
          </span>
        </> : <p>{tail?.next_cursor ? 'טענו תורים נוספים כדי לבדוק מה התור הבא.' : 'לא נקבע תור נוסף ביום הזה.'}</p>}
      </section>
      <section className="owner-calendar__count" aria-label="סיכום היומן">
        <p className="owner-calendar__count-value">{entries.size}</p>
        <p>{tail?.next_cursor ? 'תורים שנטענו עד עכשיו' : 'תורים ביומן ביום שנבחר'}</p>
        <OwnerLink base={base} target={'owner/book?date=' + date}
          navigate={navigate}>בדיקת שעה לקביעת תור</OwnerLink>
      </section>
    </div>}
    <div className="owner-calendar__results">
      <h3 ref={heading} tabIndex={-1}>{labelDay(date)}{end !== shiftDay(date, 1) && <> עד {labelDay(shiftDay(end, -1))}</>}</h3>
      <div ref={content}>
        {freshnessError && <OwnerError message={freshnessError} retry={!pages.length ? refresh : undefined}/>}
        {!pages.length ? (!freshnessError && <p role="status">טוענים את התורים…</p>) : <>
            <p role="status">{entries.size ? `מוצגים ${entries.size} תורים.` : 'אין תורים בטווח שנבחר.'}</p>
            {[...groups].map(([day, appointments]) => <section key={day}>
              {groups.size > 1 && <h4>{labelDay(day)}</h4>}
              <ul className="owner-agenda">{appointments.map(item => <li key={item.appointment_id} data-appointment-id={item.appointment_id}>
                <bdi className="owner-time" dir="ltr">{timeOf(item.start_datetime)}–{timeOf(item.end_datetime)}</bdi>
                <div><OwnerLink base={base} target={'owner/appointments/' + item.appointment_id + '?date=' + date}
                      navigate={navigate}><bdi>{item.customer_name}</bdi></OwnerLink>
                  <p><bdi>{item.staff_name}</bdi> · {item.items.map(service => <bdi key={service.service_id}>{service.service_name} </bdi>)}</p>
                  {groups.size === 1 && end !== shiftDay(date, 1) && <p>{labelDay(day)}</p>}
                </div>
                <span className="owner-state" data-status={item.status}>{statuses[item.status]}</span>
              </li>)}</ul>
            </section>)}
            <div className="owner-actions">
              <button type="button" disabled={busy} onClick={refresh}>רענון יומן</button>
              {tail?.next_cursor && <button type="button" disabled={busy} onClick={more}>טעינת תורים נוספים</button>}
            </div>
            {paginationError && <OwnerError message={paginationError}/>}
          </>}
      </div>
    </div>
  </>;
}
