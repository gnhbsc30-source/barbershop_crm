import {useCallback, useEffect, useRef, useState} from 'react';
import type {FormEvent} from 'react';
import {flushSync} from 'react-dom';
import {createRoot} from 'react-dom/client';
import {api, ApiError, demoSignIn} from './api';
import type {Session} from './api';
import {Customer, CustomerAppointments} from './customer';
import {GuestBooking, pendingGuestAttempt} from './guest-booking';
import type {Staff} from './customer';
import {resourceId} from './transport';
import type {ResourceId} from './transport';
import {OwnerCalendar} from './owner-calendar';
import {OwnerDashboard} from './owner-dashboard';
import {ownerRequest} from './owner-api';
import {StaffJoin, StaffEmail} from './staff-invite';
import {OwnerTeam} from './owner-team';
import {StaffCalendar} from './staff-calendar';
import type {OwnerCalendarView} from './owner-calendar';
import {OwnerBooking} from './owner-booking';
import {OwnerDetail} from './owner-detail';
import {OwnerSetup} from './owner-setup';
import {OwnerLink} from './owner-navigation';
import {beginOwnerAttempt, clearOwnerAttempt, OwnerRecovery, ownerAttemptScope, pendingOwnerAttempt} from './owner-recovery';
import {businessDay, validDay} from './owner-date';
import './style.css';
import {GuestView} from './guest-view';
import {FirstOwner} from './first-owner';

type Identity = Session | null | undefined;
type Business = {status: 'ready'; name: string; staff_email?: boolean; inspection?: boolean} | {status: 'missing' | 'error'};
type Tenant = {session: Session; status: 'ready' | 'mismatch' | 'error'};

