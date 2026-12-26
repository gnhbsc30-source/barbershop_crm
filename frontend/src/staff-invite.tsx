import {useEffect, useRef, useState} from 'react';
import {flushSync} from 'react-dom';
import {api, ApiError} from './api';
import type {Session} from './api';
import {ownerRequest} from './owner-api';
import type {ResourceId} from './transport';

function newAccessCode() {
  const part = (size: number) => btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(size))))
    .replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
  return part(12) + '.' + part(32);
}
const warning = 'דמו מקומי — אימות מדומה, ללא משלוח הודעה וללא הוכחת זהות אמיתית';
type Card = {staff_id: ResourceId; staff_name: string; access?: number | null; pending?: number; bookable?: number};
type Roster = {staff: Card[]; staff_email?: boolean};

export function OwnerInvites({slug, csrf}: {slug: string; csrf: string}) {
  const [roster, setRoster] = useState<Roster>();
  const [revision, refresh] = useState(0);
  const cards = roster?.staff;
  const [link, setLink] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    ownerRequest<Roster>(slug, '/staff-invites', controller.signal)
      .then(({value}) => { if (!controller.signal.aborted) setRoster(value); })
      .catch(() => { if (!controller.signal.aborted && roster?.staff_email) setError('לא ניתן לעדכן את מצב הצוות. רעננו את הדף.'); });
    return () => controller.abort();
  }, [slug, revision]);
  async function issue(id: ResourceId, action: 'issue' | 'revoke' | 'block', email?: string) {
    setBusy(true); setLink(''); setError('');
    try {
      const {value} = await ownerRequest<{token?: string}>(slug, '/staff-invites/' + id + (action === 'issue' ? '' : '/' + action),
        new AbortController().signal, {method:'POST', csrf, payload: email === undefined ? undefined : {email}});
      if (value.token) setLink(location.origin + '/b/' + encodeURIComponent(slug) + '/staff/join#' + value.token);
      else setError(action === 'block' ? 'הגישה נחסמה. מצב ההזמנות לא השתנה.' : 'ההזמנה בוטלה.');
    } catch (failure) {
      setError(failure instanceof ApiError && failure.status === 422
        ? 'תקנו את כתובת המייל. השתמשו באותיות קטנות ובסיומת example.test ללא נקודות כפולות.'
        : 'לא התקבל אישור. בדקו את מצב הכרטיס לפני ניסיון נוסף.');
    }
    finally {setBusy(false); if (roster?.staff_email) refresh(n => n + 1);}
  }
  if (!cards) return null;
  return <section><h3>הזמנת צוות סינתטית</h3><p>{warning}. נתונים סינתטיים בלבד.</p>
    {cards.length === 0 && <p>אין כרטיסים פעילים ללא חשבון. ניתן ליצור כרטיס בהגדרות המספרה.</p>}
    {roster?.staff_email && <button disabled={busy} onClick={() => refresh(n => n + 1)}>רענון מצב הצוות</button>}
    {cards.map(card => roster?.staff_email ? <div key={card.staff_id}>
      <h4><bdi>{card.staff_name}</bdi></h4>
      {card.access == null ? <form onSubmit={event => {
        event.preventDefault();
        const email = String(new FormData(event.currentTarget).get('email'));
        void issue(card.staff_id, 'issue', email);
      }}>
        <p>{card.pending ? 'הזמנה ממתינה. החלפה תבטל את הקישור הקודם.' : 'כרטיס פנוי'}</p>
        <label>מייל להזמנת <bdi>{card.staff_name}</bdi>
          <input name="email" type="email" dir="ltr" autoComplete="off" required disabled={busy}
            placeholder="barber-a@example.test" pattern="[a-z0-9][a-z0-9._+\-]{0,63}@example\.test"/>
        </label>
        <p>בדקו את הכרטיס והכתובת לפני ההנפקה. השתמשו בכתובת <bdi>@example.test</bdi> בלבד.</p>
        <button disabled={busy}>{card.pending ? 'החלפת הזמנה' : 'הנפקת הזמנה'}</button>
        {!!card.pending && <button type="button" disabled={busy} onClick={() => void issue(card.staff_id,'revoke')}>ביטול הזמנה</button>}
      </form> : <>
        <p>{card.access ? 'חשבון מחובר' : 'הגישה חסומה'} · {card.bookable ? 'הזמנות פעילות' : 'הזמנות נעצרו'}</p>
        <p>לעצירת הזמנות חדשות יש להשבית את הכרטיס בהגדרות המספרה. התורים הקיימים נשמרים.</p>
        {!!card.access && <button disabled={busy} onClick={() => {
          if (window.confirm('לחסום את הגישה ליומן של ' + card.staff_name + '? ההזמנות יישארו ללא שינוי.')) void issue(card.staff_id,'block');
        }}>חסימת גישה ליומן</button>}
      </>}
    </div> : <div key={card.staff_id}><bdi>{card.staff_name}</bdi>{' '}
      <button disabled={busy} onClick={() => void issue(card.staff_id,'issue')}>הנפקה או החלפה: {card.staff_name}</button>
      <button disabled={busy} onClick={() => void issue(card.staff_id,'revoke')}>ביטול הזמנה: {card.staff_name}</button></div>)}
    {link && <label>קישור הזמנת דמו (מוצג פעם אחת)<textarea readOnly dir="ltr" value={link}/></label>}
    <p role="status">{busy ? "מעדכנים…" : error}</p>
  </section>;
}

