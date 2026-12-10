import {BookingProgress} from './customer-window';
import {useEffect, useRef, useState} from 'react';
import {ApiError, customerApi, customerPost} from './api';
import {resourceId, slotQuery} from './transport';
import type {ResourceId} from './transport';
import {CustomerRescheduling} from './customer-rescheduling';
import {personalBookingPage} from './booking-link';

type Service = {service_id: ResourceId; name: string};
export type Staff = {staff_id: ResourceId; staff_name: string};
type Slot = {start_datetime: string; end_datetime: string};
type Item = {service_id: ResourceId; service_name: string; duration_minutes: number; price: string};
type Quote = Slot & {staff_id: ResourceId; staff_name: string; items: Item[]; total_duration_minutes: number; total_price: string; currency: 'ILS'};
type Appointment = Quote & {appointment_id: ResourceId; status: 'BOOKED' | 'COMPLETED' | 'CANCELLED' | 'NO_SHOW'};
type Alternative = Quote & {option_id: string; priority_group: 1 | 2 | 3 | 4};
type Search = {requested_availability: {available: boolean; quote: Quote | null};
  alternatives: {search_id: string | null; options: Alternative[]} | null};
type Alternatives = {searchId: string; requested: string; options: Alternative[]};
type Review = {quote: Quote; alternative?: {results: Alternatives; optionId: string}};
type Checkout = {kind: 'choose' | 'quoting' | 'saving'} | ({kind: 'review'} & Review) |
  {kind: 'options'; results: Alternatives} |
  {kind: 'conflict' | 'error' | 'uncertain'; message: string; alternativeRetry?: string};
type Action = {kind: 'search'; start: string; alternatives: boolean} | {kind: 'book'; review: Review};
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

function useCustomerRead<T>(slug: string, path: string, onSessionLost: () => void, revision = 0): Load<T> {
  const [result, setResult] = useState<{revision: number; load: Load<T>}>();
  useEffect(() => {
    const controller = new AbortController();
    customerApi<T>(slug, path, controller.signal).then(
      data => { if (!controller.signal.aborted) setResult({revision, load: {status: 'ready', data}}); },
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
          : code === 'CUSTOMER_BOOKING_NOT_OPEN' ? 'המספרה עדיין לא פתחה את ההזמנות ללקוחות.'
          : 'לא ניתן לטעון את המידע.';
        setResult({revision, load: {status: 'error', message}});
      },
    );
    return () => controller.abort();
  }, [slug, path, onSessionLost, revision]);
  return result?.revision === revision ? result.load : {status: 'loading'};
}

function Status({load}: {load: Load<unknown>}) {
  if (load.status === 'loading') return <p role="status">טוענים…</p>;
  if (load.status === 'error') return <p role="alert">{load.message}</p>;
  return null;
}

const priorityLabels = {
  1: 'אותו ספר באותו יום', 2: 'ספר אחר באותו יום',
  3: 'אותו ספר ביום אחר', 4: 'ספר אחר ביום אחר',
};

const alternativesPageSize = 8;

function AlternativeOptions({results, onSelect}: {results: Alternatives; onSelect: (option: Alternative) => void}) {
  const [limit, setLimit] = useState(alternativesPageSize);
  const heading = useRef<HTMLHeadingElement>(null);
  const firstNewOption = useRef<HTMLButtonElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  useEffect(() => { firstNewOption.current?.focus(); }, [limit]);
  return <section aria-labelledby="alternative-heading">
    <h3 id="alternative-heading" ref={heading} tabIndex={-1}>חלופות לשעה שביקשתם</h3>
    <p>המועד {startsAt(results.requested)} אינו זמין. בחירה בחלופה עדיין לא קובעת תור.</p>
    <ol className="alternative-list">
      {results.options.slice(0, limit).map((option, index) => <li className="booking-summary" key={option.option_id}>
        <p>{priorityLabels[option.priority_group]}</p>
        <p><bdi>{option.staff_name}</bdi> · {startsAt(option.start_datetime)}</p>
        <p><strong><bdi>{option.total_price} ₪</bdi> · {option.total_duration_minutes} דקות</strong></p>
        <button type="button" ref={index === limit - alternativesPageSize && limit > alternativesPageSize ? firstNewOption : undefined}
          aria-label={'לבחירת חלופה: ' + option.staff_name + ', ' +
          option.start_datetime.slice(0, 10) + ' ' + clockLabel(option.start_datetime)} onClick={() => onSelect(option)}>
          לבחירת חלופה
        </button>
      </li>)}
    </ol>
    {limit < results.options.length && <button type="button" onClick={() => setLimit(limit + alternativesPageSize)}>חלופות נוספות</button>}
  </section>;
}

