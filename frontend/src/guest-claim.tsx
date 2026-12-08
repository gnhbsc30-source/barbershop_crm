import {useEffect, useLayoutEffect, useRef, useState} from 'react';
import type {FormEvent} from 'react';
import {api, ApiError, demoSignIn} from './api';
import type {Session} from './api';
import {encodeJson} from './transport';

function demoCredential() {
  const secret = (size: number) => btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(size))))
    .replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
  return secret(12) + '.' + secret(32);
}

function errorMessage(error: unknown) {
  if (error instanceof ApiError) {
    if (error.message === 'GUEST_CODE_INVALID') return 'הקוד שגוי. אפשר לנסות שוב.';
    if (error.message === 'GUEST_CODE_EXPIRED') return 'הקוד לא זמין עוד. אפשר לבקש קוד חדש.';
    if (error.message === 'GUEST_INVITATION_UNAVAILABLE') return 'לא ניתן לשייך את התור. אפשר לפנות למספרה לבירור.';
    if (error.message === 'GUEST_VERIFICATION_UNAVAILABLE') return 'האימות לא הצליח. בדקו את המספר או פנו למספרה.';
    if (error.message === 'INVALID_CREDENTIALS') return 'הכניסה נכשלה. בדקו את קוד הכניסה לדמו.';
    if (error.status === 429) return 'יותר מדי ניסיונות. אפשר לנסות שוב בהמשך.';
  }
  return 'לא התקבל אישור קישור. אפשר לבדוק שוב; התור לא יבוטל.';
}

type SignupAccount = {account_subject: string; business_id: Session['principal']['business_id']};

function sameSignupAccount(signed: Session, expected: SignupAccount) {
  return signed.principal.role === 'CUSTOMER' && signed.principal.subject === expected.account_subject
    && signed.principal.business_id === expected.business_id;
}

