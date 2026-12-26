import {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {flushSync} from 'react-dom';
import type {FormEvent} from 'react';
import {api, ApiError} from './api';
import type {Session} from './api';
import {businessDay} from './owner-date';
import {encodeJson} from './transport';
import {GuestClaim} from './guest-claim';
import type {ResourceId} from './transport';

type Catalog = {synthetic_mobile?: string; services: {service_id: ResourceId; name: string}[]};
type Terms = {items: {service_id: ResourceId; service_name: string; price: string; duration_minutes: number}[];
  total_price: string; total_duration_minutes: number; currency: 'ILS'};
type Slots = Terms & {slots: {start_datetime: string; end_datetime: string}[]};
type Receipt = {start_datetime: string | null; claim_invitation?: string; synthetic_view_link?: string};
const keyFor = (slug: string, staff: string) => 'barbershop-guest-pending:' + slug + ':' + staff;

export function pendingGuestAttempt(slug: string, staff: string) {
  try {
    const key = sessionStorage.getItem(keyFor(slug, staff));
    return key && /^[0-9a-f]{64}$/.test(key) ? key : null;
  } catch { return null; }
}

function friendly(failure: unknown) {
  if (failure instanceof ApiError) {
    if (failure.message === 'INVALID_GUEST_PHONE') return 'מספר הטלפון לא תקין. אפשר לתקן אותו ולנסות שוב.';
    if (failure.message === 'INVALID_GUEST_NAME') return 'השם לא תקין. אפשר לתקן אותו ולנסות שוב.';
    if (failure.message === 'BOOKING_QUOTE_CHANGED') return 'המחיר או משך השירות השתנו. יש לבחור שעה ולבדוק את הפרטים שוב.';
    if (failure.message === 'APPOINTMENT_UNAVAILABLE') return 'השעה כבר לא פנויה. אפשר לבחור שעה אחרת.';
    if (failure.message === 'CUSTOMER_BOOKING_NOT_OPEN') return 'כרגע אי אפשר להזמין תורים חדשים דרך הקישור.';
    if (failure.message === 'PAST_DATETIME' || failure.message === 'BOOKING_WINDOW_EXCEEDED') return 'התאריך מחוץ לטווח ההזמנות.';
    if (failure.status === 429) return 'יש עומס על מערכת ההזמנות. אפשר לנסות שוב בעוד דקה.';
    if (failure.status === 404) return 'הקישור לספר הזה לא זמין.';
    if (failure.status === 422) return 'בדקו את השם, הטלפון ופרטי התור.';
  }
  return 'לא ניתן להשלים את הפעולה כרגע.';
}

export function GuestBooking({slug, handle, name, onExit, activeSession, onSessionChanged}: {
  slug: string; handle: string; name?: string; onExit: () => void;
  activeSession: Session | null | undefined; onSessionChanged: () => void;
}) {
  const path = '/public/businesses/' + encodeURIComponent(slug) + '/barbers/' + handle + '/guest';
  const [catalog, setCatalog] = useState<Catalog>();
  const [catalogRetry, setCatalogRetry] = useState(0);
  const [services, setServices] = useState<ResourceId[]>([]);
  const today = businessDay(new Date());
  const [day, setDay] = useState(today);
  const signature = new URLSearchParams([['date', day], ...services.map(id => ['service_id', id])]).toString();
  const [schedule, setSchedule] = useState<{signature: string; slots: Slots}>();
  const [refresh, setRefresh] = useState(0);
  const [time, setTime] = useState('');
  const [pending, setPending] = useState(() => pendingGuestAttempt(slug, handle));
  const [saved, setSaved] = useState<string>();
  const [viewLink, setViewLink] = useState<string>();
  const [invitation, setInvitation] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // Deliberately keep contact input in this checkout only, never browser storage.
  const [guestName, setGuestName] = useState('');
  const [guestPhone, setGuestPhone] = useState('');
  const [fieldError, setFieldError] = useState<'name' | 'phone'>();
  const nameField = useRef<HTMLInputElement>(null);
  const phoneField = useRef<HTMLInputElement>(null);
  const [catalogError, setCatalogError] = useState('');
  const [slotError, setSlotError] = useState('');
  const inflight = useRef(false);
  const lifetime = useRef(new AbortController());
  useLayoutEffect(() => () => lifetime.current.abort(), []);
  useLayoutEffect(() => {
    if (!saved || invitation) return;
    // A receipt cannot be revalidated with an attempt key. Discard it on hide.
    const leave = () => { if (document.hidden) flushSync(onExit); };
    if (document.hidden) onExit();
    else document.addEventListener('visibilitychange', leave);
    return () => document.removeEventListener('visibilitychange', leave);
  }, [saved, invitation, onExit]);
  const reviewHeading = useRef<HTMLHeadingElement>(null);
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const selectedSlots = schedule?.signature === signature ? schedule.slots : undefined;

  useEffect(() => {
    if (pending || saved) return;
    const controller = new AbortController();
    setCatalogError('');
    api<Catalog>(path + '/services', {signal: controller.signal}).then(setCatalog, failure => {
      if (!controller.signal.aborted) setCatalogError(friendly(failure));
    });
    return () => controller.abort();
  }, [path, pending, saved, catalogRetry]);

  useEffect(() => {
    if (pending || saved || !day || !services.length) return;
    const controller = new AbortController();
    setSlotError('');
    api<Slots>(path + '/slots?' + signature, {signal: controller.signal}).then(slots => {
      if (!controller.signal.aborted) setSchedule({signature, slots});
    }, failure => {
      if (!controller.signal.aborted) setSlotError(friendly(failure));
    });
    return () => controller.abort();
  }, [path, signature, day, services, refresh, pending, saved]);

  useEffect(() => { if (time) reviewHeading.current?.focus(); }, [time]);
  useEffect(() => { if (saved || pending) resultHeading.current?.focus(); }, [saved, pending]);
  useEffect(() => {
    if (!pending && fieldError) (fieldError === 'phone' ? phoneField : nameField).current?.focus();
  }, [fieldError, pending]);

  function post<T>(endpoint: string, data: unknown) {
    return api<T>(path + endpoint, {method: 'POST', body: encodeJson(data),
      // A reload can resume an attempt without ever requesting the catalog.
      signal: endpoint === '/resolve' || catalog?.synthetic_mobile
        ? AbortSignal.any([lifetime.current.signal, AbortSignal.timeout(10000)]) : lifetime.current.signal,
      headers: {'Content-Type': 'application/json', 'X-CSRF-Protection': '1'}});
  }
  function clearPending() {
    if (lifetime.current.signal.aborted) return;
    try { sessionStorage.removeItem(keyFor(slug, handle)); } catch { /* storage can be revoked mid-flow */ }
    setPending(null);
  }
  function finish(receipt: Receipt) {
    if (lifetime.current.signal.aborted) return;
    clearPending();
    setGuestName('');
    setGuestPhone('');
    if (receipt.start_datetime) {
      setInvitation(receipt.claim_invitation);
      if (receipt.synthetic_view_link && /^\/guest-view#[0-9a-f]{64}$/.test(receipt.synthetic_view_link))
        setViewLink(receipt.synthetic_view_link);
      setSaved(receipt.start_datetime);
    } else {
      setError('הניסיון הקודם לא נשמר. אפשר לבחור שעה מחדש.');
      setTime('');
      setSchedule(undefined);
      setRefresh(value => value + 1);
    }
  }
  async function resolve() {
    if (!pending || inflight.current) return;
    inflight.current = true;
    setBusy(true);
    setError('');
    try { finish(await post<Receipt>('/resolve', {attempt_key: pending})); }
    catch (failure) {
      setError(failure instanceof DOMException && failure.name === 'TimeoutError'
        ? 'הבירור טרם הושלם. אפשר לבדוק שוב בלי להזמין תור נוסף.' : friendly(failure));
    }
    finally { inflight.current = false; setBusy(false); }
  }
  async function book(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inflight.current || pending || !selectedSlots || !selectedSlots.slots.some(slot => slot.start_datetime === time)) return;
    setFieldError(undefined);
    let key;
    try {
      key = Array.from(crypto.getRandomValues(new Uint8Array(32)), byte => byte.toString(16).padStart(2, '0')).join('');
      sessionStorage.setItem(keyFor(slug, handle), key);
    } catch {
      setError('כדי להגן על ההזמנה, יש לאפשר לדפדפן לשמור זמנית מזהה ניסיון.');
      return;
    }
    inflight.current = true;
    setBusy(true);
    setError('');
    setPending(key);
    try {
      const receipt = await post<Receipt>('/booking', {
        attempt_key: key, name: guestName, phone: guestPhone,
        start_datetime: time, service_ids: services,
        confirmation: {currency: 'ILS', total_price: selectedSlots.total_price,
          total_duration_minutes: selectedSlots.total_duration_minutes,
          items: selectedSlots.items.map(({service_id, price, duration_minutes}) => ({service_id, price, duration_minutes}))},
      });
      if (!receipt.start_datetime) throw new Error('MISSING_CONFIRMATION');
      finish(receipt);
    } catch (failure) {
      if (failure instanceof ApiError && [403, 404, 409, 413, 415, 422, 429].includes(failure.status) && failure.message !== 'GUEST_ATTEMPT_NOT_REUSABLE') {
        clearPending();
        if (failure.message === 'INVALID_GUEST_PHONE') setFieldError('phone');
        if (failure.message === 'INVALID_GUEST_NAME') setFieldError('name');
        if (failure.status === 409 || failure.status === 404) {
          setTime('');
          setSchedule(undefined);
          setRefresh(value => value + 1);
        }
        setError(friendly(failure));
      } else {
        setGuestName('');
        setGuestPhone('');
        setTime('');
        setSchedule(undefined);
        setError('לא התקבל אישור. בדקו אם התור נשמר לפני שמנסים שוב.');
      }
    } finally { inflight.current = false; setBusy(false); }
  }

  return <section aria-labelledby="guest-title">
    <h2 id="guest-title">קביעת תור בלי הרשמה{name && <> אצל <bdi>{name}</bdi></>}</h2>
    {error && <p id="guest-checkout-error" role="alert">{error}</p>}
    {saved ? <>
      <h3 tabIndex={-1} ref={resultHeading}>התור נקבע</h3>
      <p>המועד בעת ההזמנה: <bdi>{saved.slice(0, 10)} · {saved.slice(11, 16)}</bdi></p>
      {viewLink ? <>
        <p>דמו בלבד · האימות לנייד מדומה. שמרו את הקישור האישי במקום בטוח. הוא תקף עד תחילת התור; בכל חיבור חדש נדרש קוד חד־פעמי לנייד.</p>
        <a href={viewLink} referrerPolicy="no-referrer">צפייה בתור עם קוד לנייד</a>
        <button type="button" onClick={onExit}>סיום וחזרה לקישור הספר</button>
      </> : invitation ? <GuestClaim path={path} invitation={invitation}
        historyUrl={'/b/' + encodeURIComponent(slug) + '/appointments'} onExit={onExit}
        activeSession={activeSession} onSessionChanged={onSessionChanged}/> : <>
        {catalog?.synthetic_mobile || !catalog ? <p>לבירור מצב התור יש לפנות למספרה.</p>
          : <p>ההרשמה אינה חובה. חשבון יאפשר לנהל תורים עתידיים.</p>}
        <button type="button" onClick={onExit}>חזרה לקישור הספר</button>
      </>}
    </> : pending ? <>
      <h3 tabIndex={-1} ref={resultHeading}>{busy ? 'בודקים את ההזמנה…' : 'בדיקת אישור התור'}</h3>
      <button type="button" disabled={busy} onClick={resolve}>לבדוק אם התור נשמר</button>
    </> : <>
      <button type="button" onClick={onExit}>חזרה לכניסה</button>
      {catalogError ? <><p role="alert">{catalogError}</p><button type="button" onClick={() => setCatalogRetry(x => x+1)}>טעינה מחדש</button></> :
        !catalog ? <p role="status">טוענים שירותים…</p> :
        <fieldset>
          <legend>בחירת שירותים</legend>
          {catalog.services.map(service => <label key={service.service_id} className="guest-option">
            <input type="checkbox" checked={services.includes(service.service_id)}
              disabled={services.length >= 20 && !services.includes(service.service_id)}
              onChange={event => {
                setTime(''); setFieldError(undefined); setError(''); setSlotError(''); setSchedule(undefined);
                setServices(list => event.target.checked ? [...list, service.service_id] : list.filter(id => id !== service.service_id));
              }}/>
            <bdi>{service.name}</bdi>
          </label>)}
        </fieldset>}
      <label htmlFor="guest-day">תאריך</label>
      <input id="guest-day" type="date" min={today} value={day}
        onChange={event => { setTime(''); setFieldError(undefined); setError(''); setSlotError(''); setSchedule(undefined); setDay(event.target.value); }}/>
      {slotError ? <><p role="alert">{slotError}</p><button type="button" onClick={() => setRefresh(x => x+1)}>טעינה מחדש</button></> :
        day && services.length > 0 && (!selectedSlots ? <p role="status">טוענים שעות פנויות…</p> :
        !selectedSlots.slots.length ? <p role="status">אין שעות פנויות בתאריך הזה. אפשר לבחור תאריך אחר.</p> :
        <div role="group" aria-label="שעות פנויות" className="guest-times">
          {selectedSlots.slots.map(slot => <button type="button" key={slot.start_datetime}
            aria-pressed={time === slot.start_datetime} onClick={() => { setTime(slot.start_datetime); setFieldError(undefined); setError(''); }}>
            <bdi>{slot.start_datetime.slice(11, 16)}</bdi>
          </button>)}
        </div>)}
      {time && selectedSlots && <form onSubmit={book}>
        <h3 tabIndex={-1} ref={reviewHeading}>פרטי התור לאישור</h3>
        <p><bdi>{day} · {time.slice(11, 16)}</bdi></p>
        <ul>{selectedSlots.items.map(item => <li key={item.service_id}>{item.service_name}</li>)}</ul>
        <p>{selectedSlots.total_duration_minutes} דקות · <bdi>{selectedSlots.total_price} ₪</bdi></p>
        <label htmlFor="guest-name">שם</label>
        <input id="guest-name" name="guest_name" ref={nameField} required maxLength={100} autoComplete={catalog?.synthetic_mobile ? 'off' : 'name'}
          value={guestName} aria-invalid={fieldError === 'name'}
          aria-describedby={fieldError === 'name' ? 'guest-checkout-error' : undefined}
          onChange={event => { setGuestName(event.target.value); if (fieldError === 'name') { setFieldError(undefined); setError(''); } }}/>
        {catalog?.synthetic_mobile && <p>דמו בלבד. הזינו שם בדוי ואת הנייד המדומה <bdi>{catalog.synthetic_mobile}</bdi>. לא תישלח הודעה אמיתית.</p>}
        <label htmlFor="guest-phone">טלפון</label>
        <input id="guest-phone" name="guest_phone" ref={phoneField} required type="tel" dir="ltr" minLength={8} maxLength={24}
          autoComplete={catalog?.synthetic_mobile ? 'off' : 'tel'} value={guestPhone} aria-invalid={fieldError === 'phone'}
          aria-describedby={fieldError === 'phone' ? 'guest-checkout-error' : undefined}
          onChange={event => { setGuestPhone(event.target.value); if (fieldError === 'phone') { setFieldError(undefined); setError(''); } }}/>
        <button>אישור וקביעת תור</button>
      </form>}
    </>}
  </section>;
}