function App() {
  const [session, setSession] = useState<Identity>(undefined);
  const [business, setBusiness] = useState<Business>();
  const [tenant, setTenant] = useState<Tenant>();
  const [staffCode, setStaffCode] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [retryDelay, setRetryDelay] = useState(0);
  const [logoutPending, setLogoutPending] = useState(false);
  const [page, setPage] = useState(() => window.location.pathname.split('/').slice(3).join('/'));
  const [bookingHistoryRevision, setBookingHistoryRevision] = useState(0);
  const [ownerRouteRevision, setOwnerRouteRevision] = useState(0);
  const [ownerEntryFailed,setOwnerEntryFailed]=useState(false);
  const [ownerEntryRetry,setOwnerEntryRetry]=useState(0);
  const [ownerSaved, setOwnerSaved] = useState<{token: string; id: string}>();
  // Store only view preferences through a mandatory session revalidation.
  // The old protected calendar and all appointment rows still unmount.
  const ownerDashboardFilter = useRef<{scope:string;staff?:ResourceId}|undefined>(undefined);
  const ownerCalendarView = useRef<{scope: string; route: number; view: OwnerCalendarView} | undefined>(undefined);
  const ownerAttemptInFlight = useRef<string | undefined>(undefined);
  const slug = decodeURIComponent(window.location.pathname.split('/')[2]);
  const base = '/b/' + encodeURIComponent(slug);
  const barberRoute = /^book\/barber\/([1-9][0-9]{0,18})(\/availability)?$/.exec(page);
  const barberHandle = barberRoute?.[1];
  const [checkoutGeneration, setCheckoutGeneration] = useState(0);
  const [guestOpen, setGuestOpen] = useState<string>();
  const pendingGuest = barberHandle && pendingGuestAttempt(slug, barberHandle);
  const [barberResult, setBarberResult] = useState<{key: string; staff?: Staff; failure?: 'missing' | 'error'}>();
  const barberKey = barberHandle ? slug + '/' + barberHandle : '';
  const barber = barberResult?.key === barberKey ? barberResult : undefined;
  const restoreRequest = useRef<AbortController | null>(null);
  const actionPending = useRef(false);
  const revalidationPending = useRef(false);
  const sessionChannel = useRef<BroadcastChannel | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  // Keep recovery across revalidation unmounts without persisting credentials or booking details.
  const bookingGuard = useRef<string | null>(null);
  const needsBookingCheck = !!session && bookingGuard.current === session.csrf_token;
  const loseSession = useCallback(() => {
    setStaffCode('');
    ownerCalendarView.current = undefined;
    ownerDashboardFilter.current = undefined;
    ownerAttemptInFlight.current = undefined;
    setOwnerEntryFailed(false);
    setLogoutPending(false);
    setTenant(undefined);
    setSession(null);
  }, []);

  const loseDashboardScope=useCallback(()=>flushSync(loseSession),[loseSession]);

  useEffect(() => {
    const controller = new AbortController();
    api<{display_name: string; staff_email?: boolean; inspection?: boolean}>('/public/businesses/' + encodeURIComponent(slug), {signal: controller.signal})
      .then(
        value => setBusiness({status: 'ready', name: value.display_name, staff_email: value.staff_email, inspection: value.inspection}),
        failure => {
          if (!controller.signal.aborted) setBusiness({
            status: failure instanceof ApiError && failure.status === 404 ? 'missing' : 'error',
          });
        },
      );
    return () => controller.abort();
  }, [slug]);

  useEffect(() => {
    if (!barberHandle) return;
    const controller = new AbortController();
    api<Staff>('/public/businesses/' + encodeURIComponent(slug) + '/barbers/' + barberHandle, {signal: controller.signal}).then(
      staff => { if (!controller.signal.aborted) setBarberResult({key: barberKey, staff}); },
      failure => {
        if (!controller.signal.aborted) setBarberResult({key: barberKey,
          failure: failure instanceof ApiError && failure.status === 404 ? 'missing' : 'error'});
      },
    );
    return () => controller.abort();
  }, [barberHandle, barberKey, slug]);

  useEffect(() => {
    if (!session) return;
    const controller = new AbortController();
    api('/auth/tenant-context/' + encodeURIComponent(slug), {signal: controller.signal}).then(
      () => { if (!controller.signal.aborted) setTenant({session, status: 'ready'}); },
      failure => {
        if (controller.signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) loseSession();
        else setTenant({session, status: failure instanceof ApiError && failure.status === 404 ? 'mismatch' : 'error'});
      },
    );
    return () => controller.abort();
  }, [slug, session, loseSession]);

  const restore = useCallback((immediate = false) => {
    if (actionPending.current) {
      revalidationPending.current = true;
      return;
    }
    revalidationPending.current = false;
    restoreRequest.current?.abort();
    const controller = new AbortController();
    restoreRequest.current = controller;
    const clearProtectedState = () => {
      ownerAttemptInFlight.current = undefined;
      setOwnerEntryFailed(false);
      setSession(undefined);
      setTenant(undefined);
    };
    if (immediate) {
      flushSync(clearProtectedState);
      // Reveal the loading shell only after the old protected view is gone.
      document.documentElement.classList.remove('restoring');
    } else clearProtectedState();
    api<Session>('/auth/me', {signal: controller.signal}).then(
      value => { if (!controller.signal.aborted) setSession(value); },
      failure => {
        if (controller.signal.aborted) return;
        if (!(failure instanceof ApiError && failure.status === 401)) setError('לא ניתן לבדוק את מצב הכניסה.');
        loseSession();
      },
    );
  }, [loseSession]);

  useEffect(() => {
    const revalidate = () => restore(true);
    const onPageShow = (event: PageTransitionEvent) => { if (event.persisted) revalidate(); };
    const onVisibility = () => { if (document.visibilityState === 'visible') revalidate(); };
    const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('barbershop-session') : null;
    sessionChannel.current = channel;
    if (channel) channel.onmessage = event => {
      if (event.data === 'changed') revalidate();
    };
    const onPageHide = (event: PageTransitionEvent) => {
      // Destroy the checkout even when a pending attempt keeps that route mounted.
      flushSync(() => {
        setGuestOpen(undefined);
        setCheckoutGeneration(value => value + 1);
      });
      if (event.persisted) {
        restoreRequest.current?.abort();
        // Hide the cached document before the browser restores its visual state.
        document.documentElement.classList.add('restoring');
      }
    };
    const onPopState = () => {
      // A same-document history move between booking routes must enter recovery afresh.
      if (bookingGuard.current !== null) setBookingHistoryRevision(revision => revision + 1);
      ownerAttemptInFlight.current = undefined;
      setPage(window.location.pathname.split('/').slice(3).join('/'));
      setOwnerRouteRevision(value => value + 1);
      heading.current?.focus();
    };
    restore();
    window.addEventListener('pagehide', onPageHide);
    window.addEventListener('pageshow', onPageShow);
    window.addEventListener('popstate', onPopState);
    window.addEventListener('focus', revalidate);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      restoreRequest.current?.abort();
      window.removeEventListener('pagehide', onPageHide);
      window.removeEventListener('pageshow', onPageShow);
      window.removeEventListener('popstate', onPopState);
      window.removeEventListener('focus', revalidate);
      document.removeEventListener('visibilitychange', onVisibility);
      channel?.close();
      sessionChannel.current = null;
    };
  }, [restore]);

  useEffect(() => {
    if (!session) return;
    const expiry = Date.parse(session.expires_at);
    const check = () => { if (!Number.isFinite(expiry) || Date.now() >= expiry) loseSession(); };
    const timer = window.setTimeout(check, Math.max(0, expiry - Date.now()));
    document.addEventListener('visibilitychange', check);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', check);
    };
  }, [session, loseSession]);

  useEffect(() => {
    if (!retryDelay) return;
    const timer = window.setTimeout(() => setRetryDelay(0), retryDelay * 1000);
    return () => window.clearTimeout(timer);
  }, [retryDelay]);

  function finishAuthAction() {
    actionPending.current = false;
    setBusy(false);
    if (revalidationPending.current) restore(true);
  }

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (actionPending.current || retryDelay) return;
    const form = event.currentTarget;
    const accessCode = new FormData(form).get('access_code');
    form.reset();
    restoreRequest.current?.abort();
    actionPending.current = true;
    setBusy(true);
    setError('');
    try {
      setTenant(undefined);
      setLogoutPending(false);
      setSession(await demoSignIn(accessCode));
      sessionChannel.current?.postMessage('changed');
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 429) {
        setRetryDelay(failure.retryAfter);
        setError('יותר מדי ניסיונות. אפשר לנסות שוב בהמשך.');
      } else {
        setError('הכניסה נכשלה.');
      }
    } finally {
      finishAuthAction();
    }
  }

  async function logout() {
    if (!session || actionPending.current) return;
    setStaffCode('');
    bookingGuard.current = null;
    setGuestOpen(undefined);
    ownerAttemptInFlight.current = undefined;
    setOwnerSaved(undefined);
    restoreRequest.current?.abort();
    actionPending.current = true;
    setBusy(true);
    setLogoutPending(true);
    setTenant(undefined);
    setError('');
    try {
      await api('/auth/session', {method: 'DELETE', headers: {'X-CSRF-Token': session.csrf_token}});
      loseSession();
      sessionChannel.current?.postMessage('changed');
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) {
        loseSession();
        sessionChannel.current?.postMessage('changed');
      }
      else setError('היציאה נכשלה. ניתן לנסות שוב.');
    } finally {
      finishAuthAction();
    }
  }

  function navigate(target: string) {
    window.history.pushState(null, '', base + (target ? '/' + target : ''));
    setPage(target.split('?')[0]);
    if (target.startsWith('owner/')) setOwnerRouteRevision(value => value + 1);
    heading.current?.focus();
  }

  const owner = page.startsWith('owner/');
  const ownerToday = businessDay(new Date());
  const ownerRequestedDay = new URLSearchParams(window.location.search).get('date') ?? '';
  const ownerDay = validDay(ownerRequestedDay) ? ownerRequestedDay : ownerToday;
  const ownerScope = session?.principal.role === 'OWNER' ? ownerAttemptScope(slug, session.principal.subject) : undefined;
  const ownerAttempt = ownerScope && pendingOwnerAttempt(ownerScope);
  const savedView = ownerCalendarView.current;
  const initialCalendarView = ownerScope && savedView?.scope === ownerScope && savedView.route === ownerRouteRevision
    ? savedView.view : undefined;

  function navigateOwner(target: string) {
    ownerAttemptInFlight.current = undefined;
    navigate(target);
  }
  const guarded = page !== '' && page !== 'login';
  const matched = session && tenant?.session === session ? tenant.status : undefined;
  const allowedRole = owner ? 'OWNER' : page === 'staff/calendar' ? 'STAFF' : 'CUSTOMER';
  const inspection = business?.status === 'ready' && business.inspection === true;
  const booking = page === 'book' || page === 'book/availability' || !!barberRoute;
  const detailId = /^(?:owner\/)?appointments\/(.+)$/.exec(page)?.[1];
  let validDetail = true;
  if (detailId) {
    try { resourceId(detailId); } catch { validDetail = false; }
  }

  // Standard owner entry only: wait for the existing authorized setup
  // endpoint before selecting the draft or published landing. Explicit
  // deep links, inspection and pending-booking recovery retain their routes.
  const ownerEntry=(page===''||page==='login') && session?.principal.role==='OWNER' &&
    matched==='ready' && business?.status==='ready' && !inspection && !ownerAttempt && !logoutPending;
  useEffect(() => {
    if (!ownerEntry) return;
    setOwnerEntryFailed(false);
    const controller = new AbortController();
    const active=()=>!controller.signal.aborted && [base,base+'/login'].includes(window.location.pathname);
    ownerRequest<{requires_apply:boolean}>(slug,'/setup',controller.signal).then(({value}) => {
      if (!active()) return;
      if (typeof value?.requires_apply !== 'boolean') {setOwnerEntryFailed(true);return;}
      const target=value.requires_apply?'owner/setup':'owner/dashboard';
      window.history.replaceState(null,'',base+'/'+target);
      setPage(target);setOwnerRouteRevision(value=>value+1);
    },failure=>{
      if(!active())return;
      if(failure instanceof ApiError && failure.status===401)loseSession();
      else setOwnerEntryFailed(true);
    });
    return ()=>controller.abort();
  },[ownerEntry,page,session,slug,base,loseSession,ownerEntryRetry]);

  // Not a new auth boundary: reuse the existing role, tenant, verification,
  // inspection and pending-booking recovery conditions before any dashboard
  // data component mounts. All other routes retain their original shell.
  if(page==='owner/dashboard' && session?.principal.role==='OWNER' && matched==='ready' &&
      business?.status==='ready' && !logoutPending && (inspection||!ownerAttempt)) {
    return <OwnerDashboard key={ownerRouteRevision} slug={slug} base={base} businessName={business.name}
      readOnly={inspection} busy={busy} initialDay={ownerDay==='9999-12-31'?ownerToday:ownerDay}
      explicitDay={validDay(ownerRequestedDay)&&ownerRequestedDay!=='9999-12-31'} logout={logout}
      initialStaff={ownerDashboardFilter.current?.scope===ownerScope?ownerDashboardFilter.current?.staff:undefined}
      onStaffChange={staff=>{if(ownerScope)ownerDashboardFilter.current={scope:ownerScope,staff};}}
      onSessionLost={loseDashboardScope} session={session} navigate={navigateOwner} heading={heading} firstOwnerEntry={<FirstOwnerEntry/>} error={error}/>;
  }

  return <main>
    <header className="site-header">
      <FirstOwnerEntry/>
      <h1 ref={heading} tabIndex={-1}><bdi>{business?.status === 'ready' ? business.name : 'מספרה'}</bdi></h1>
      {session && <button type="button" disabled={busy} onClick={logout}>יציאה</button>}
    </header>
    {inspection && <p role="status">עותק משוחזר לצפייה בלבד. ההזמנות סגורות.</p>}
    {staffCode && <label>קוד גישה לדמו — שמרו לכניסה חוזרת<textarea readOnly dir="ltr" value={staffCode}/></label>}
    {error && <p role="alert">{error}</p>}
    {!business ? <p role="status">טוענים את פרטי המספרה…</p>
      : business.status === 'missing' ? <p role="alert">המספרה לא נמצאה.</p>
      : business.status === 'error' ? <p role="alert">לא ניתן לטעון את פרטי המספרה.</p>
      : inspection && (booking || page === 'book/review' || page === 'staff/join') ? <a href={base}>חזרה לדף המספרה</a>
      : barberHandle && !barber && !needsBookingCheck ? <p role="status">טוענים את קישור הספר…</p>
      : barberHandle && barber?.failure && !needsBookingCheck && !pendingGuest ? <section>
        <p role="alert">{barber.failure === 'missing' ? 'הקישור לספר הזה לא זמין.' : 'לא ניתן לטעון את קישור הספר כרגע.'}</p>
        <a href={base + '/book'}>לכל הספרים</a>
      </section>
      : logoutPending ? <p role="status">האזור האישי מוסתר עד שהיציאה תושלם.</p>
      : barberHandle && ((guestOpen === barberKey && (!session || (session.principal.role === 'CUSTOMER' && matched !== 'mismatch'))) ||
        (!session && pendingGuest)) ?
        <GuestBooking key={barberKey + ":" + checkoutGeneration} slug={slug} handle={barberHandle}
          name={barber?.staff?.staff_name} onExit={() => setGuestOpen('closed:' + barberKey)}
          activeSession={matched === 'ready' ? session : session === null ? null : undefined}
          onSessionChanged={() => {
            sessionChannel.current?.postMessage('changed');
            restore(true);
          }}/>
      : business.status === 'ready' && business.staff_email && (page === 'staff/join' || (page === 'staff/calendar' && !session)) ?
        <StaffEmail key={page + ownerRouteRevision} slug={slug} join={page === 'staff/join'} signedIn={!!session} checking={session === undefined}
          onAccepted={value => {
            restoreRequest.current?.abort();
            setSession(value);
            sessionChannel.current?.postMessage('changed');
            if (page !== 'staff/calendar') navigate('staff/calendar');
          }}/>
      : page === 'staff/join' ? <StaffJoin slug={slug} onAccepted={value => {setSession(value); sessionChannel.current?.postMessage('changed'); navigate('staff/calendar');}} onCode={setStaffCode}/>
      : session === undefined ? <p role="status">בודקים את מצב הכניסה…</p>
      : !session && business.status === 'ready' && business.staff_email && (!page || page === 'login') ?
        <a href={base + '/staff/calendar'}>כניסת ספרים במייל</a>
      : !session ? <form onSubmit={login}>
        {barberHandle && barber?.staff && <button type="button" onClick={() => setGuestOpen(barberKey)}>קביעת תור בלי הרשמה</button>}
        <h2>כניסה לסביבת פיתוח</h2>
        {barber?.staff && <p>קביעת תור אצל <bdi>{barber.staff.staff_name}</bdi></p>}
        <label htmlFor="access-code">קוד גישה</label>
        <input id="access-code" name="access_code" type="password" dir="ltr" autoComplete="off" required minLength={60} maxLength={60}/>
        <button disabled={busy || retryDelay > 0}>כניסה</button>
      </form>
      : matched === undefined ? <p role="status">בודקים את החיבור למספרה…</p>
      : matched === 'mismatch' ? <p role="alert">החיבור אינו מתאים למספרה זו. צאו כדי להיכנס מחדש.</p>
      : matched === 'error' ? <p role="alert">לא ניתן לבדוק את החיבור למספרה. אפשר לרענן את הדף.</p>
      : guarded && session.principal.role !== allowedRole ? <>
        <p role="alert">אין הרשאה לפתוח את העמוד הזה.</p>
        <a href={base}>חזרה לדף המספרה</a>
      </>
      : !validDetail ? <p role="alert">התור לא נמצא.</p>
      : ownerEntry ? <section aria-label="כניסה לניהול המספרה">
        {ownerEntryFailed?<><p role="alert">לא ניתן לבדוק את מצב ההקמה של המספרה. אפשר לנסות שוב.</p>
          <button type="button" onClick={()=>{setOwnerEntryFailed(false);setOwnerEntryRetry(value=>value+1);}}>ניסיון חוזר</button></>
          :<p role="status">בודקים את מצב ההקמה של המספרה…</p>}
      </section>
      : <>
        <nav aria-label="ניווט ראשי" className={session.principal.role==='OWNER'?'owner-primary-nav':undefined}>
          {session.principal.role === 'CUSTOMER' ? <>
            <a href={base} onClick={event => { if (bookingGuard.current === session.csrf_token) { event.preventDefault(); navigate(''); } }}>דף המספרה</a>
            {!inspection && <a href={base + '/book'} onClick={event => { if (bookingGuard.current === session.csrf_token) { event.preventDefault(); navigate('appointments'); } }}>קביעת תור</a>}
            <a href={base + '/appointments'} onClick={event => { if (bookingGuard.current === session.csrf_token) { event.preventDefault(); navigate('appointments'); } }}>התורים שלי</a>
          </> : session.principal.role === 'STAFF' ?
            <a href={base + '/staff/calendar'}>היומן שלי</a>
          : <>
            <OwnerLink base={base} target="owner/dashboard" navigate={navigateOwner} current={page==='owner/dashboard'}>לוח בקרה</OwnerLink>
            <OwnerLink base={base} target="owner/calendar" navigate={navigateOwner} current={page==='owner/calendar'}>יומן</OwnerLink>
            {!inspection && <>
              <OwnerLink base={base} target="owner/book" navigate={navigateOwner} current={page==='owner/book'||page==='owner/book/customer'}>תור חדש</OwnerLink>
              <OwnerLink base={base} target="owner/team" navigate={navigateOwner} current={page==='owner/team'}>צוות והרשאות</OwnerLink>
            </>}
            <OwnerLink base={base} target="owner/setup" navigate={navigateOwner} current={page==='owner/setup'}>הגדרות המספרה</OwnerLink>
          </>}
        </nav>
        {session.principal.role === 'STAFF' ?
          <StaffCalendar readOnly={inspection} key={session.principal.subject} slug={slug} today={ownerToday} csrf={session.csrf_token} onSessionLost={loseSession}/>
          : booking ? <Customer key={bookingHistoryRevision + ':' + (barberHandle ?? '')} slug={slug}
          barber={barber?.staff} availability={page === 'book/availability' || !!barberRoute?.[2]} navigate={navigate}
          onSessionLost={loseSession} csrfToken={session.csrf_token} needsBookingCheck={needsBookingCheck}
          onBookingGuard={active => { bookingGuard.current = active ? session.csrf_token : null; }}/>
          : page === 'appointments' ? <CustomerAppointments slug={slug} csrfToken={session.csrf_token} onSessionLost={loseSession} resumeBooking={!inspection && needsBookingCheck ? () => {
            bookingGuard.current = null;
            navigate('book');
          } : undefined}/>
          : inspection && (page === 'owner/team' || page.startsWith('owner/book')) ? null
          : !inspection && ownerScope && ownerAttempt && ownerAttemptInFlight.current !== ownerAttempt ?
            <OwnerRecovery key={ownerScope + ownerAttempt} slug={slug} csrf={session.csrf_token}
              attempt={ownerAttempt} onSessionLost={loseSession} onDone={result => {
                clearOwnerAttempt(ownerScope, ownerAttempt);
                if (result.saved) {
                  setOwnerSaved({token: session.csrf_token, id: result.appointment_id});
                  navigate('owner/appointments/' + result.appointment_id + '?date=' + result.start_datetime.slice(0, 10));
                } else navigate('owner/calendar');
              }}/>
          : page === 'owner/team' ? <OwnerTeam key={ownerRouteRevision} slug={slug} csrf={session.csrf_token} onSessionLost={loseSession}/>
          : page === 'owner/setup' ? <OwnerSetup readOnly={inspection} key={ownerRouteRevision} slug={slug} csrf={session.csrf_token}
            onSessionLost={loseSession} onPublished={name => setBusiness({status:'ready',name})}/>
          : page === 'owner/calendar' ?
            <OwnerCalendar readOnly={inspection} key={ownerRouteRevision} slug={slug} base={base} navigate={navigateOwner} initialDay={ownerDay} today={ownerToday}
              csrf={session.csrf_token} onSessionLost={loseSession} initialView={initialCalendarView}
              onViewChange={view => {
                if (ownerScope) ownerCalendarView.current = {scope: ownerScope, route: ownerRouteRevision, view};
              }}/>
          : ownerScope && (page === 'owner/book' || page === 'owner/book/customer') ?
            <OwnerBooking key={ownerRouteRevision} slug={slug} initialDay={ownerDay} csrf={session.csrf_token} onSessionLost={loseSession}
              onBegin={() => {
                const key = beginOwnerAttempt(ownerScope);
                ownerAttemptInFlight.current = key;
                return key;
              }}
              onSettled={key => {
                clearOwnerAttempt(ownerScope, key);
                ownerAttemptInFlight.current = undefined;
              }}
              onUncertain={() => navigateOwner('owner/calendar')}
              onBack={() => navigate('owner/calendar?date=' + ownerDay)}
              onSaved={appointment => {
                setOwnerSaved({token: session.csrf_token, id: appointment.appointment_id});
                navigate('owner/appointments/' + appointment.appointment_id + '?date=' + appointment.start_datetime.slice(0, 10));
              }}/>
          : owner && detailId ?
            <OwnerDetail readOnly={inspection} key={ownerRouteRevision} slug={slug} base={base} navigate={navigateOwner} id={resourceId(detailId)} day={ownerDay}
              newlySaved={ownerSaved?.id === detailId && ownerSaved?.token === session.csrf_token}
              csrf={session.csrf_token} onSessionLost={loseSession}/>
          : guarded && <section>
            <h2>{page === 'book/review' ? 'סקירת ההזמנה' : 'פרטי תור'}</h2>
            <p>המסך ייפתח לשימוש בשלב הבא של הפיתוח.</p>
          </section>}
      </>}
  </main>;
}

const root = createRoot(document.getElementById('root')!);
if (location.pathname === '/guest-view') {
  let generation = 0;
  function openView() {
    const link = /^#[0-9a-f]{64}$/.test(location.hash) ? location.hash.slice(1) : '';
    history.replaceState(null, '', '/guest-view');
    flushSync(() => root.render(<GuestView key={++generation} link={link}/>));
  }
  openView();
  window.addEventListener('hashchange', openView);
  window.addEventListener('pagehide', () => {
    flushSync(() => root.render(<GuestView key={++generation} link=""/>));
  });
} else root.render(location.pathname === '/first-owner' ? <FirstOwner /> : <App />);

function FirstOwnerEntry() {
  const [enabled,setEnabled] = useState(false);
  useEffect(()=>{api('/first-owner/enabled').then(()=>setEnabled(true),()=>{});},[]);
  return enabled ? <a href="/first-owner">כניסת בעלים בדמו</a> : null;
}
