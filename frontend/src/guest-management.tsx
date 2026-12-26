import {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {ApiError} from './api';
import {guestPost} from './guest-view-api';
import {displayMilliseconds} from './guest-display';

export type ActiveVisit = {business: string; barber: string; services: string[]; start_datetime: string;
  total_duration_minutes: number; total_price: string};
type Action = {state: 'available' | 'contact' | 'unavailable'; version: string | null};
type Preview = {start_datetime: string; cancel: Action; move: Action; cutoff_hours: number; contact_phone: string | null};
type Slot = {start_datetime: string; end_datetime: string};
export type ManagementOutcome = 'moved' | 'cancelled' | 'denied' | 'conflict' | 'unknown';

function When({value}: {value: string}) {
  return <bdi dir="ltr">{value.slice(0,10)} · {value.slice(11,16)}</bdi>;
}

export function GuestManagement({visit, proof, onOutcome, onMutation}: {
  visit: ActiveVisit; proof: string; onOutcome: (outcome: ManagementOutcome) => void;
  onMutation: (action: 'cancel' | 'move', body: object, version: string) => void;
}) {
  const [preview, setPreview] = useState<Preview>();
  const [mode, setMode] = useState<'menu' | 'cancel' | 'slots' | 'review'>('menu');
  const [day, setDay] = useState(visit.start_datetime.slice(0,10));
  const [slots, setSlots] = useState<Slot[]>();
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const active = useRef<AbortController | undefined>(undefined);
  const title = useRef<HTMLHeadingElement>(null);
  // The parent unmounts this component whenever the authorized receipt is
  // hidden, expired, replaced, or backgrounded. Never restore an in-flight
  // preview/confirmation from a previous display or session.
  useLayoutEffect(() => () => active.current?.abort(), []);
  useEffect(() => { if (preview) title.current?.focus(); }, [preview, mode]);

  function reset() {
    active.current?.abort();
    active.current = undefined;
    setPreview(undefined); setMode('menu'); setSlots(undefined); setSelected(''); setBusy(false); setError('');
  }
  function begin() {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller; setBusy(true); setError('');
    return controller;
  }
  function finish(controller: AbortController) {
    if (active.current === controller) {
      active.current = undefined;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  async function read<T>(action: string, body: object, controller: AbortController, version?: string) {
    const started = performance.now(), wall = Date.now();
    const result = await guestPost<T>(action,body,proof,controller.signal,version);
    const left = displayMilliseconds(result.headers.get('X-View-TTL-Ms'), performance.now()-started, Date.now()-wall);
    if (controller.signal.aborted || document.hidden || !Number.isFinite(left) || left <= 0)
      throw new Error('expired management response');
    return result.value;
  }
  function readFailure(failure: unknown) {
    if (failure instanceof ApiError && failure.status === 403) onOutcome('denied');
    else if (failure instanceof ApiError && [409,412].includes(failure.status)) onOutcome('conflict');
    else setError('לא ניתן לטעון את אפשרויות הניהול כרגע. אפשר לנסות שוב.');
  }
  async function open() {
    const controller = begin();
    if (!controller) return;
    try {
      const data = await read<Preview>('preview',{},controller);
      if (data.start_datetime !== visit.start_datetime) {onOutcome('conflict'); return;}
      setPreview(data);
    } catch (failure) {
      if (!controller.signal.aborted) readFailure(failure);
    } finally {finish(controller);}
  }
  async function dates(value: string) {
    const version = preview?.move.version;
    if (!version) return;
    active.current?.abort();
    active.current = undefined;
    setDay(value); setSelected(''); setSlots(undefined); setMode('slots');
    if (!value) {setBusy(false); setError('בחרו תאריך.'); return;}
    const controller = begin();
    if (!controller) return;
    try {
      const result = await read<{slots: Slot[]}>('slots',{date:value},controller,version);
      setSlots(result.slots);
    } catch (failure) {
      if (!controller.signal.aborted) readFailure(failure);
    } finally {finish(controller);}
  }
  function apply(action: 'cancel' | 'move') {
    const version = preview?.[action].version;
    if (busy || !version || (action === 'move' && (!selected || !slots?.some(slot => slot.start_datetime === selected)))) return;
    onMutation(action, {...(action === 'move' ? {start_datetime: selected} : {}), confirm: true}, version);
  }

  return <section className="booking-summary" aria-label="ניהול התור">
    {!preview ? <button type="button" disabled={busy} onClick={() => void open()}>ניהול התור</button> : <>
      <h3 ref={title} tabIndex={-1}>{mode === 'cancel' ? 'לבטל את התור?' :
        mode === 'review' ? 'לאשר שינוי תור?' : mode === 'slots' ? 'בחירת מועד חדש' : 'ניהול התור'}</h3>
      {mode === 'menu' ? <>
        <p>{preview.cutoff_hours > 0 ? `אפשר לבצע שינוי או ביטול כשנותרו לפחות ${preview.cutoff_hours} שעות לפני תחילת התור, בהתאם לכללי המספרה.` : 'אפשר לבצע שינוי או ביטול עד תחילת התור, בהתאם לכללי המספרה.'}</p>
        <div className="filters">
          {preview.move.state === 'available' && <button type="button" disabled={busy} onClick={() => void dates(visit.start_datetime.slice(0,10))}>שינוי מועד התור</button>}
          {preview.cancel.state === 'available' && <button type="button" disabled={busy} onClick={() => setMode('cancel')}>ביטול תור</button>}
        </div>
        {(preview.move.state === 'contact' || preview.cancel.state === 'contact') && <p>
          {preview.move.state === 'contact' && 'לשינוי המועד יש לפנות למספרה. '}
          {preview.cancel.state === 'contact' && 'לביטול יש לפנות למספרה. '}
          {preview.contact_phone && <a href={'tel:'+preview.contact_phone}>התקשרות למספרה</a>}
        </p>}
        <button type="button" onClick={reset} disabled={busy}>סגירת ניהול התור</button>
      </> : mode === 'cancel' ? <>
        <p>התור אצל <bdi>{visit.barber}</bdi> בתאריך <When value={visit.start_datetime}/> ישוחרר לאחר אישור הביטול.</p>
        <div className="filters">
          <button type="button" disabled={busy} onClick={() => void apply('cancel')}>אישור ביטול תור</button>
          <button type="button" disabled={busy} onClick={() => setMode('menu')}>חזרה בלי לבטל</button>
        </div>
      </> : mode === 'review' ? <>
        <p>מועד נוכחי: <When value={visit.start_datetime}/></p>
        <p>מועד חדש: <When value={selected}/></p>
        <p><bdi>{visit.barber}</bdi> · {visit.total_duration_minutes} דקות · <bdi>{visit.total_price} ₪</bdi>. השירותים והמחיר נשארים ללא שינוי.</p>
        <p>התור המקורי נשאר שמור עד אישור השינוי.</p>
        <div className="filters">
          <button type="button" disabled={busy} onClick={() => void apply('move')}>אישור שינוי תור</button>
          <button type="button" disabled={busy} onClick={() => setMode('slots')}>חזרה לבחירת שעה</button>
        </div>
      </> : <>
        <p>בחירת שעה אצל <bdi>{visit.barber}</bdi> בלבד.</p>
        <label>תאריך חדש <input type="date" value={day} onChange={event => void dates(event.target.value)}/></label>
        {slots && (slots.length ? <label>שעה חדשה <select value={selected} onChange={event => setSelected(event.target.value)}>
          <option value="">בחרו שעה</option>
          {slots.map(slot => <option key={slot.start_datetime} value={slot.start_datetime}>{slot.start_datetime.slice(11,16)}</option>)}
        </select></label> : <p>אין שעה פנויה ביום הזה. אפשר לבחור יום אחר או לפנות למספרה.</p>)}
        {busy && <p role="status">בודקים שעות פנויות…</p>}
        {error && day && <button type="button" disabled={busy} onClick={() => void dates(day)}>בדיקת שעות מחדש</button>}
        <div className="filters">
          <button type="button" disabled={busy || !selected} onClick={() => setMode('review')}>לבדיקת המועד החדש</button>
          <button type="button" disabled={busy} onClick={() => setMode('menu')}>חזרה בלי לשנות</button>
        </div>
      </>}
    </>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
