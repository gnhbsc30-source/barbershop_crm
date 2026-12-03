import {useEffect, useRef, useState} from 'react';
import {ApiError, customerApi, customerPost} from './api';
import {resourceId, slotQuery} from './transport';
import type {ResourceId} from './transport';

type Service = {service_id: ResourceId; name: string};
type Staff = {staff_id: ResourceId; staff_name: string};
type Slot = {start_datetime: string; end_datetime: string};
type Item = {service_id: ResourceId; service_name: string; duration_minutes: number; price: string};
type Quote = Slot & {staff_id: ResourceId; staff_name: string; items: Item[]; total_duration_minutes: number; total_price: string; currency: 'ILS'};
type Appointment = Quote & {appointment_id: ResourceId; status: 'BOOKED' | 'COMPLETED' | 'CANCELLED' | 'NO_SHOW'};
type Search = {requested_availability: {available: boolean; quote: Quote | null}};
type Checkout = {kind: 'choose' | 'quoting' | 'saving'} | {kind: 'review'; quote: Quote} |
  {kind: 'conflict' | 'error' | 'uncertain'; message: string};
type IdentityProps = {slug: string; onSessionLost: () => void};
type BookingProps = IdentityProps & {csrfToken: string; onBooked: (value: Appointment) => void; onBusy: (busy: boolean) => void; onUncertain: () => void; onBookingGuard: (active: boolean) => void};

function quoteConfirmation(q: Quote) {
  return {items: q.items.map(({service_id, duration_minutes, price}) => ({service_id, duration_minutes, price})),
    total_duration_minutes: q.total_duration_minutes, total_price: q.total_price, currency: q.currency};
}

function startsAt(value: string) {
  return <bdi dir="ltr">{value.slice(8, 10)}/{value.slice(5, 7)}/{value.slice(0, 4)} · {clockLabel(value)}</bdi>;
}

function Summary({quote}: {quote: Quote}) {
  return <>
    <p><bdi>{quote.staff_name}</bdi> · {startsAt(quote.start_datetime)}</p>
    <ul>{quote.items.map(item => <li key={item.service_id}><bdi>{item.service_name}</bdi> · {item.duration_minutes} דקות · <bdi>{item.price} ₪</bdi></li>)}</ul>
    <p><strong>{quote.total_duration_minutes} דקות · סה״כ <bdi>{quote.total_price} ₪</bdi></strong></p>
  </>;
}

type Load<T> = {status: 'loading'} | {status: 'error'; message: string} | {status: 'ready'; data: T};

function useCustomerRead<T>(slug: string, path: string, onSessionLost: () => void): Load<T> {
  const [result, setResult] = useState<Load<T>>({status: 'loading'});
  useEffect(() => {
    const controller = new AbortController();
    customerApi<T>(slug, path, controller.signal).then(
      data => { if (!controller.signal.aborted) setResult({status: 'ready', data}); },
      failure => {
        if (controller.signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) {
          onSessionLost();
          return;
        }
        const code = failure instanceof ApiError ? failure.message : '';
        const message = code === 'BOOKING_WINDOW_EXCEEDED' || code === 'PAST_DATETIME'
          ? 'התאריך מחוץ לטווח ההזמנות.'
          : code === 'AVAILABLE_SLOTS_BUSY' ? 'חיפוש השעות עמוס כרגע. אפשר לרענן בעוד רגע.'
          : 'לא ניתן לטעון את המידע.';
        setResult({status: 'error', message});
      },
    );
    return () => controller.abort();
  }, [slug, path, onSessionLost]);
  return result;
}

function Status({load}: {load: Load<unknown>}) {
  if (load.status === 'loading') return <p role="status">טוענים…</p>;
  if (load.status === 'error') return <p role="alert">{load.message}</p>;
  return null;
}

