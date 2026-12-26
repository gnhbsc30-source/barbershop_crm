import {OwnerCard} from './first-owner';
import {useEffect, useRef, useState} from 'react';
import type {FormEvent} from 'react';
import {ApiError} from './api';
import {ownerRequest} from './owner-api';

type Span = {day: number; start: string; end: string};
type Staff = {key: string; name: string; active: boolean; hours: Span[]; breaks: Span[]};
type Service = {key: string; name: string; active: boolean; duration: number; cents: number; staff: string[]};
type Block = {staff: string | null; reason: string; start: string; end: string};
type Configuration = {name: string; phone: string; hours: Span[]; staff: Staff[]; services: Service[]; blocks: Block[]};
type Setup = {departure_supported?: boolean; live_bookable_staff_keys?: string[]; booking_stop_supported_staff_keys?: string[]; revision: number; configuration: Configuration; open: boolean; requires_apply: boolean;
  effective_overrides: {staff_key: string; service_key: string; duration_minutes: number; price: string}[];
  policy: {booking_window_months: number; cancellation_cutoff_hours: number; allow_customer_cancel: boolean; rescheduling_cutoff_hours: number}};
const cutoff = (hours: number) => hours ? 'לפחות ' + hours + ' שעות לפני התור' : 'לפני תחילת התור';
const days = ['ראשון', 'שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת'];
const newKey = () => 'new-' + window.crypto.randomUUID().replaceAll('-', '');
const update = <T,>(rows: T[], index: number, value: T) => rows.map((row, i) => i === index ? value : row);

function Spans({title, value, onChange, weekly = false}: {
  title: string; value: Span[]; onChange: (v: Span[]) => void; weekly?: boolean;
}) {
  return <fieldset><legend>{title}</legend>
    {value.map((span, i) => <fieldset key={i}><legend>{title} {i + 1}</legend>
      <label>יום <select aria-label="יום" value={span.day} onChange={e => onChange(update(value, i, {...span, day: Number(e.target.value)}))}>
        {days.map((day, index) => <option key={day} value={index} disabled={weekly && value.some((row, at) => row.day === index && at !== i)}>{day}</option>)}
      </select></label>
      <label>משעה <input type="time" required value={span.start} onChange={e => onChange(update(value, i, {...span, start: e.target.value}))}/></label>
      <label>עד שעה <input type="time" required value={span.end} onChange={e => onChange(update(value, i, {...span, end: e.target.value}))}/></label>
      <button type="button" onClick={() => onChange(value.filter((_, index) => index !== i))}>הסרת שורה {i + 1}</button>
    </fieldset>)}
    <button type="button" disabled={value.length >= (weekly ? 7 : 21)} onClick={() => {
      const freeDay = days.findIndex((_, index) => !value.some(row => row.day === index));
      onChange([...value, {day: weekly ? freeDay : 0, start: weekly ? '09:00' : '12:00', end: weekly ? '17:00' : '12:30'}]);
    }}>הוספה ל{title}</button>
  </fieldset>;
}