function Times({slug, query, date, onSessionLost, csrfToken, onBooked, onBusy, onUncertain, onBookingGuard, staffId, services, onRefresh, openHistory, personal}:
  BookingProps & {query: string; date: string; staffId: ResourceId; services: ResourceId[]; onRefresh: () => void; openHistory: () => void; personal: boolean}) {
  const result = useCustomerRead<{slots: Slot[]}>(slug, '/available-slots?' + query, onSessionLost);
  const [selection, setSelection] = useState('');
  const [preferred, setPreferred] = useState('');
  const [checkout, setCheckout] = useState<Checkout>({kind: 'choose'});
  const active = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => () => {
    const controller = active.current;
    if (!controller) return;
    active.current = null;
    controller.abort();
    // The busy lock belongs to this view's request. The separate booking
    // guard must survive an interrupted write until history is checked.
    onBusy(false);
  }, [onBusy]);
  useEffect(() => { if (checkout.kind === 'review') heading.current?.focus(); }, [checkout.kind]);

  function request(start: string) {
    return {service_ids: services, staff_selection: {type: 'SPECIFIC', staff_id: staffId}, start_datetime: start};
  }
  async function run(action: Action) {
    if (active.current || checkout.kind === 'uncertain') return;
    const write = action.kind === 'book';
    const start = write ? action.review.alternative?.results.requested ?? action.review.quote.start_datetime : action.start;
    const controller = new AbortController();
    active.current = controller;
    if (write) onBookingGuard(true);
    onBusy(true);
    setCheckout({kind: write ? 'saving' : 'quoting'});
    try {
      if (write) {
        const {quote, alternative} = action.review;
        const confirmation = quoteConfirmation(quote);
        const booked = alternative
          ? await customerPost<Appointment>(slug, '/booking-searches/' + encodeURIComponent(alternative.results.searchId) + '/selection',
            csrfToken, {option_id: alternative.optionId, confirmation}, controller.signal)
          : await customerPost<Appointment>(slug, '/appointments', csrfToken,
            {...request(quote.start_datetime), confirmation}, controller.signal);
        if (!controller.signal.aborted) {
          onBookingGuard(false);
          onBooked(booked);
        }
      } else {
        const {requested_availability: preview, alternatives} = await customerPost<Search>(slug, '/booking-searches', csrfToken,
          {...request(start), include_alternatives: action.alternatives}, controller.signal);
        if (controller.signal.aborted) return;
        const options = alternatives?.options.filter(option => !personal || option.staff_id === staffId) ?? [];
        if (preview.available && preview.quote) setCheckout({kind: 'review', quote: preview.quote});
        else if (alternatives?.search_id && options.length) setCheckout({
          kind: 'options', results: {searchId: alternatives.search_id, requested: start, options},
        });
        else setCheckout({kind: 'conflict', message: action.alternatives
          ? personal ? 'לא נמצאו חלופות אצל הספר הזה. אפשר לנסות תאריך אחר או לעבור לכל הספרים.'
            : 'לא נמצאו חלופות בטווח החיפוש. אפשר לנסות יום או איש צוות אחרים.'
          : 'השעה שבחרתם כבר לא פנויה. רעננו את השעות או חפשו חלופות.',
          alternativeRetry: action.alternatives ? undefined : start});
      }
    } catch (failure) {
      if (controller.signal.aborted) return;
      const error = failure instanceof ApiError ? failure : null;
      // An in-flight selection or an interrupted response doesn't prove the
      // appointment wasn't saved. Preserve the existing history guard.
      const uncertain = write && (!error || error.status >= 500 || error.message === 'ALTERNATIVE_SELECTION_IN_PROGRESS');
      if (write && !uncertain) onBookingGuard(false);
      if (error?.status === 401 || error?.message === 'CSRF_FAILED') onSessionLost();
      else if (uncertain) {
        onUncertain();
        setCheckout({kind: 'uncertain', message: 'לא התקבל אישור מהשרת. בדקו ב״התורים שלי״ אם התור נשמר לפני שתנסו שוב.'});
      } else if (error?.message === 'BOOKING_QUOTE_CHANGED') {
        setCheckout({kind: 'error', message: 'פרטי ההזמנה השתנו. בדקו שוב את המחיר והמשך לפני שתאשרו.',
          alternativeRetry: write && action.review.alternative ? start : undefined});
      } else if (error?.message === 'ALTERNATIVE_SEARCH_EXPIRED' || error?.message === 'ALTERNATIVE_OPTION_NOT_FOUND') {
        setCheckout({kind: 'conflict', message: 'רשימת החלופות כבר לא עדכנית. חפשו חלופות מחדש.', alternativeRetry: start});
      } else if (error?.message === 'PAST_DATETIME' || error?.message === 'MINIMUM_BOOKING_NOTICE_VIOLATION' ||
          error?.message === 'BOOKING_WINDOW_EXCEEDED') {
        setCheckout({kind: 'error', message: 'השעה המבוקשת מחוץ לטווח ההזמנות. נסו שעה או תאריך אחרים.'});
      } else if (error?.status === 409) {
        setCheckout({kind: 'conflict', message: 'אי אפשר להזמין את המועד הזה כרגע. רעננו את השעות או חפשו חלופות.',
          alternativeRetry: start});
      } else {
        setCheckout({kind: 'error', message: error?.status === 429
          ? 'חיפוש החלופות עמוס כרגע. נסו שוב בעוד כמה דקות.'
          : 'לא ניתן להשלים את הפעולה כרגע. נסו לבדוק את פרטי ההזמנה שוב.',
          alternativeRetry: !write && action.alternatives ? start : undefined});
      }
    } finally {
      if (active.current === controller) {
        active.current = null;
        onBusy(false);
      }
    }
  }
  if (result.status !== 'ready') return <>
    <BookingProgress step={2} personal={personal}/>
    <Status load={result}/>
  </>;
  const busy = checkout.kind === 'quoting' || checkout.kind === 'saving';
  const blocked = checkout.kind === 'uncertain' || checkout.kind === 'conflict';
  const slots = result.data.slots;
  const alternativeRetry = 'alternativeRetry' in checkout && checkout.alternativeRetry;
  return <>
    <BookingProgress step={checkout.kind === 'review' || checkout.kind === 'saving' || checkout.kind === 'uncertain' ? 3 : 2} personal={personal}/>
    {!slots.length && <p role="status">אין שעות פנויות לספר הזה ביום שבחרתם.</p>}
    {!!slots.length && <fieldset disabled={busy || blocked}>
      <legend>שעות זמינות</legend>
      <p>בחירת שעה אינה שומרת תור.</p>
      <div className="slots">
        {slots.map(slot => <label className="slot" key={slot.start_datetime}>
          <input type="radio" name="slot" value={slot.start_datetime} checked={selection === slot.start_datetime}
            onChange={() => { setSelection(slot.start_datetime); setPreferred(''); setCheckout({kind: 'choose'}); }}/>
          <bdi dir="ltr">{clockLabel(slot.start_datetime)}</bdi>
        </label>)}
      </div>
    </fieldset>}
    {busy && <p role="status">{checkout.kind === 'saving' ? 'שולחים את ההזמנה…' : 'בודקים זמינות ומחיר…'}</p>}
    {'message' in checkout && <p role="alert">{checkout.message}</p>}
    {checkout.kind === 'review' ? <section className="booking-summary" aria-labelledby="quote-heading">
      <h3 id="quote-heading" ref={heading} tabIndex={-1}>בדיקת פרטי התור</h3>
      <Summary quote={checkout.quote}/>
      <div className="filters">
        <button className="customer-window__primary" type="button" onClick={() => void run({kind: 'book', review: checkout})}>אישור וקביעת תור</button>
        {checkout.alternative && <button type="button" onClick={() => {
          if (checkout.alternative) setCheckout({kind: 'options', results: checkout.alternative.results});
        }}>חזרה לחלופות</button>}
      </div>
    </section> : checkout.kind !== 'options' && !!slots.length && !busy && !blocked &&
      <button className="customer-window__primary" type="button" disabled={!selection} onClick={() => void run({kind: 'search', start: selection, alternatives: false})}>
        לבדיקת מחיר ופרטי תור
      </button>}
    {checkout.kind === 'conflict' && <button type="button" onClick={onRefresh}>הצגת שעות חלופיות</button>}
    {alternativeRetry && <button type="button" onClick={() => void run({kind: 'search', start: alternativeRetry, alternatives: true})}>
      חיפוש חלופות למועד הזה
    </button>}
    {checkout.kind === 'options' && <AlternativeOptions key={checkout.results.searchId} results={checkout.results}
      onSelect={option => setCheckout({kind: 'review', quote: option, alternative: {
        results: checkout.results, optionId: option.option_id,
      }})}/>}
    {checkout.kind === 'uncertain' ? <button type="button" onClick={openHistory}>בדיקה בתורים שלי</button> :
      <form className="booking-summary" onSubmit={event => {
        event.preventDefault();
        if (!busy && /^\d{2}:\d{2}$/.test(preferred)) {
          void run({kind: 'search', start: date + 'T' + preferred + ':00', alternatives: true});
        }
      }}>
        <h3>מחפשים שעה מסוימת?</h3>
        <p>אם השעה לא פנויה אצל הספר שבחרתם, נציג תורים חלופיים עם מחיר ומשך.</p>
        <div className="filters">
          <label>שעה מועדפת<input dir="ltr" type="time" required value={preferred} disabled={busy}
            onChange={event => {setPreferred(event.target.value); setSelection(''); setCheckout({kind: 'choose'});}}/></label>
          <button disabled={busy || !preferred}>בדיקת שעה וחיפוש חלופות</button>
        </div>
      </form>}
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