function Times({slug, query, onSessionLost, csrfToken, onBooked, onBusy, onUncertain, onBookingGuard, staffId, services, onRefresh, openHistory}:
  BookingProps & {query: string; staffId: ResourceId; services: ResourceId[]; onRefresh: () => void; openHistory: () => void}) {
  const result = useCustomerRead<{slots: Slot[]}>(slug, '/available-slots?' + query, onSessionLost);
  const [selection, setSelection] = useState('');
  const [checkout, setCheckout] = useState<Checkout>({kind: 'choose'});
  const active = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => { if (checkout.kind === 'review') heading.current?.focus(); }, [checkout.kind]);

  function request(slot: string) {
    return {service_ids: services, staff_selection: {type: 'SPECIFIC', staff_id: staffId}, start_datetime: slot};
  }
  async function run(quote?: Quote) {
    if (active.current || !selection) return;
    if (quote) onBookingGuard(true);
    const controller = new AbortController();
    active.current = controller;
    onBusy(true);
    setCheckout({kind: quote ? 'saving' : 'quoting'});
    try {
      if (quote) {
        const booked = await customerPost<Appointment>(slug, '/appointments', csrfToken,
          {...request(quote.start_datetime), confirmation: quoteConfirmation(quote)}, controller.signal);
        if (!controller.signal.aborted) {
          onBookingGuard(false);
          onBooked(booked);
        }
      } else {
        const {requested_availability: preview} = await customerPost<Search>(slug, '/booking-searches', csrfToken,
          {...request(selection), include_alternatives: false}, controller.signal);
        if (controller.signal.aborted) return;
        if (preview.available && preview.quote) setCheckout({kind: 'review', quote: preview.quote});
        else setCheckout({kind: 'conflict', message: 'השעה שבחרתם כבר לא פנויה. רעננו את השעות ובחרו מועד אחר.'});
      }
    } catch (failure) {
      if (controller.signal.aborted) return;
      const error = failure instanceof ApiError ? failure : null;
      if (quote && error && error.status < 500) onBookingGuard(false);
      if (error?.status === 401 || error?.message === 'CSRF_FAILED') onSessionLost();
      else if (error?.message === 'BOOKING_QUOTE_CHANGED') {
        setCheckout({kind: 'error', message: 'פרטי ההזמנה השתנו. בדקו שוב את המחיר והמשך לפני שתאשרו.'});
      } else if (error?.status === 409 || error?.message === 'PAST_DATETIME' || error?.message === 'BOOKING_WINDOW_EXCEEDED') {
        setCheckout({kind: 'conflict', message: 'אי אפשר להזמין את המועד הזה כרגע. רעננו את השעות כדי לבחור מועד אחר.'});
      } else if (quote && (!error || error.status >= 500)) {
        onUncertain();
        setCheckout({kind: 'uncertain', message: 'לא התקבל אישור מהשרת. בדקו ב״התורים שלי״ אם התור נשמר לפני שתנסו שוב.'});
      } else {
        setCheckout({kind: 'error', message: 'לא ניתן להשלים את הפעולה כרגע. נסו לבדוק את פרטי ההזמנה שוב.'});
      }
    } finally {
      if (!controller.signal.aborted) onBusy(false);
      active.current = null;
    }
  }
  if (result.status !== 'ready') return <Status load={result}/>;
  if (!result.data.slots.length) return <p role="status">אין שעות פנויות ביום הזה. אפשר לבחור יום או איש צוות אחרים.</p>;
  const busy = checkout.kind === 'quoting' || checkout.kind === 'saving';
  const blocked = checkout.kind === 'uncertain' || checkout.kind === 'conflict';
  return <>
    <fieldset disabled={busy || blocked}>
      <legend>שעות זמינות</legend>
      <p>בחירת שעה אינה שומרת תור.</p>
      <div className="slots">
        {result.data.slots.map(slot => <label className="slot" key={slot.start_datetime}>
          <input type="radio" name="slot" value={slot.start_datetime} checked={selection === slot.start_datetime}
            onChange={() => { setSelection(slot.start_datetime); setCheckout({kind: 'choose'}); }}/>
          <bdi dir="ltr">{clockLabel(slot.start_datetime)}</bdi>
        </label>)}
      </div>
    </fieldset>
    {busy && <p role="status">{checkout.kind === 'saving' ? 'שולחים את ההזמנה…' : 'בודקים מועד ומחיר…'}</p>}
    {'message' in checkout && <p role="alert">{checkout.message}</p>}
    {checkout.kind === 'review' ? <section className="booking-summary" aria-labelledby="quote-heading">
      <h3 id="quote-heading" ref={heading} tabIndex={-1}>בדיקת פרטי התור</h3>
      <Summary quote={checkout.quote}/>
      <button type="button" onClick={() => void run(checkout.quote)}>אישור וקביעת תור</button>
    </section> : !busy && !blocked && <button type="button" disabled={!selection} onClick={() => void run()}>
      לבדיקת מחיר ופרטי תור
    </button>}
    {checkout.kind === 'conflict' && <button type="button" onClick={onRefresh}>הצגת שעות חלופיות</button>}
    {checkout.kind === 'uncertain' && <button type="button" onClick={openHistory}>בדיקה בתורים שלי</button>}
  </>;
}