function SetupNotice({error}: {error: {code:string; conflicts:string[]}}) {
  const display: Record<string, string> = {
    SETUP_REVISION_CHANGED: 'ההגדרות השתנו בחלון אחר. פתחו מחדש לפני שמירה כדי שלא לדרוס אותן.',
    SETUP_APPLY_REQUIRED: 'כדי לפתוח את הקישור יש להפעיל תחילה הגדרות תקינות.',
    SETUP_NAME_AND_PHONE_REQUIRED: 'לפני פתיחת הזמנות יש להזין שם וטלפון של המספרה.',
    SETUP_NO_BOOKABLE_TIME: 'לא נמצאה שעה זמינה. בדקו שעות, שיבוץ ספר לשירות, הפסקות וחסימות.',
    SETUP_SCHEDULE_CONFLICT: 'ההגדרות החדשות מתנגשות עם תור קיים. עריכת השעות לא הופעלה והתורים לא השתנו.',
    SETUP_UNKNOWN_OR_MISSING_RECORD: 'אחד הספרים או השירותים אינו תואם לטיוטה הנוכחית. פתחו מחדש.',
    INVALID_REQUEST: 'בדקו שערכי הטופס מלאים ותקינים, ושהשמות והשעות אינם מופיעים פעמיים.',
    REQUEST_TOO_LARGE: 'הטיוטה גדולה מהמגבלה של סביבת הפיתוח.',
    SETUP_STAFF_NOT_ACTIVE: 'הספר אינו פעיל להזמנות בהגדרות הנוכחיות. פתחו מחדש.',
    SETUP_STAFF_BOOKING_STOP_REQUIRES_SEPARATE_MEMBERSHIP: 'עצירת הזמנות בלבד אינה אפשרית בחשבון צוות ישן. החשבון וההזמנות לא שונו.',
    SETUP_REVIEW_LIMIT: 'היומן גדול מדי לאימות בטוח של השינוי בסביבת הדמו.',
  };
  return <div role="alert"><p>{display[error.code] ?? 'לא ניתן לאמת את הפעולה. פתחו את המסך מחדש כדי לבדוק מה נשמר.'}</p>
    {error.conflicts.length > 0 && <ul>{error.conflicts.map((time, i) =>
      <li key={i}><bdi>{time.slice(0, 16).replace('T', ' ')}</bdi></li>)}</ul>}
  </div>;
}

