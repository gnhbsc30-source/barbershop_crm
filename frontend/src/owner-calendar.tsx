import {useCallback, useLayoutEffect, useRef, useState} from 'react';
import {ApiError} from './api';
import {catalogPath, ownerRequest} from './owner-api';
import type {Appointment, CalendarPage, Options} from './owner-api';
import {labelDay, shiftDay, timeOf, validDay} from './owner-date';
import {OwnerError, ownerError, statuses, useOwnerAction, useOwnerRead} from './owner-common';
import {resourceId} from './transport';
import type {ResourceId} from './transport';
import {OwnerLink} from './owner-navigation';
import {OwnerCancellation} from './owner-cancellation';
import type {RescheduleNotice} from './owner-cancellation';

type Props = {
  slug: string; base: string; navigate: (target: string) => void; initialDay: string; today: string; csrf: string; onSessionLost: () => void;
};

export function OwnerCalendar({slug, base, navigate, initialDay, today, csrf, onSessionLost}: Props) {
  const [date, setDate] = useState(initialDay);
  const [range, setRange] = useState(1);
  const [staff, setStaff] = useState<ResourceId>();
  const [cancelled, setCancelled] = useState<ReadonlySet<ResourceId>>(() => new Set());
  const rememberCancellations = useCallback((ids: ResourceId[]) => {
    setCancelled(previous => ids.every(id => previous.has(id)) ? previous : new Set([...previous, ...ids]));
  }, []);
  const [moves, setMoves] = useState<RescheduleNotice[]>([]);
  const next = validDay(date) ? shiftDay(date, range) : '';
  // Invalidate affected cursor pages, rather than projecting an incomplete
  // server row or carrying a cursor across a reorder of the schedule.
  // Match the server's half-open overlap check, including overnight rows.
  const from = date + 'T00:00:00';
  const until = next + 'T00:00:00';
  const overlaps = (start: string, end: string) => start < until && end > from;
  const move = moves.find(notice => (!staff || notice.staff_id === staff) &&
    (overlaps(notice.previous_start, notice.previous_end) || overlaps(notice.new_start, notice.new_end)));
  const options = useOwnerRead<Options>(slug, catalogPath(), onSessionLost);
  return <section className="owner-panel" aria-labelledby="owner-calendar-title">
    <header className="owner-heading">
      <div><h2 id="owner-calendar-title">יומן תורים</h2><p>התורים של המספרה, לפי תאריך ואיש צוות.</p></div>
      <OwnerLink className="owner-link-button" base={base} target={'owner/book?date=' + (validDay(date) ? date : initialDay)}
        navigate={navigate}>קביעת תור חדש</OwnerLink>
    </header>
    <OwnerCancellation slug={slug} base={base} navigate={navigate} csrf={csrf} onSessionLost={onSessionLost}
      onNotices={rememberCancellations} onMoves={setMoves}/>
    <div className="owner-controls">
      <label>תאריך ביומן<input type="date" value={date} onChange={event => setDate(event.target.value)}/></label>
      <label>טווח תצוגה<select value={range} onChange={event => setRange(Number(event.target.value))}><option value={1}>יום</option><option value={7}>שבעה ימים</option></select></label>
      <label>סינון צוות<select value={staff ?? ''} onChange={event => setStaff(event.target.value ? resourceId(event.target.value) : undefined)}>
        <option value="">כל אנשי הצוות</option>
        {options.data?.staff.map(member => <option key={member.staff_id} value={member.staff_id}>{member.staff_name}</option>)}
      </select></label>
    </div>
    <div className="owner-actions">
      <button type="button" disabled={!validDay(date) || !validDay(shiftDay(date, -range))} onClick={() => setDate(shiftDay(date, -range))}>הקודם</button>
      <button type="button" onClick={() => {setDate(today); setRange(1);}}>היום</button>
      <button type="button" disabled={!validDay(next) || !validDay(shiftDay(next, range))} onClick={() => setDate(next)}>הבא</button>
    </div>
    {options.error !== undefined && <OwnerError message="לא ניתן לטעון את רשימת אנשי הצוות. אפשר להציג את היומן ללא סינון." retry={options.reload}/>}
    {validDay(next) ?
      <CalendarResults key={[date, next, staff].join('|')} slug={slug} base={base} navigate={navigate} date={date}
        end={next} staff={staff} cancelled={cancelled} noticeId={move?.notice_id} onSessionLost={onSessionLost}/>
      : <p role="status">בחרו תאריך תקין להצגת התורים.</p>}
  </section>;
}