function inviteErrorMessage(failure: unknown, fallback: string) {
  if (failure instanceof ApiError && failure.status === 409 && failure.message === 'SIGN_OUT_FIRST') {
    return 'כדי להצטרף לצוות, התנתקו מהחשבון ופתחו מחדש את הקישור המקורי להזמנה, או פתחו את הקישור המקורי להזמנה בחלון גלישה פרטי.';
  }
  return fallback;
}

export function StaffJoin({slug, onAccepted, onCode}: {slug: string; onAccepted: (session: Session) => void; onCode: (code: string) => void}) {
  const [newCode] = useState(newAccessCode);
  const [token] = useState(() => {const value = location.hash.slice(1); history.replaceState(null,'',location.pathname); return value;});
  const [preview, setPreview] = useState<{salon_name: string; staff_name: string}>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const path = '/public/businesses/' + encodeURIComponent(slug) + '/staff-invite';
  const post = <T,>(suffix: string, payload: unknown) => api<T>(path + suffix, {method:'POST',
    headers:{'Content-Type':'application/json','X-CSRF-Protection':'1'},body:JSON.stringify(payload)});
  useEffect(() => {
    void post<typeof preview>('', {token}).then(setPreview).catch((failure: unknown) => {
      setError(inviteErrorMessage(failure, 'ההזמנה אינה זמינה. אם כבר התקבלה, היכנסו עם קוד הגישה. אחרת בקשו מהבעלים הזמנה חדשה.'));
    });
  }, [token, slug]);
  return <section><h2>הצטרפות לצוות בדמו</h2><p>{warning}. נתונים סינתטיים בלבד.</p>
    {error && <p role="alert">{error}</p>}
    {preview && <label>קוד חלופי לכניסה אם התשובה אבדה<textarea readOnly dir="ltr" value={newCode}/></label>}
    {preview && <p>שמרו את הקוד לפני השליחה. הוא זמין בטופס הנוכחי בלבד; לאחר רענון אין שחזור. לחשבון קיים משתמשים בקוד הקיים.</p>}
    {preview && <form onSubmit={async event => {
      event.preventDefault(); if (busy) return; setBusy(true); setError('');
      const fields = new FormData(event.currentTarget);
      try {
        const value = await post<{session: Session; access_code: string}>('/accept', {token,
          first_name:fields.get('first_name'),last_name:fields.get('last_name'),phone:fields.get('phone'),
          email:fields.get('email'),mock_verified:fields.get('verified') === 'on',existing_code:fields.get('existing_code') || null,new_code:newCode});
        onCode(value.access_code); onAccepted(value.session);

      } catch (failure) {
        setError(inviteErrorMessage(failure, 'לא התקבל אישור קבלה. נסו כניסה רגילה עם הקוד שבטופס (או קוד החשבון הקיים). אין לשלוח שוב לפני בדיקה.'));
      }
      finally {setBusy(false);}
    }}><p>מספרה: <bdi>{preview.salon_name}</bdi> · כרטיס: <bdi>{preview.staff_name}</bdi></p>
      <label>שם פרטי<input name="first_name" required maxLength={80}/></label>
      <label>שם משפחה<input name="last_name" required maxLength={80}/></label>
      <label>טלפון סינתטי<input name="phone" type="tel" dir="ltr" required maxLength={24}/></label>
      <label>מייל (אופציונלי)<input name="email" type="email" dir="ltr" maxLength={120}/></label>
      <label>קוד גישה לחשבון צוות קיים ללא שיוך (אופציונלי)<input name="existing_code" type="password" minLength={60} maxLength={60}/></label>
      <label><input name="verified" type="checkbox" required/> אני מאשר אימות מדומה ונתונים סינתטיים בלבד</label>
      <button disabled={busy}>קבלת הזמנת הדמו</button>
    </form>}
  </section>;
}