export function GuestClaim({path, invitation, historyUrl, onExit, activeSession, onSessionChanged}: {
  path: string; invitation: string; historyUrl: string; onExit: () => void;
  activeSession: Session | null | undefined; onSessionChanged: () => void;
}) {
  const [mode, setMode] = useState<'new' | 'existing'>();
  const [phone, setPhone] = useState('');
  const [demoCode, setDemoCode] = useState('');
  const [otp, setOtp] = useState('');
  const [access, setAccess] = useState('');
  const [completed, setCompleted] = useState<{session: Session; credential?: string}>();
  const [lostSession, setLostSession] = useState(false);
  const [pendingSignup, setPendingSignup] = useState<SignupAccount>();
  const ownsCompletedSession = !!completed && !!activeSession
    && activeSession.csrf_token === completed.session.csrf_token
    && activeSession.principal.subject === completed.session.principal.subject
    && activeSession.principal.business_id === completed.session.principal.business_id
    && activeSession.principal.role === 'CUSTOMER';
  const login = useRef<Session | undefined>(undefined);
  const newCode = useRef('');
  const latestSession = useRef(activeSession);
  const busyRef = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const codeField = useRef<HTMLInputElement>(null);

  useLayoutEffect(() => { latestSession.current = activeSession; }, [activeSession]);

  useEffect(() => {
    if (done || mode) heading.current?.focus();
  }, [mode, done]);
  useEffect(() => { if (demoCode) codeField.current?.focus(); }, [demoCode]);
  useEffect(() => {
    // Pending revalidation already hides the credential in the render. Once
    // logout/replacement is confirmed, discard it so it cannot appear again.
    if (completed && activeSession !== undefined && !ownsCompletedSession) {
      setCompleted(undefined);
      setLostSession(true);
    }
  }, [activeSession, completed, ownsCompletedSession]);

  useEffect(() => {
    if (!done || busy || !pendingSignup || !activeSession) return;
    // A response can be lost after the browser accepts the session cookie.
    // Reconcile only against the newly verified server identity, never just
    // the presence of some signed-in customer in the same salon.
    if (sameSignupAccount(activeSession, pendingSignup) && newCode.current) {
      setCompleted({session: activeSession, credential: newCode.current});
    } else {
      setLostSession(true);
    }
    newCode.current = '';
    setPendingSignup(undefined);
    setError('');
  }, [activeSession, busy, done, pendingSignup]);

  function post<T>(endpoint: string, payload: unknown, csrf?: string) {
    return api<T>(path + '/claim/' + endpoint, {
      method: 'POST', body: encodeJson(payload), headers: {
        'Content-Type': 'application/json', 'X-CSRF-Protection': '1', ...(csrf ? {'X-CSRF-Token': csrf} : {}),
      },
    });
  }

  function startMode(choice: 'new' | 'existing') {
    setError('');
    setMode(choice);
    setAccess('');
    login.current = undefined;
  }

  async function run(operation: () => Promise<void>) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError('');
    try { await operation(); }
    catch (failure) { setError(errorMessage(failure)); }
    finally { busyRef.current = false; setBusy(false); }
  }

  function challenge(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      const result = await post<{demo_code: string}>('challenge', {invitation, phone});
      setOtp('');
      setDemoCode(result.demo_code);
      setPhone('');
    });
  }

  async function signInNew(expected: SignupAccount) {
    try {
      if (latestSession.current !== null) return;
      const signed = await demoSignIn(newCode.current, true);
      if (!sameSignupAccount(signed, expected)) throw new Error('Unexpected signup session');
      setCompleted({session: signed, credential: newCode.current});
      newCode.current = '';
      setPendingSignup(undefined);
    } catch {
      // A failed response does not tell us whether the browser got a cookie.
      setError('התור שויך. אם הכניסה לא הושלמה, אפשר לנסות שוב.');
    } finally {
      onSessionChanged();
    }
  }

  function finish(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      if (mode === 'existing') {
        if (!login.current) {
          login.current = await demoSignIn(access);
          onSessionChanged();
        }
        const signed = login.current;
        await post('account', {invitation, code: otp}, signed.csrf_token);
        setCompleted({session: signed});
      } else if (mode === 'new') {
        if (!newCode.current) newCode.current = demoCredential();
        const expected = await post<SignupAccount>('signup', {invitation, code: otp, access_code: newCode.current});
        setPendingSignup(expected);
        // Choose based on the latest committed render after signup returns.
        // Without cross-tab locking, let the user opt into a guarded retry.
        if (latestSession.current === null && navigator.locks) await signInNew(expected);
        else onSessionChanged();
      } else return;
      setOtp('');
      setAccess('');
      setDemoCode('');
      setDone(true);
    });
  }

  if (done) return <section>
    <h3 tabIndex={-1} ref={heading}>{lostSession ? 'החיבור לחשבון הסתיים' : 'התור נשמר בחשבון שלך'}</h3>
    {ownsCompletedSession && completed?.credential && <>
      <p>זה קוד הכניסה שלך לסביבת ההדגמה. אפשר להעתיק אותו עכשיו; הוא לא נשמר בדפדפן.</p>
      <label htmlFor="demo-credential">קוד הכניסה לדמו</label>
      <input id="demo-credential" dir="ltr" autoComplete="off" value={completed.credential} readOnly/>
    </>}
    {error && <p role="alert">{error}</p>}
    {ownsCompletedSession && <a href={historyUrl}>לתורים שלי</a>}
    {(completed || pendingSignup) && activeSession === undefined && <p role="status">בודקים את מצב הכניסה…</p>}
    {pendingSignup && newCode.current && activeSession === null &&
      <button type="button" disabled={busy} onClick={() => void run(() => signInNew(pendingSignup))}>לנסות להיכנס שוב</button>}
    {lostSession && <a href={historyUrl.replace(/\/appointments$/, '/login')}>למסך הכניסה</a>}
  </section>;

  return <section aria-label="שיוך התור לחשבון">
    {!mode ? <>
      <p>אפשר לשמור את התור ב״התורים שלי״ כדי לנהל אותו בהמשך. אפשר גם לדלג.</p>
      <button type="button" onClick={() => startMode('new')}>פתיחת חשבון ושמירת התור</button>
      <button type="button" onClick={() => startMode('existing')}>כבר יש לי חשבון</button>
    </> : <>
      <h3 tabIndex={-1} ref={heading}>{mode === 'new' ? 'פתיחת חשבון לבדיקה' : 'קישור תור לחשבון קיים'}</h3>
      <p>זו סביבת הדגמה. לא נשלח SMS.</p>
      {error && <p role="alert">{error}</p>}
      {demoCode ? <form onSubmit={finish}>
        <p>קוד האימות להדגמה: <bdi>{demoCode}</bdi></p>
        <label htmlFor="claim-code">קוד אימות</label>
        <input id="claim-code" type="text" inputMode="numeric" ref={codeField} dir="ltr" autoComplete="off"
          pattern="[0-9]{6}" maxLength={6} required value={otp} onChange={event => setOtp(event.target.value)}/>
        <button disabled={busy}>אימות ושמירת התור</button>
        <button type="button" disabled={busy} onClick={() => {setDemoCode(''); setOtp(''); setError('');}}>בקשת קוד חדש</button>
      </form> : <form onSubmit={challenge}>
        {mode === 'existing' && !login.current && <>
          <label htmlFor="claim-access">קוד כניסה לדמו</label>
          <input id="claim-access" type="password" required minLength={60} maxLength={60} dir="ltr"
            autoComplete="off" value={access} onChange={event => setAccess(event.target.value)}/>
        </>}
        <label htmlFor="claim-phone">הטלפון שנמסר בהזמנה</label>
        <input id="claim-phone" type="tel" required maxLength={24} dir="ltr"
          autoComplete="off" value={phone} onChange={event => setPhone(event.target.value)}/>
        <button disabled={busy}>קבלת קוד אימות לבדיקה</button>
      </form>}
    </>}
    <button type="button" disabled={busy} onClick={onExit}>דילוג וחזרה לקישור הספר</button>
  </section>;
}