function Availability({slug, services, onSessionLost, csrfToken, onBooked, busy, onBusy, onUncertain, onBookingGuard, openHistory, barber}: BookingProps & {
  services: ResourceId[]; busy: boolean; openHistory: () => void; barber?: Staff;
}) {
  const query = new URLSearchParams(services.map(id => ['service_id', id]));
  const staff = useCustomerRead<{staff: Staff[]}>(slug, '/staff?' + query, onSessionLost);
  const [selection, select] = useState<ResourceId | ''>('');
  const selected = barber?.staff_id ?? selection;
  const [date, setDate] = useState(businessToday);
  const [refresh, setRefresh] = useState(0);
  const slots = selected && /^\d{4}-\d{2}-\d{2}$/.test(date) ? slotQuery(date, selected, services) : '';
  const progress = <BookingProgress step={2} personal={!!barber}/>;
  if (staff.status !== 'ready') return <>{progress}<Status load={staff}/></>;
  if (barber && !staff.data.staff.some(member => member.staff_id === barber.staff_id)) {
    return <>{progress}<p role="status">הספר הזה לא יכול לקבל את שילוב השירותים שנבחר. אפשר לבחור שירותים אחרים.</p></>;
  }
  if (!staff.data.staff.length) return <>{progress}<p role="status">אין צוות שמתאים לשילוב השירותים שנבחר.</p></>;
  return <section aria-labelledby="availability-heading">
    <h2 id="availability-heading">{barber ? 'יום ושעה' : 'צוות ויום'}</h2>
    <div className="filters">
      {barber ? <p>אצל <bdi>{barber.staff_name}</bdi></p> : <label>איש צוות
        <select disabled={busy} value={selected} onChange={event => select(event.target.value ? resourceId(event.target.value) : '')}>
          <option value="">בחירת איש צוות</option>
          {staff.data.staff.map(item => <option key={item.staff_id} value={item.staff_id}>{item.staff_name}</option>)}
        </select>
      </label>}
      <label>תאריך
        <input disabled={busy} dir="ltr" type="date" value={date} min={businessToday()} onChange={event => setDate(event.target.value)}/>
      </label>
    </div>
    {!slots && progress}
    {slots && selected && <>
      <button type="button" disabled={busy} onClick={() => setRefresh(value => value + 1)}>רענון שעות</button>
      <Times key={slots + '&refresh=' + refresh} slug={slug} query={slots} date={date} onSessionLost={onSessionLost}
        staffId={selected} personal={!!barber} services={services} csrfToken={csrfToken} onBooked={onBooked} onBusy={onBusy} onUncertain={onUncertain} onBookingGuard={onBookingGuard}
        onRefresh={() => setRefresh(value => value + 1)} openHistory={openHistory}/>
    </>}
  </section>;
}

