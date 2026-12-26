import {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {displayMilliseconds} from './guest-display';
import {flushSync} from 'react-dom';
import {ApiError} from './api';
import {guestPost as post} from './guest-view-api';
import {GuestManagement, type ActiveVisit, type ManagementOutcome} from './guest-management';

type Grant = {csrf_token: string};
type Visit = ActiveVisit | {status: 'CANCELLED'; start_datetime: string};

const closed = 'אין גישה לפרטי התור. אפשר לפתוח מחדש את הקישור המקורי או לפנות למספרה.';
const uncertain = 'לא התקבלה תשובה ולא ניתן לאשר את תוצאת האימות. לבירור יש לפנות למספרה.';

export function GuestView({link}: {link: string}) {
  const [challenge, setChallenge] = useState('');
  const [session, setSession] = useState('');
  const [visit, setVisit] = useState<Visit>();
  const [message, setMessage] = useState(link ? '' : closed);
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(0);
  const [managementNotice, setManagementNotice] = useState('');
  const [mutating, setMutating] = useState(false);
  const mutation = useRef<AbortController | undefined>(undefined);
  const input = useRef<HTMLInputElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const hideVisit = useRef<() => void>(() => {});

  useEffect(() => {
    if (!session || mutating) return;
    let current: AbortController | undefined;
    let poll: number;
    let deadline: number;
    function hide() {
      current?.abort();
      window.clearTimeout(poll);
      window.clearTimeout(deadline);
      flushSync(() => setVisit(undefined));
    }
    hideVisit.current = hide;
    function refresh() {
      if (document.hidden) return;
      const controller = new AbortController();
      current = controller;
      const started = performance.now();
      const wallStarted = Date.now();
      post<Visit>('read', {}, session, controller.signal).then(({value, headers}) => {
        if (controller.signal.aborted || document.hidden) return;
        const left = displayMilliseconds(headers.get('X-View-TTL-Ms'),
          performance.now() - started, Date.now() - wallStarted);
        if (!Number.isFinite(left) || left <= 0) {
          hide();
          setMessage('לא ניתן לבדוק כעת את מצב התור.');
          return;
        }
        window.clearTimeout(deadline);
        // A stalled renewal cannot extend the previous display window.
        deadline = window.setTimeout(() => { hide(); refresh(); }, left);
        if (left > 2500) poll = window.setTimeout(refresh, 2000);
        flushSync(() => { setMessage(''); setVisit(value); });
      }, error => {
        if (controller.signal.aborted) return;
        hide();
        if (error instanceof ApiError && error.status === 403) {
          setSession('');
          setMessage(closed);
        } else setMessage('לא ניתן לבדוק כעת את מצב התור.');
      });
    }
    function revalidate() {
      hide();
      refresh();
    }
    const channel = new BroadcastChannel('guest-view-changed');
    channel.onmessage = revalidate;
    refresh();
    document.addEventListener('visibilitychange', revalidate);
    return () => {
      hideVisit.current = () => {};
      current?.abort();
      window.clearTimeout(poll);
      window.clearTimeout(deadline);
      channel.close();
      document.removeEventListener('visibilitychange', revalidate);
    };
  }, [session, retry, mutating]);

  const lifetime = useRef(new AbortController());
  useLayoutEffect(() => {
    const hidden = () => {
      if (document.hidden && mutation.current) {
        // A request may already have committed. Abort the response, not the
        // server transaction; resolve via a fresh authoritative read.
        mutation.current.abort();
        mutation.current = undefined;
        setMutating(false);
        setRetry(value => value + 1);
        setManagementNotice('לא התקבל אישור לפעולה. בדקו את מצב התור לפני ניסיון נוסף.');
      }
    };
    document.addEventListener('visibilitychange', hidden);
    return () => {
      lifetime.current.abort();
      mutation.current?.abort();
      document.removeEventListener('visibilitychange', hidden);
    };
  }, []);
  async function authenticate() {
    if (busy) return;
    setBusy(true);
    setMessage('');
    try {
      const code = input.current?.value;
      if (input.current) input.current.value = '';
      // Serialize cookie changes across tabs, including the first cookieless start.
      await navigator.locks.request('guest-view-auth', {signal: lifetime.current.signal}, async () => {
        try {
          const result = challenge
            ? await post<Grant>('verify', {code}, challenge, lifetime.current.signal)
            : await post<Grant>('start', {link}, undefined, lifetime.current.signal);
          if (lifetime.current.signal.aborted) return;
          if (challenge) {
            setChallenge('');
            setManagementNotice('');
            setSession(result.value.csrf_token);
          } else setChallenge(result.value.csrf_token);
        } finally {
          const channel = new BroadcastChannel('guest-view-changed');
          channel.postMessage('changed');
          channel.close();
        }
      });
    } catch (error) {
      if (lifetime.current.signal.aborted) return;
      const denied = error instanceof ApiError && error.status === 403;
      if (challenge && denied && error.message === 'GUEST_CODE_RETRY') setMessage('הקוד שגוי. בדקו את הקוד ונסו שוב.');
      else {
        setChallenge('');
        setMessage(denied && challenge ? 'אין גישה לפרטי התור. אם הקישור עדיין בתוקף, אפשר לבקש קוד חדש.'
          : denied ? closed : error instanceof ApiError && error.status === 429
          ? 'בקשות רבות מדי. אפשר לנסות שוב בעוד דקה.' : uncertain);
      }
    } finally { setBusy(false); }
  }

  useLayoutEffect(() => {
    if (!challenge) return;
    const clearCode = () => { if (input.current) input.current.value = ''; };
    document.addEventListener('visibilitychange', clearCode);
    return () => document.removeEventListener('visibilitychange', clearCode);
  }, [challenge]);

  useEffect(() => { if (challenge && !busy) input.current?.focus(); }, [challenge, busy]);
  useEffect(() => { if (session) heading.current?.focus(); }, [session]);

  function managed(outcome: ManagementOutcome) {
    hideVisit.current();
    setVisit(undefined);
    if (outcome === 'cancelled') {
      setSession('');
      setMessage('הביטול נשמר. להצגת אישור הביטול יש לאמת מחדש בקוד לנייד.');
      setManagementNotice('');
    } else if (outcome === 'denied') {
      setSession(''); setMessage(closed);
      setManagementNotice('לא ניתן לאמת את מצב התור. פתחו את הקישור המקורי מחדש.');
    } else {
      setMessage(''); setRetry(value => value + 1);
      setManagementNotice(outcome === 'moved' ? 'השינוי נשמר. בודקים את המועד המעודכן.'
        : outcome === 'conflict' ? 'לא ניתן לבצע את השינוי המבוקש. בדקו את מצב התור המעודכן.'
        : 'לא התקבל אישור לפעולה. בדקו את מצב התור לפני ניסיון נוסף.');
    }
    const channel = new BroadcastChannel('guest-view-changed');
    channel.postMessage('changed');
    channel.close();
  }

  async function submitMutation(action: 'cancel' | 'move', body: object, version: string) {
    if (!session || mutation.current || document.hidden) return;
    const controller = new AbortController();
    mutation.current = controller;
    // Stop the polling read and hide details *before* committing. Keep the
    // mutation at the parent lifetime; a subsequent revoked read must not
    // unmount its owner and swallow a successful cancellation reply.
    hideVisit.current();
    setMessage(''); setManagementNotice(''); setMutating(true);
    try {
      const result = await post<{saved: boolean}>(action,body,session,controller.signal,version);
      if (controller.signal.aborted || document.hidden) return;
      managed(result.value.saved === true ? (action === 'move' ? 'moved' : 'cancelled') : 'unknown');
    } catch (failure) {
      if (controller.signal.aborted) return;
      if (failure instanceof ApiError && failure.status === 403) managed('denied');
      else if (failure instanceof ApiError && [409,412,422].includes(failure.status)) managed('conflict');
      else managed('unknown');
    } finally {
      if (mutation.current === controller) {
        mutation.current = undefined;
        if (!controller.signal.aborted) setMutating(false);
      }
    }
  }

  return <main>
    <header className="site-header"><h1 ref={heading} tabIndex={-1}>צפייה בתור</h1></header>
    <p>דמו בלבד · האימות והמסירה מדומים. לא נשלחת הודעה לנייד אמיתי.</p>
    {message && <p role="alert">{message}</p>}
    {managementNotice && <p role="status">{managementNotice}</p>}
    {mutating ? <p role="status">מעדכנים את התור…</p> : session ? visit ? <section className="booking-summary">
      {'status' in visit ? <>
        <h2>התור בוטל</h2>
        <p>המועד שבוטל: <bdi>{visit.start_datetime.slice(0,10)} · {visit.start_datetime.slice(11,16)}</bdi></p>
      </> : <>
      <h2><bdi>{visit.business}</bdi></h2>
      <p>אצל <bdi>{visit.barber}</bdi> · <bdi>{visit.start_datetime.slice(0,10)} · {visit.start_datetime.slice(11,16)}</bdi></p>
      <p><bdi>{visit.services.join(' · ')}</bdi></p>
      <p>{visit.total_duration_minutes} דקות · <bdi>{visit.total_price} ₪</bdi></p>
      <GuestManagement key={session+'|'+visit.start_datetime+'|'+visit.barber} visit={visit} proof={session} onOutcome={managed} onMutation={submitMutation}/>
      </>}
    </section> : message ? <button onClick={() => { setMessage(''); setRetry(n => n+1); }}>בדיקה חוזרת</button>
      : <p role="status">בודקים את התור…</p>
    : challenge ? <form onSubmit={event => { event.preventDefault(); void authenticate(); }}>
      <label htmlFor="otp">קוד חד־פעמי בן שש ספרות מהנייד המדומה במסוף הדמו</label>
      <input id="otp" ref={input} disabled={busy} dir="ltr" inputMode="numeric" autoComplete="off" required pattern="[0-9]{6}" maxLength={6}/>
      <button disabled={busy}>אימות וצפייה</button>
    </form> : link && message !== closed && <button disabled={busy} onClick={authenticate}>בקשת קוד לנייד המדומה</button>}
  </main>;
}