function clockLabel(localTime: string) {
  const clock = localTime.slice(11, 19);
  return clock.endsWith(':00') ? clock.slice(0, 5) : clock;
}

function businessToday() {
  const formatter = new Intl.DateTimeFormat('en', {
    timeZone: 'Asia/Jerusalem', year: 'numeric', month: '2-digit', day: '2-digit',
  });
  const parts = Object.fromEntries(formatter.formatToParts().map(part => [part.type, part.value]));
  return [parts.year, parts.month, parts.day].join('-');
}

function Availability({slug, services, onSessionLost, csrfToken, onBooked, busy, onBusy, onUncertain, onBookingGuard, openHistory}: BookingProps & {
  services: ResourceId[]; busy: boolean; openHistory: () => void;
}) {
  const query = new URLSearchParams(services.map(id => ['service_id', id]));
  const staff = useCustomerRead<{staff: Staff[]}>(slug, '/staff?' + query, onSessionLost);
  const [selected, select] = useState<ResourceId | ''>('');
  const [date, setDate] = useState(businessToday);
  const [refresh, setRefresh] = useState(0);
  const slots = selected && /^\d{4}-\d{2}-\d{2}$/.test(date) ? slotQuery(date, selected, services) : '';
  if (staff.status !== 'ready') return <Status load={staff}/>;
  if (!staff.data.staff.length) return <p role="status">אין צוות שמתאים לשילוב השירותים שנבחר.</p>;
  return <section aria-labelledby="availability-heading">
    <h2 id="availability-heading">צוות ויום</h2>
    <div className="filters">
      <label>איש צוות
        <select disabled={busy} value={selected} onChange={event => select(event.target.value ? resourceId(event.target.value) : '')}>
          <option value="">בחירת איש צוות</option>
          {staff.data.staff.map(item => <option key={item.staff_id} value={item.staff_id}>{item.staff_name}</option>)}
        </select>
      </label>
      <label>תאריך
        <input disabled={busy} dir="ltr" type="date" value={date} min={businessToday()} onChange={event => setDate(event.target.value)}/>
      </label>
    </div>
    {slots && selected && <>
      <button type="button" disabled={busy} onClick={() => setRefresh(value => value + 1)}>רענון שעות</button>
      <Times key={slots + '&refresh=' + refresh} slug={slug} query={slots} onSessionLost={onSessionLost}
        staffId={selected} services={services} csrfToken={csrfToken} onBooked={onBooked} onBusy={onBusy} onUncertain={onUncertain} onBookingGuard={onBookingGuard}
        onRefresh={() => setRefresh(value => value + 1)} openHistory={openHistory}/>
    </>}
  </section>;
}

