import {useEffect, useRef, useState} from 'react';
import type {FormEvent} from 'react';
import {ApiError} from './api';
import {catalogPath, ownerRequest} from './owner-api';
import type {Customer, CustomerChoice, Detail, Options, Quote, Slot} from './owner-api';
import {OwnerError, ownerError, useOwnerAction, useOwnerRead} from './owner-common';
import {labelDay, startAt, timeOf, validDay} from './owner-date';
import {OwnerCustomerPicker} from './owner-customers';
import {resourceId} from './transport';
import type {ResourceId} from './transport';

type Draft = {slot: Slot; choice: Customer; customerName: string; staffName: string; notes: string};
type Props = {
  slug: string; initialDay: string; csrf: string; onSessionLost: () => void;
  onBegin: () => string; onSettled: (key: string) => void; onUncertain: () => void;
  onSaved: (appointment: Detail) => void; onBack: () => void;
};

export function OwnerBooking({slug, initialDay, csrf, onSessionLost, onBegin, onSettled, onUncertain, onSaved, onBack}: Props) {
  const {act, busy} = useOwnerAction();
  const [selected, setSelected] = useState<CustomerChoice | null>(null);
  const [type, setType] = useState<Customer['type']>('EXISTING');
  const [guestName, setGuestName] = useState('');
  const [guestPhone, setGuestPhone] = useState('');
  const [notes, setNotes] = useState('');
  const [services, setServices] = useState<ResourceId[]>([]);
  const [staff, setStaff] = useState<ResourceId>();
  const [date, setDate] = useState(initialDay);
  const [time, setTime] = useState('');
  const [error, setError] = useState('');
  const [review, setReview] = useState<{draft: Draft; quote: Quote}>();
  const reviewHeading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (review) reviewHeading.current?.focus();
  }, [review]);
  const catalog = useOwnerRead<Options>(slug, catalogPath(), onSessionLost);
  const eligible = useOwnerRead<Options>(slug, services.length ? catalogPath(services) : null, onSessionLost);
  const provider = eligible.data?.staff.find(member => member.staff_id === staff);
  const name = guestName.trim();
  const phone = guestPhone.trim();
  const customerValid = type === 'EXISTING' ? !!selected : !!name && (!phone || /^\+?[0-9]{7,15}$/.test(phone));

  function requestQuote(event: FormEvent) {
    event.preventDefault();
    if (!staff || !provider || !customerValid || !validDay(date) || !/^\d\d:\d\d$/.test(time) || !services.length) return;
    const draft: Draft = {
      slot: {start_datetime: startAt(date, time), staff_id: staff, service_ids: services}, notes: notes.trim(),
      choice: type === 'EXISTING' ? {type, customer_id: selected!.customer_id} : {type, name, ...(phone ? {phone} : {})},
      customerName: type === 'EXISTING' ? selected!.name : name, staffName: provider.staff_name,
    };
    void act(async signal => {
      setError('');
      try {
        const {value} = await ownerRequest<{available: boolean; quote: Quote | null}>(slug, '/appointment-quotes', signal, {
          method: 'POST', csrf, payload: draft.slot,
        });
        if (signal.aborted) return;
        if (value.available && value.quote) setReview({draft, quote: value.quote});
        else setError('השעה שבחרתם אינה פנויה. אפשר לבחור מועד או איש צוות אחרים.');
      } catch (failure) {
        if (signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) onSessionLost();
        else setError(ownerError(failure, 'לא ניתן לבדוק זמינות ומחיר למועד הזה.'));
      }
    });
  }

  function confirm() {
    if (!review) return;
    const {draft, quote} = review;
    void act(async signal => {
      setError('');
      let attempt: string;
      try {
        attempt = onBegin();
      } catch {
        setError('לא ניתן לשמור מזהה להזמנה בלשונית הזו. לא נשלחה בקשה לקביעת תור.');
        return;
      }
      try {
        const {value} = await ownerRequest<Detail>(slug, '/appointments', signal, {method: 'POST', csrf, attempt, payload: {
          ...draft.slot, staff_id: quote.staff_id, start_datetime: quote.start_datetime,
          customer: draft.choice, notes: draft.notes || null, confirmation: quote.confirmation,
        }});
        if (signal.aborted) return;
        onSettled(attempt);
        onSaved(value);
      } catch (failure) {
        if (signal.aborted) return;
        if (failure instanceof ApiError && failure.status < 500 && failure.message !== 'BOOKING_ATTEMPT_MISMATCH') {
          onSettled(attempt);
          if (failure.status === 401) {onSessionLost(); return;}
          setReview(undefined);
          setError(ownerError(failure, 'התור לא נשמר. בדקו את הפרטים לפני ניסיון נוסף.'));
        } else onUncertain();
      }
    });
  }

  return <section className="owner-panel">
    <button type="button" disabled={busy} onClick={onBack}>חזרה ליומן</button>
    <h2>תור חדש</h2>
    {error && <OwnerError message={error}/>}
    {review ? <section className="booking-summary" aria-labelledby="owner-review-title">
      <h3 id="owner-review-title" ref={reviewHeading} tabIndex={-1}>בדיקת פרטים ואישור</h3>
      <p><bdi>{review.draft.customerName}</bdi> · <bdi>{review.draft.staffName}</bdi></p>
      <p>{labelDay(review.quote.start_datetime.slice(0, 10))} · <bdi>{timeOf(review.quote.start_datetime)}–{timeOf(review.quote.end_datetime)}</bdi></p>
      <ol>{review.quote.confirmation.items.map(item => <li key={item.service_id}>
        <bdi>{catalog.data?.services.find(service => service.service_id === item.service_id)?.name}</bdi> · {item.duration_minutes} דקות · <bdi>{item.price} ₪</bdi>
      </li>)}</ol>
      <p>סה״כ <bdi>{review.quote.confirmation.total_price} ₪</bdi> · {review.quote.confirmation.total_duration_minutes} דקות</p>
      <div className="owner-actions">
        <button type="button" disabled={busy} onClick={confirm}>אישור ושמירת תור</button>
        <button type="button" disabled={busy} onClick={() => setReview(undefined)}>חזרה לעריכה</button>
      </div>
      {busy && <p role="status">שומרים את התור…</p>}
    </section> : <>
      <fieldset>
        <legend>בחירת לקוח</legend>
        <label className="owner-stack-label">סוג לקוח<select value={type} disabled={busy} onChange={event => setType(event.target.value === 'NEW' ? 'NEW' : 'EXISTING')}>
          <option value="EXISTING">לקוח קיים</option><option value="NEW">אורח חדש</option>
        </select></label>
        {type === 'EXISTING' ? <fieldset disabled={busy}>
          <legend>פרטי לקוח קיים</legend>
          {selected && <p role="status">נבחר: <bdi>{selected.name}</bdi></p>}
          <OwnerCustomerPicker slug={slug} selection={selected} select={setSelected} onSessionLost={onSessionLost}/>
        </fieldset> : <div className="owner-controls">
          <label>שם האורח<input autoComplete="off" dir="auto" value={guestName} maxLength={100} disabled={busy} onChange={event => setGuestName(event.target.value)}/></label>
          <label>טלפון האורח (לא חובה)<input type="tel" dir="ltr" autoComplete="off" value={guestPhone} maxLength={16} disabled={busy}
            onChange={event => setGuestPhone(event.target.value)}/></label>
          {phone && !/^\+?[0-9]{7,15}$/.test(phone) && <p role="status">הזינו מספר טלפון ללא מקפים או רווחים.</p>}
        </div>}
      </fieldset>
      <form onSubmit={requestQuote}>
        <fieldset disabled={busy}><legend>שירותים לפי סדר הביצוע</legend>
          {catalog.error !== undefined ? <OwnerError message="לא ניתן לטעון את השירותים." retry={catalog.reload}/>
            : !catalog.data ? <p role="status">טוענים שירותים…</p>
            : !catalog.data.services.length ? <p role="status">אין שירותים זמינים לקביעת תור.</p>
            : catalog.data.services.map(item => <label className="option" key={item.service_id}>
              <input type="checkbox" checked={services.includes(item.service_id)} onChange={event => {
                setServices(event.target.checked ? [...services, item.service_id] : services.filter(id => id !== item.service_id));
                setStaff(undefined);
              }} disabled={services.length >= 20 && !services.includes(item.service_id)}/>
              <bdi>{item.name}</bdi>{services.includes(item.service_id) && <span>({services.indexOf(item.service_id) + 1})</span>}
            </label>)}
        </fieldset>
        {eligible.error !== undefined && <OwnerError message="לא ניתן לטעון את אנשי הצוות לשירותים שנבחרו." retry={eligible.reload}/>}
        {services.length > 0 && eligible.data?.staff.length === 0 && <p role="status">אין איש צוות שנותן את כל השירותים שנבחרו.</p>}
        <label className="owner-stack-label">איש צוות לתור<select value={staff ?? ''} required disabled={busy || !eligible.data?.staff.length}
          onChange={event => setStaff(event.target.value ? resourceId(event.target.value) : undefined)}>
          <option value="">בחרו איש צוות</option>
          {eligible.data?.staff.map(member => <option key={member.staff_id} value={member.staff_id}>{member.staff_name}</option>)}
        </select></label>
        <label className="owner-stack-label">תאריך התור<input type="date" value={date} required disabled={busy} onChange={event => setDate(event.target.value)}/></label>
        <label className="owner-stack-label">שעת התור<input type="time" value={time} required disabled={busy} onChange={event => setTime(event.target.value)}/></label>
        <label className="owner-stack-label">הערה לתור (לא חובה)<textarea value={notes} dir="auto" maxLength={2000} disabled={busy} onChange={event => setNotes(event.target.value)}/></label>
        <button disabled={busy || !customerValid || !provider || !validDay(date) || !time}>בדיקת זמינות ומחיר</button>
        {busy && <p role="status">בודקים זמינות ומחיר…</p>}
      </form>
    </>}
  </section>;
}