export function Customer({slug, availability, navigate, onSessionLost, csrfToken, needsBookingCheck, onBookingGuard, barber}: IdentityProps & {
  availability: boolean; navigate: (page: string) => void; csrfToken: string;
  needsBookingCheck: boolean; onBookingGuard: (active: boolean) => void; barber?: Staff;
}) {
  const root = barber ? personalBookingPage(barber.staff_id) : 'book';
  const catalog = useCustomerRead<{services: Service[]}>(slug, '/services' + (barber ? '?staff_id=' + barber.staff_id : ''), onSessionLost);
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
    <h2 className="customer-window__success" id="success-heading" ref={success} tabIndex={-1}>התור נקבע</h2>
    <Summary quote={booked}/>
    <a href={'/b/' + encodeURIComponent(slug) + '/appointments'}>לכל התורים שלי</a>
  </section>;
  if (catalog.status !== 'ready') return <Status load={catalog}/>;
  if (!catalog.data.services.length) return <p role="status">אין שירותים זמינים להזמנה.</p>;
  return <>
    {!availability && <BookingProgress step={1} personal={!!barber}/>}
    <h2>{barber ? <>קובעים תור אצל <bdi>{barber.staff_name}</bdi></> : 'בחירת שירותים'}</h2>
    {barber && <button type="button" disabled={busy || uncertain} onClick={() => navigate('book')}>לכל הספרים</button>}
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
    {!availability && <button className="customer-window__primary" type="button" disabled={!services.length} onClick={() => navigate(root + '/availability')}>
      {barber ? 'לבחירת יום ושעה' : 'לבחירת צוות ויום'}
    </button>}
    {availability && (services.length
      ? <Availability key={services.join(',')} slug={slug} services={services} barber={barber} onSessionLost={onSessionLost}
          csrfToken={csrfToken} onBooked={setBooked} busy={busy || uncertain} onBusy={setBusy} onUncertain={() => setUncertain(true)} onBookingGuard={onBookingGuard} openHistory={() => navigate('appointments')}/>
      : <p>בחרו שירות כדי לראות שעות פנויות.</p>)}
  </>;
}