type EmailProps = {
  slug: string; join: boolean; signedIn: boolean; checking: boolean;
  onAccepted: (value: Session) => void;
};

export function StaffEmail({slug, join, signedIn, checking, onAccepted}: EmailProps) {
  const [token] = useState(() => join ? location.hash.slice(1) : '');
  const [preview, setPreview] = useState<{salon_name: string; staff_name: string}>();
  const [challenge, setChallenge] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [uncertain, setUncertain] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);
  const pending = useRef<{controller: AbortController; verifying: boolean} | null>(null);
  const calendar = '/b/' + encodeURIComponent(slug) + '/staff/calendar';
  const path = '/public/businesses/' + encodeURIComponent(slug) + (join ? '/staff-invite' : '/staff-login');
  const post = <T,>(suffix: string, payload: unknown, signal?: AbortSignal) => api<T>(path + suffix, {
    method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Protection':'1'},
    body:JSON.stringify(payload), signal,
  });

  useEffect(() => {
    // An OTP/profile is transient, not a view preference. Clear the actual
    // uncontrolled DOM fields before a hidden or cached document can be shown.
    const clearPrivateForm = () => {
      formRef.current?.reset();
      const previous = pending.current;
      pending.current = null;
      previous?.controller.abort();
      flushSync(() => {
        setChallenge('');
        setBusy('');
        // A verify may already have committed on the server even if the
        // browser aborted it. Resolve via the calendar, never auto-retry.
        if (previous?.verifying) {
          setUncertain(true);
          setError('לא התקבל אישור. פתחו את היומן לבירור. אם נדרש, היכנסו במייל עם קוד חדש.');
        }
      });
    };
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') clearPrivateForm();
    };
    const onPageShow = (event: PageTransitionEvent) => {
      if (event.persisted) clearPrivateForm();
    };
    window.addEventListener('pagehide', clearPrivateForm);
    window.addEventListener('pageshow', onPageShow);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.removeEventListener('pagehide', clearPrivateForm);
      window.removeEventListener('pageshow', onPageShow);
      document.removeEventListener('visibilitychange', onVisibility);
      const previous = pending.current;
      pending.current = null;
      previous?.controller.abort();
    };
  }, []);

  useEffect(() => {
    if (!join) return;
    history.replaceState(null, '', location.pathname);
    if (signedIn) {
      const previous = pending.current;
      pending.current = null;
      previous?.controller.abort();
      formRef.current?.reset();
      setChallenge('');
      setPreview(undefined);
      setBusy('');
      return;
    }
    let current = true;
    setError('');
    void post<typeof preview>('', {token}).then(value => {if (current) setPreview(value);})
      .catch(failure => {
        if (current) setError(inviteErrorMessage(failure, 'ההזמנה אינה זמינה. בקשו הזמנה חדשה מהבעלים או עברו לכניסה חוזרת.'));
      });
    return () => {current = false;};
  }, [token, signedIn, join, slug]);

  async function submit(form: HTMLFormElement, resend: boolean) {
    if (pending.current || busy || checking || signedIn || uncertain || document.visibilityState === 'hidden') return;
    const data = new FormData(form);
    const identity = join ? {token} : {email: data.get('email')};
    const verify = !!challenge && !resend;
    const request = {controller: new AbortController(), verifying: verify};
    const signal = request.controller.signal;
    pending.current = request;
    const isCurrent = () => pending.current === request && !signal.aborted;
    setBusy(verify ? (join ? 'מאמתים ומצרפים לצוות…' : 'מאמתים כניסה…') : 'מבקשים קוד…');
    setError('');
    try {
      if (!verify) {
        setChallenge('');
        const result = await post<{challenge: string}>('/code', identity, signal);
        if (isCurrent()) setChallenge(result.challenge);
        return;
      }
      const profile = join ? {first_name:data.get('first_name'), last_name:data.get('last_name'), phone:data.get('phone')} : {};
      const payload = {...identity, ...profile, challenge, code:data.get('code')};
      (form.elements.namedItem('code') as HTMLInputElement).value = '';
      const confirm = () => {
        signal.throwIfAborted();
        return post<Session>(join ? '/accept' : '/verify', payload, signal);
      };
      const value = await (navigator.locks ? navigator.locks.request('barbershop-demo-sign-in', {signal}, confirm) : confirm());
      if (isCurrent()) {
        form.reset();
        onAccepted(value);
      }
    } catch (failure) {
      if (!isCurrent()) return;
      if (verify && (!(failure instanceof ApiError) || failure.status >= 500)) {
        setUncertain(true);
        setError('לא התקבל אישור. פתחו את היומן לבירור. אם נדרש, היכנסו במייל עם קוד חדש.');
      } else if (failure instanceof ApiError && failure.status === 429) {
        setError('יותר מדי ניסיונות. נסו שוב בעוד ' + failure.retryAfter + ' שניות.');
      } else setError(inviteErrorMessage(failure, 'האימות לא הושלם. בדקו את הפרטים ובקשו קוד חדש. אם ההזמנה אינה זמינה פנו לבעלים.'));
    } finally {
      if (isCurrent()) {
        pending.current = null;
        setBusy('');
      }
    }
  }

  return <section>
    <h2>{join ? 'הצטרפות לצוות בדמו' : 'כניסת ספרים במייל'}</h2>
    <p>{warning}. נתונים סינתטיים בלבד.</p>
    {signedIn ? <p role="alert">כדי להצטרף לצוות, צאו מהחשבון תחילה.</p> :
      (!join || preview) && !uncertain && <form ref={formRef} autoComplete="off" onSubmit={event => {
        event.preventDefault();
        void submit(event.currentTarget, false);
      }}>
        {preview ? <>
          <p>מספרה <bdi>{preview.salon_name}</bdi> · כרטיס <bdi>{preview.staff_name}</bdi></p>
          <p>הקוד יישלח לתיבת הדמו שהבעלים הגדיר. לתיקון הכתובת פנו לבעלים.</p>
          <label>שם פרטי<input required name="first_name" maxLength={80} pattern=".*\S.*" readOnly={!!busy}/></label>
          <label>שם משפחה<input required name="last_name" maxLength={80} pattern=".*\S.*" readOnly={!!busy}/></label>
          <label>טלפון סינתטי<input required name="phone" type="tel" dir="ltr" maxLength={24}
            pattern="\+?(?:[ \-]*[0-9]){5,15}[ \-]*" readOnly={!!busy}/></label>
        </> : <label>מייל סינתטי<input required type="email" dir="ltr" name="email" placeholder="barber-a@example.test"
          readOnly={!!busy} onChange={() => {setChallenge(''); setError('');}}/></label>}
        {challenge && <>
          <label>קוד חד־פעמי<input required name="code" inputMode="numeric" dir="ltr" pattern="[0-9]{6}" maxLength={6} readOnly={!!busy}/></label>
          <button type="button" disabled={!!busy || checking} onClick={event => void submit(event.currentTarget.form!, true)}>בקשת קוד חדש</button>
        </>}
        <button disabled={!!busy || checking}>{!challenge ? 'בקשת קוד במייל' : join ? 'אימות והצטרפות' : 'אימות וכניסה'}</button>
      </form>}
    <p role="status">{busy || (checking ? 'בודקים את מצב הכניסה…' : challenge && !uncertain ? 'אם הפרטים תקינים, קוד בן שש ספרות ממתין בתיבת הדמו לחמש דקות.' : '')}</p>
    {!signedIn && error && <p role="alert">{error}</p>}
    {(join || uncertain) && <a href={calendar}>היומן שלי וכניסה חוזרת במייל</a>}
  </section>;
}