export function Customer({slug, availability, navigate, onSessionLost, csrfToken, needsBookingCheck, onBookingGuard}: IdentityProps & {
  availability: boolean; navigate: (page: string) => void; csrfToken: string;
  needsBookingCheck: boolean; onBookingGuard: (active: boolean) => void;
}) {
  const catalog = useCustomerRead<{services: Service[]}>(slug, '/services', onSessionLost);
  const [services, setServices] = useState<ResourceId[]>([]);
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [interrupted] = useState(needsBookingCheck);
  const [booked, setBooked] = useState<Appointment | null>(null);
  const success = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (booked) success.current?.focus(); }, [booked]);
  if (interrupted) return <section aria-labelledby="interrupted-heading">
    <h2 id="interrupted-heading">בדיקת הזמנה שנקטעה</h2>
    <p role="alert">לא התקבל אישור סופי. לפני הזמנה חדשה, בדקו בתורים שלי אם התור נשמר.</p>
    <button type="button" onClick={() => navigate('appointments')}>בדיקה בתורים שלי</button>
  </section>;
  if (booked) return <section className="booking-summary" aria-labelledby="success-heading">
    <h2 id="success-heading" ref={success} tabIndex={-1}>התור נקבע</h2>
    <Summary quote={booked}/>
    <a href={'/b/' + encodeURIComponent(slug) + '/appointments'}>לכל התורים שלי</a>
  </section>;
  if (catalog.status !== 'ready') return <Status load={catalog}/>;
  if (!catalog.data.services.length) return <p role="status">אין שירותים זמינים להזמנה.</p>;
  return <>
    <h2>בחירת שירותים</h2>
    <fieldset disabled={busy || uncertain}>
      <legend>שירותים להזמנה</legend>
      {catalog.data.services.map(service => <label className="option" key={service.service_id}>
        <input type="checkbox" checked={services.includes(service.service_id)}
          disabled={services.length >= 20 && !services.includes(service.service_id)}
          onChange={event => {
            const checked = event.target.checked;
            setServices(current => checked ? [...current, service.service_id] : current.filter(id => id !== service.service_id));
          }}/>
        {service.name}
      </label>)}
    </fieldset>
    {!availability && <button type="button" disabled={!services.length} onClick={() => navigate('book/availability')}>
      לבחירת צוות ויום
    </button>}
    {availability && (services.length
      ? <Availability key={services.join(',')} slug={slug} services={services} onSessionLost={onSessionLost}
          csrfToken={csrfToken} onBooked={setBooked} busy={busy || uncertain} onBusy={setBusy} onUncertain={() => setUncertain(true)} onBookingGuard={onBookingGuard} openHistory={() => navigate('appointments')}/>
      : <p>בחרו שירות כדי לראות שעות פנויות.</p>)}
  </>;
}

const statuses = {BOOKED: 'נקבע', COMPLETED: 'הושלם', CANCELLED: 'בוטל', NO_SHOW: 'לא הגיעו'};
export function CustomerAppointments({slug, onSessionLost, resumeBooking}: IdentityProps & {
  resumeBooking?: () => void;
}) {
  const [before, setBefore] = useState<ResourceId | null>(null);
  return <section aria-labelledby="my-appointments">
    <h2 id="my-appointments">התורים שלי</h2>
    <AppointmentsPage key={before ?? 'first'} slug={slug} onSessionLost={onSessionLost} before={before} onPage={setBefore} resumeBooking={resumeBooking}/>
  </section>;
}

function AppointmentsPage({slug, onSessionLost, before, onPage, resumeBooking}: IdentityProps & {
  before: ResourceId | null; onPage: (id: ResourceId | null) => void; resumeBooking?: () => void;
}) {
  const result = useCustomerRead<{appointments: Appointment[]; next_before_id: ResourceId | null; has_more: boolean}>(
    slug, '/appointments?limit=20' + (before ? '&before_id=' + encodeURIComponent(before) : ''), onSessionLost);
  if (result.status !== 'ready') return <Status load={result}/>;
  return <>
    {!result.data.appointments.length && <p role="status">לא נמצאו תורים.</p>}
    {result.data.appointments.map(item => <article className="booking-summary" key={item.appointment_id}>
      <h3>תור: {statuses[item.status]}</h3><Summary quote={item}/>
    </article>)}
    {result.data.has_more && result.data.next_before_id &&
      <button type="button" onClick={() => onPage(result.data.next_before_id)}>תורים קודמים</button>}
    {before && <button type="button" onClick={() => onPage(null)}>לתורים האחרונים</button>}
    {resumeBooking && <button type="button" onClick={resumeBooking}>בדקתי את התורים, להזמנה חדשה</button>}
  </>;
}