type ResultsProps = {
  slug: string; base: string; navigate: (target: string) => void; date: string; end: string; staff?: ResourceId;
  cancelled: ReadonlySet<ResourceId>; onSessionLost: () => void;
};

function CalendarResults({noticeId, ...props}: ResultsProps & {noticeId?: ResourceId}) {
  const [pageVersion, setPageVersion] = useState(noticeId);
  const heading = useRef<HTMLHeadingElement>(null);
  const page = useRef<HTMLDivElement>(null);
  const pendingLink = useRef<string | undefined>(undefined);
  const {date, end} = props;

  useLayoutEffect(() => {
    if (noticeId === pageVersion) return;
    const focused = document.activeElement;
    if (focused instanceof HTMLElement && page.current?.contains(focused)) {
      pendingLink.current = focused.closest<HTMLElement>('[data-appointment-id]')?.dataset.appointmentId;
      // Keep focus on a stable element while the old cursor page disappears.
      heading.current?.focus();
    }
    setPageVersion(noticeId);
  }, [noticeId, pageVersion]);

  const restoreFocus = useCallback(() => {
    const id = pendingLink.current;
    pendingLink.current = undefined;
    // Do not take focus back if the user moved elsewhere while loading.
    if (id && document.activeElement === heading.current) {
      page.current?.querySelector<HTMLAnchorElement>(`[data-appointment-id="${CSS.escape(id)}"] a`)?.focus();
    }
  }, []);

  return <>
    <h3 ref={heading} tabIndex={-1}>{labelDay(date)}{end !== shiftDay(date, 1) && <> עד {labelDay(shiftDay(end, -1))}</>}</h3>
    <div ref={page}>
      <CalendarPageResults key={pageVersion ?? 'initial'} {...props} onSettled={restoreFocus}/>
    </div>
  </>;
}

function CalendarPageResults({slug, base, navigate, date, end, staff, cancelled, onSessionLost, onSettled}:
  ResultsProps & {onSettled: () => void}) {
  const query = new URLSearchParams({from_date: date, to_date_exclusive: end, limit: '50'});
  if (staff) query.set('staff_id', staff);
  const path = '/appointments?' + query.toString();
  const result = useOwnerRead<CalendarPage>(slug, path, onSessionLost);
  useLayoutEffect(() => {
    if (result.data || result.error !== undefined) onSettled();
  }, [result.data, result.error, onSettled]);
  const {act, busy} = useOwnerAction();
  const [pages, setPages] = useState<CalendarPage[]>([]);
  const [moreError, setMoreError] = useState('');
  const tail = pages.at(-1) ?? result.data;
  const entries = new Map<ResourceId, Appointment>();
  for (const item of [...(result.data?.appointments ?? []), ...pages.flatMap(page => page.appointments)]) entries.set(item.appointment_id, item);
  const groups = new Map<string, Appointment[]>();
  for (const item of [...entries.values()].sort((a, b) => a.start_datetime.localeCompare(b.start_datetime))) {
    const day = item.start_datetime.slice(0, 10);
    groups.set(day, [...(groups.get(day) ?? []), item]);
  }

  function more() {
    const cursor = tail?.next_cursor;
    if (!cursor) return;
    void act(async signal => {
      setMoreError('');
      try {
        const {value} = await ownerRequest<CalendarPage>(slug, path + '&cursor=' + encodeURIComponent(cursor), signal);
        if (!signal.aborted) setPages(previous => [...previous, value]);
      } catch (error) {
        if (signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) onSessionLost();
        else setMoreError(ownerError(error, 'לא ניתן לטעון תורים נוספים.'));
      }
    });
  }
  function refresh() {
    setPages([]);
    setMoreError('');
    result.reload();
  }
  return <>
    {result.error !== undefined ? <OwnerError message={ownerError(result.error, 'לא ניתן לטעון את היומן.')} retry={refresh}/>
      : !result.data ? <p role="status">טוענים את התורים…</p> : <>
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
            {/* Notices describe final, committed cancellations, including for cached pages. */}
            <span className="owner-state">{statuses[cancelled.has(item.appointment_id) ? 'CANCELLED' : item.status]}</span>
          </li>)}</ul>
        </section>)}
        <div className="owner-actions">
          <button type="button" disabled={busy} onClick={refresh}>רענון יומן</button>
          {tail?.next_cursor && <button type="button" disabled={busy} onClick={more}>טעינת תורים נוספים</button>}
        </div>
        {moreError && <OwnerError message={moreError}/>}
      </>}
  </>;
}