const statuses = {BOOKED: 'נקבע', COMPLETED: 'הושלם', CANCELLED: 'בוטל', NO_SHOW: 'לא הגיעו'};
type AppointmentAction = {state: 'available' | 'contact' | 'unavailable'; version: string | null};
type HistoryAppointment = Appointment & {cancellation: AppointmentAction; rescheduling: AppointmentAction};
type History = {appointments: HistoryAppointment[]; next_before_id: ResourceId | null; has_more: boolean;
  cancellation_cutoff_hours: number; cancellation_enabled: boolean; business_contact_phone: string | null};
export function CustomerAppointments({slug, csrfToken, onSessionLost, resumeBooking}: IdentityProps & {
  csrfToken: string; resumeBooking?: () => void;
}) {
  const [before, setBefore] = useState<ResourceId | null>(null);
  return <section aria-labelledby="my-appointments">
    <h2 id="my-appointments">התורים שלי</h2>
    <AppointmentsPage key={before ?? 'first'} slug={slug} csrfToken={csrfToken} onSessionLost={onSessionLost}
      before={before} onPage={setBefore} resumeBooking={resumeBooking}/>
  </section>;
}

function AppointmentsPage({slug, csrfToken, onSessionLost, before, onPage, resumeBooking}: IdentityProps & {
  csrfToken: string; before: ResourceId | null; onPage: (id: ResourceId | null) => void; resumeBooking?: () => void;
}) {
  const [revision, setRevision] = useState(0);
  const result = useCustomerRead<History>(slug, '/appointments?limit=20' +
    (before ? '&before_id=' + encodeURIComponent(before) : ''), onSessionLost, revision);
  const [selected, select] = useState<ResourceId>();
  const [moving, setMoving] = useState<ResourceId>();
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{message: string; error: boolean}>();
  const active = useRef<AbortController | null>(null);
  const confirmationHeading = useRef<HTMLHeadingElement>(null);
  const feedbackNode = useRef<HTMLParagraphElement>(null);
  const returnFocus = useRef<HTMLButtonElement | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => { if (selected) confirmationHeading.current?.focus(); }, [selected]);
  useEffect(() => { if (feedback) feedbackNode.current?.focus(); }, [feedback]);
  const refresh = () => setRevision(current => current + 1);

  function exitConfirmation() {
    select(undefined);
    requestAnimationFrame(() => returnFocus.current?.focus());
  }

  async function cancel(item: HistoryAppointment) {
    if (active.current || selected !== item.appointment_id || item.cancellation.state !== 'available' ||
        !item.cancellation.version) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setFeedback(undefined);
    try {
      await customerPost<void>(slug, '/appointments/' + item.appointment_id + '/cancellation',
        csrfToken, {confirm: true}, controller.signal, item.cancellation.version);
      if (controller.signal.aborted) return;
      setFeedback({error: false, message: 'התור בוטל. הוא עדיין מופיע בהיסטוריה.'});
    } catch (failure) {
      if (controller.signal.aborted) return;
      if (failure instanceof ApiError && (failure.status === 401 || failure.message === 'CSRF_FAILED')) {
        onSessionLost();
        return;
      }
      const code = failure instanceof ApiError ? failure.message : '';
      setFeedback({error: true, message: code === 'CUSTOMER_CANCELLATION_CLOSED'
        ? 'חלף המועד לביטול דרך האפליקציה. כדי לבטל, פנו למספרה.'
        : failure instanceof ApiError && [404, 409, 412].includes(failure.status)
          ? 'התור השתנה. בדקו את מצבו המעודכן לפני שתנסו שוב.'
          : 'לא התקבל אישור לביטול. בדקו את מצב התור לפני שתנסו שוב.'});
    } finally {
      if (!controller.signal.aborted) {
        setBusy(false);
        select(undefined);
        refresh();
      }
      active.current = null;
    }
  }

  const data = result.status === 'ready' ? result.data : null;
  return <>
    {feedback && <p ref={feedbackNode} tabIndex={-1} role={feedback.error ? 'alert' : 'status'}>{feedback.message}</p>}
    {!data ? <><Status load={result}/>{result.status === 'error' && <button type="button" onClick={refresh}>טעינה מחדש</button>}</> : <>
      {!data.appointments.length && <p role="status">לא נמצאו תורים.</p>}
      {!resumeBooking && data.cancellation_enabled && data.appointments.some(item => item.cancellation?.state !== 'unavailable') &&
        <p>{data.cancellation_cutoff_hours > 0
          ? `אפשר לבטל באפליקציה כשנותרו לפחות ${data.cancellation_cutoff_hours} שעות לתור.`
          : 'אפשר לבטל באפליקציה כל עוד התור לא התחיל.'}</p>}
      {data.appointments.map(item => <article className="booking-summary" key={item.appointment_id}>
        <h3>תור: {statuses[item.status]}</h3><Summary quote={item}/>
        {!resumeBooking && item.cancellation?.state === 'available' && <>
          <button type="button" disabled={busy || selected !== undefined || moving !== undefined} onClick={event => {
              returnFocus.current = event.currentTarget;
              select(item.appointment_id);
            }}>ביטול תור</button>
          {selected === item.appointment_id && <section aria-labelledby="customer-cancel-heading">
            <h4 id="customer-cancel-heading" ref={confirmationHeading} tabIndex={-1}>לבטל את התור?</h4>
            <p>השעה תתפנה ובעל המספרה יקבל עדכון. אי אפשר להחזיר את התור אחרי הביטול.</p>
            <div className="filters">
              <button type="button" disabled={busy} onClick={() => void cancel(item)}>אישור ביטול תור</button>
              <button type="button" disabled={busy} onClick={exitConfirmation}>להשאיר את התור</button>
            </div>
          </section>}
        </>}
        {!resumeBooking && item.rescheduling?.state === 'available' && item.rescheduling.version && <>
          <button type="button" disabled={busy || selected !== undefined || moving !== undefined} onClick={event => {
            returnFocus.current = event.currentTarget;
            setFeedback(undefined);
            setMoving(item.appointment_id);
          }}>שינוי תור</button>
          {moving === item.appointment_id && <CustomerRescheduling slug={slug} csrfToken={csrfToken} item={item}
            version={item.rescheduling.version} onSessionLost={onSessionLost} onExit={shouldRefresh => {
              setMoving(undefined);
              if (shouldRefresh) refresh();
              else requestAnimationFrame(() => returnFocus.current?.focus());
            }} onResult={outcome => {
              setMoving(undefined);
              setFeedback(outcome);
              refresh();
            }}/>}
        </>}
        {!resumeBooking && item.rescheduling?.state === 'contact' && item.cancellation?.state !== 'contact' &&
          <p>כדי לשנות את התור, {data.business_contact_phone
            ? <a href={'tel:' + data.business_contact_phone}>התקשרו למספרה</a> : 'פנו למספרה ישירות'}.</p>}
        {!resumeBooking && item.cancellation?.state === 'contact' && <p>{item.rescheduling?.state === 'contact' ? 'כדי לשנות או לבטל את התור, ' : 'כדי לבטל את התור, '}{data.business_contact_phone
          ? <a href={'tel:' + data.business_contact_phone}>התקשרו למספרה</a>
          : 'פנו למספרה ישירות'}.</p>}
      </article>)}
      {data.has_more && data.next_before_id && <button type="button" disabled={busy || selected !== undefined || moving !== undefined}
        onClick={() => onPage(data.next_before_id)}>תורים קודמים</button>}
      {before && <button type="button" disabled={busy || selected !== undefined || moving !== undefined} onClick={() => onPage(null)}>לתורים האחרונים</button>}
      {resumeBooking && <button type="button" onClick={resumeBooking}>בדקתי את התורים, להזמנה חדשה</button>}
    </>}
  </>;
}
