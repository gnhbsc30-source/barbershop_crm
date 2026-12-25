import {useEffect, useState} from 'react';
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
export function OwnerInvites({slug, csrf}: {slug: string; csrf: string}) {
  const [cards, setCards] = useState<{staff_id: ResourceId; staff_name: string}[]>();
  const [link, setLink] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    ownerRequest<{staff: NonNullable<typeof cards>}>(slug, '/staff-invites', controller.signal)
      .then(({value}) => setCards(value.staff)).catch(() => {});
    return () => controller.abort();
  }, [slug]);
  async function issue(id: ResourceId, revoke: boolean) {
    setBusy(true); setLink(''); setError('');
    try {
      const {value} = await ownerRequest<{token?: string}>(slug, '/staff-invites/' + id + (revoke ? '/revoke' : ''),
        new AbortController().signal, {method:'POST', csrf});
      if (value.token) setLink(location.origin + '/b/' + encodeURIComponent(slug) + '/staff/join#' + value.token);
      else setError('ההזמנה בוטלה.');
    } catch {setError('לא התקבל אישור. ניתן להנפיק הזמנה חדשה שמבטלת את הקודמת.');}
    finally {setBusy(false);}
  }
  if (!cards) return null;
  return <section><h3>הזמנת צוות סינתטית</h3><p>{warning}. נתונים סינתטיים בלבד.</p>
    {cards.length === 0 && <p>אין כרטיסים פעילים ללא חשבון. ניתן ליצור כרטיס בהגדרות המספרה.</p>}
    {cards.map(card => <div key={card.staff_id}><bdi>{card.staff_name}</bdi>{' '}
      <button disabled={busy} onClick={() => void issue(card.staff_id,false)}>הנפקה או החלפה: {card.staff_name}</button>
      <button disabled={busy} onClick={() => void issue(card.staff_id,true)}>ביטול הזמנה: {card.staff_name}</button></div>)}
    {link && <label>קישור הזמנת דמו (מוצג פעם אחת)<textarea readOnly dir="ltr" value={link}/></label>}
    <p role="status">{error}</p>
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