export function OwnerSetup({readOnly, slug, csrf, onSessionLost, onPublished}: {
  readOnly: boolean; slug: string; csrf: string; onSessionLost: () => void; onPublished: (name: string) => void;
}) {
  const [setup, setSetup] = useState<Setup>();
  const [value, setValue] = useState<Configuration>();
  const [cardBusy, setCardBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [reconciled, setReconciled] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [stopCard, setStopCard] = useState<{key:string; endWork:boolean}>();
  const [notice, setNotice] = useState('');
  const [error, setError] = useState<{code:string; conflicts:string[]}>();
  const operation = useRef<AbortController | null>(null);

  function report(failure: unknown, request: AbortController) {
    if (request.signal.aborted) return;
    if (failure instanceof ApiError && (failure.status === 401 || failure.message === 'CSRF_FAILED')) {
      onSessionLost(); return;
    }
    setError(failure instanceof ApiError ? {code:failure.message, conflicts:failure.conflicts} : {code:'NETWORK', conflicts:[]});
  }
  useEffect(() => {
    const controller = new AbortController();
    ownerRequest<Setup>(slug, '/setup', controller.signal).then(({value: result}) => {
      if (!controller.signal.aborted) {setSetup(result); setValue(result.configuration);}
    }).catch(failure => report(failure, controller));
    return () => {controller.abort(); operation.current?.abort();};
  // The protected screen remounts for a session or tenant change.
  }, [slug, csrf, onSessionLost]);
  const change = (next: Configuration) => {
    setValue(next); setStopCard(undefined); setDirty(true); setConfirm(false); setReconciled(false); setNotice(''); setError(undefined);
  };

  async function write(action: 'draft' | 'apply' | 'open' | 'pause' | 'stop', card?: string) {
    if (readOnly || !setup || !value || operation.current || cardBusy) return;
    if (action === 'stop' && (dirty || !card || stopCard?.key !== card || setup.requires_apply)) return;
    if (action === 'apply' && (!confirm || dirty || setup.revision === 0)) return;
    if (action === 'open' && (!reconciled || dirty || setup.open)) return;
    if (action === 'draft' && value.services.some(row => !Number.isSafeInteger(row.cents))) {
      setError({code:'INVALID_REQUEST',conflicts:[]}); return;
    }
    const request = new AbortController();
    operation.current = request;
    setBusy(true); setError(undefined); setNotice('');
    try {
      const {value: result} = await ownerRequest<Setup>(slug, action === 'draft' ? '/setup' : action === 'stop' ? `/setup/staff/${card}/stop-bookings` : '/setup/publish', request.signal,
        action === 'draft' ? {method:'PATCH',csrf,payload:{revision:setup.revision,configuration:value}}
          : {method:'POST',csrf,payload:action === 'stop' ? {revision:setup.revision,confirm:true,end_work:stopCard?.endWork === true} : {revision:setup.revision,action,confirm:true}});
      if (request.signal.aborted) return;
      if (action !== 'pause') {setValue(result.configuration); setDirty(false);}
      setSetup(result); setConfirm(false); setStopCard(undefined); setReconciled(false);
      if (action === 'apply') onPublished(result.configuration.name);
      setNotice(action === 'draft' ? 'הטיוטה נשמרה. הזמינות ללקוחות לא השתנתה.'
        : action === 'stop' ? (result.open ? (stopCard?.endWork ? 'עבודת הספר הסתיימה. התורים הקיימים נשמרו.' : 'הזמנות חדשות לספר הופסקו. התורים הקיימים נשמרו.') : 'הזמנות חדשות מושהות. התורים הקיימים נשמרו.')
        : action === 'pause' ? 'הקישור הושהה. התורים הקיימים נשמרו.'
        : action === 'open' ? 'הזמנת תורים פתוחה.'
        : result.open ? 'ההגדרות הופעלו והזמנת תורים פתוחה.'
        : 'ההגדרות הופעלו. הקישור נשאר סגור. אפשר להזין תורים ביומן.');
    } catch (failure) {report(failure, request);}
    finally {
      if (operation.current === request) operation.current = null;
      if (!request.signal.aborted) setBusy(false);
    }
  }
  return <section className="owner-setup owner-panel">
    <h2>הגדרות המספרה</h2>
    {!readOnly && <OwnerCard csrf={csrf} dirty={dirty} blocked={dirty || busy || !setup} onBusy={setCardBusy} onSaved={() => window.location.reload()}/>}
    {error && <SetupNotice error={error}/>}
    {notice && <p role="status">{notice}</p>}
    {!value || !setup ? !error && <p role="status">טוענים הגדרות…</p> : <>
      <p>{setup.open ? 'קבלת תורים פתוחה. שינויים בטיוטה אינם משנים את הזמינות עד להפעלה.' : 'הקישור סגור להזמנות חדשות.'}</p>
      {!readOnly && <fieldset disabled={busy || cardBusy}><legend>הזמנות דרך הקישור</legend>
        {setup.open ? <button type="button" onClick={() => void write('pause')}>השהיית הזמנות</button>
          : setup.requires_apply ? <p>שמרו והפעילו את ההגדרות תחילה.</p> : <>
            <p>הפתיחה משתמשת בהגדרות שהופעלו בלבד. לפני הפתיחה הזינו ביומן את כל התורים שכבר הובטחו.</p>
            <label><input type="checkbox" disabled={dirty} checked={reconciled} onChange={e => setReconciled(e.target.checked)}/>
              בדקתי ידנית שכל ההתחייבויות החיצוניות מעודכנות ביומן ואני מאשר לפתוח את הקישור</label>
            <button type="button" disabled={dirty || !reconciled} onClick={() => void write('open')}>פתיחת הזמנות</button>
          </>}
      </fieldset>}
      <form onSubmit={(event: FormEvent) => {event.preventDefault(); void write('draft');}}>
        <fieldset disabled={readOnly || busy || cardBusy}><legend>הקמה וניהול</legend>
          <label>שם המספרה <input value={value.name} maxLength={120} onChange={e => change({...value,name:e.target.value})}/></label>
          <label>טלפון המספרה <input value={value.phone} dir="ltr" type="tel" maxLength={24} onChange={e => change({...value,phone:e.target.value})}/></label>
          <Spans title="שעות העסק" weekly value={value.hours} onChange={hours => change({...value,hours})}/>
          <fieldset><legend>צוות</legend>
            {value.staff.map((row,i) => {
              const liveBookable = setup.live_bookable_staff_keys?.includes(row.key) ?? row.active;
              const bookingStopSupported = setup.booking_stop_supported_staff_keys?.includes(row.key) ?? false;
              const legacyLinked = row.key.match(/^[0-9]+$/) && liveBookable && !bookingStopSupported && !setup.departure_supported;
              const edit = (next: Staff) => change({...value,staff:update(value.staff,i,next)});
              return <fieldset key={row.key}><legend>ספר {i+1}</legend>
                <label>שם הספר <input required value={row.name} maxLength={120} onChange={e => edit({...row,name:e.target.value})}/></label>
                <label><input type="checkbox" checked={row.active} onChange={e => edit({...row,active:e.target.checked})}/> {legacyLinked ? 'ספר פעיל (השבתה גם חוסמת את הכניסה לחשבון הישן)' : 'ספר פעיל להזמנות'}</label>
                {legacyLinked && <p>עצירת הזמנות בלבד אינה זמינה לחשבון צוות ישן שבו ההרשאה והזמינות מחוברות.</p>}
                {!readOnly && !setup.requires_apply && row.key.match(/^[0-9]+$/) && (bookingStopSupported || setup.departure_supported) && <>
                  {bookingStopSupported && <button type="button" disabled={dirty} onClick={() => setStopCard({key:row.key,endWork:false})}>הפסקת הזמנות לספר זה</button>}
                  {setup.departure_supported && <button type="button" disabled={dirty} onClick={() => setStopCard({key:row.key,endWork:true})}>סיום עבודה במספרה</button>}
                  {stopCard?.key === row.key && <section aria-label="אישור הפסקת הזמנות">
                    <p>תורים שכבר נקבעו יישארו ביומן. אם זה הספר הפעיל האחרון, כל ההזמנות החדשות למספרה יושהו אוטומטית. {stopCard.endWork ? 'גישה של עובד והזמנות הצטרפות קודמות ייחסמו; חשבון הבעלים יישאר פעיל.' : 'הגישה של הספר לחשבון לא תיחסם.'}</p>
                    <button type="button" onClick={() => void write('stop',row.key)}>{stopCard.endWork ? 'אישור סיום עבודה' : 'אישור הפסקת הזמנות'}</button>
                    <button type="button" onClick={() => setStopCard(undefined)}>חזרה</button>
                  </section>}
                </>}
                <button type="button" onClick={() => edit({...row,hours:value.hours.map(hour => ({...hour}))})}>העתקת שעות העסק לספר זה</button>
                <Spans title="שעות הספר" weekly value={row.hours} onChange={hours => edit({...row,hours})}/>
                <Spans title="הפסקות הספר" value={row.breaks} onChange={breaks => edit({...row,breaks})}/>
                {row.key.startsWith('new-') && <button type="button" onClick={() => change({...value,
                  staff:value.staff.filter(v => v.key !== row.key), services:value.services.map(s => ({...s,staff:s.staff.filter(id => id !== row.key)})),
                  blocks:value.blocks.filter(b => b.staff !== row.key)})}>הסרת ספר חדש</button>}
              </fieldset>;
            })}
            <button type="button" disabled={value.staff.length>=12} onClick={() => change({...value,
              staff:[...value.staff,{key:newKey(),name:'',active:true,hours:value.hours.map(row => ({...row})),breaks:[]}]})}>הוספת ספר</button>
          </fieldset>
          <fieldset><legend>שירותים</legend>
            {value.services.map((row,i) => {
              const edit = (next: Service) => change({...value,services:update(value.services,i,next)});
              return <fieldset key={row.key}><legend>שירות {i+1}</legend>
                <label>שם השירות <input required value={row.name} maxLength={120} onChange={e => edit({...row,name:e.target.value})}/></label>
                <label>משך בדקות (ברירת מחדל) <input required type="number" min="1" max="720" value={Number.isNaN(row.duration) ? '' : row.duration}
                  onChange={e => edit({...row,duration:e.currentTarget.valueAsNumber})}/></label>
                <label>מחיר בשקלים (ברירת מחדל) <input required type="number" min="0" max="100000" step="0.01" value={Number.isNaN(row.cents) ? '' : row.cents/100}
                  onChange={e => edit({...row,cents:Math.round(e.currentTarget.valueAsNumber*100)})}/></label>
                <label><input type="checkbox" checked={row.active} onChange={e => edit({...row,active:e.target.checked})}/> שירות פעיל</label>
                <fieldset><legend>ספרים שנותנים את השירות</legend>{value.staff.map((member,index) =>
                  <label key={member.key}><input type="checkbox" checked={row.staff.includes(member.key)} onChange={e => edit({...row,
                    staff:e.target.checked ? [...row.staff,member.key] : row.staff.filter(id => id !== member.key)})}/>{member.name || 'ספר '+(index+1)}</label>)}
                </fieldset>
                {!dirty && setup.effective_overrides.some(terms => terms.service_key === row.key) &&
                  <section aria-label="מחיר ומשך לפי ספר">
                    <p>לחלק מהספרים יש מחיר או משך שונים מברירת המחדל. אלה התנאים שיוצגו ללקוח:</p>
                    <ul>{setup.effective_overrides.filter(terms => terms.service_key === row.key).map(terms =>
                      <li key={terms.staff_key}>{value.staff.find(member => member.key === terms.staff_key)?.name}: <bdi>{terms.price} ₪</bdi>, {terms.duration_minutes} דקות</li>)}</ul>
                  </section>}
                {row.key.startsWith('new-') && <button type="button" onClick={() => change({...value,services:value.services.filter(item => item.key !== row.key)})}>הסרת שירות חדש</button>}
              </fieldset>;
            })}
            <button type="button" disabled={value.services.length>=20} onClick={() => change({...value,
              services:[...value.services,{key:newKey(),name:'',cents:0,duration:30,active:true,staff:[]}]})}>הוספת שירות</button>
          </fieldset>
          <fieldset><legend>ימי חופש וחסימות</legend>
            {value.blocks.map((row,i) => {
              const edit = (next: Block) => change({...value,blocks:update(value.blocks,i,next)});
              return <fieldset key={i}><legend>חסימה {i+1}</legend>
                <label>עבור <select value={row.staff ?? ''} onChange={e => edit({...row,staff:e.target.value || null})}>
                  <option value="">כל המספרה</option>
                  {value.staff.map((member,index) => <option key={member.key} value={member.key}>{member.name || 'ספר '+(index+1)}</option>)}
                </select></label>
                <label>מתאריך ושעה <input required type="datetime-local" step="any" value={row.start} onChange={e => edit({...row,start:e.target.value})}/></label>
                <label>עד תאריך ושעה <input required type="datetime-local" step="any" value={row.end} onChange={e => edit({...row,end:e.target.value})}/></label>
                <label>סיבה <input maxLength={120} value={row.reason} onChange={e => edit({...row,reason:e.target.value})}/></label>
                <button type="button" onClick={() => change({...value,blocks:value.blocks.filter((_, index) => index !== i)})}>הסרת חסימה {i+1}</button>
              </fieldset>;
            })}
            <button type="button" disabled={value.blocks.length>=30} onClick={() => change({...value,
              blocks:[...value.blocks,{staff:null,start:'',end:'',reason:''}]})}>הוספת חסימה</button>
          </fieldset>
          <p>מדיניות קיימת: הזמנה עד {setup.policy.booking_window_months} חודשים מראש, {setup.policy.allow_customer_cancel ?
            'ביטול עצמי '+cutoff(setup.policy.cancellation_cutoff_hours) : 'ללא ביטול עצמי'}, הזזה עצמית של תור קיים {cutoff(setup.policy.rescheduling_cutoff_hours)}.</p>
          <button type="submit">שמירת טיוטה</button>
        </fieldset>
      </form>
      {!readOnly && <fieldset disabled={busy || cardBusy || dirty || setup.revision === 0}><legend>הפעלת ההגדרות</legend>
        {dirty && <p>כדי להפעיל, שמרו קודם את הטיוטה.</p>}
        <label><input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)}/> אני מאשר להפעיל את ההגדרות להזמנות</label>
        <button type="button" disabled={!confirm} onClick={() => void write('apply')}>{setup.open ? 'הפעלת שינויים' : 'החלת הגדרות ללא פתיחה'}</button>
      </fieldset>}
    </>}
  </section>;
}
