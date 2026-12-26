import {useCallback, useEffect, useLayoutEffect, useRef, useState} from 'react';
import type {ReactNode, RefObject} from 'react';
import {api,ApiError} from './api';
import type {Session} from './api';
import {ownerRequest, catalogPath} from './owner-api';
import type {Appointment, Options} from './owner-api';
import type {OwnerNoticePanel} from './owner-cancellation';
import {businessDay, labelDay, shiftDay, timeOf, validDay} from './owner-date';
import {OwnerError, statuses, useOwnerRead} from './owner-common';
import {OwnerLink} from './owner-navigation';
import {useOwnerCalendarData} from './owner-calendar-data';
import {dashboardAlerts, dashboardClock, dashboardDay, dashboardGroups, dashboardRows, dashboardSummary} from './owner-dashboard-data';
import {resourceId} from './transport';
import type {ResourceId} from './transport';
import './owner-dashboard.css';

const icons = {
  home:<path d="m3 10 9-7 9 7v11H3zM9 21v-7h6v7"/>,
  calendar:<><rect x="3" y="6" width="18" height="15" rx="2"/><path d="M3 10h18M8 3v5m8-5v5"/></>,
  team:<><circle cx="9" cy="8" r="3"/><path d="M3 21v-2a6 6 0 0 1 12 0v2M16 5a3 3 0 0 1 0 6m2 4a5 5 0 0 1 3 4v2"/></>,
  settings:<><circle cx="12" cy="12" r="3"/><path d="m12 2 2 3 4 .5 1 4 3 2.5-3 2.5-1 4-4 .5-2 3-2-3-4-.5-1-4L2 12l3-2.5 1-4 4-.5z"/></>,
  plus:<path d="M12 5v14M5 12h14"/>,
};
function Icon({name}: {name: keyof typeof icons}) {
  return <svg className="dashboard-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{icons[name]}</svg>;
}

type ScopeCheck=(signal:AbortSignal)=>Promise<boolean>;
function useNotices(slug: string, readOnly: boolean, onSessionLost: () => void, verifyScope:ScopeCheck) {
  const [panel,setPanel] = useState<OwnerNoticePanel>();
  const latest=useRef<OwnerNoticePanel|undefined>(undefined);
  const [loadError,setLoadError] = useState(false);
  const [revision,setRevision] = useState(0);
  useEffect(() => {
    if (readOnly) return;
    let active: AbortController | undefined;
    const refresh = () => {
      if (active || document.visibilityState === 'hidden') return;
      const current = new AbortController(); active = current;
      ownerRequest<OwnerNoticePanel>(slug,'/customer-cancellations',current.signal).then(({value}) => {
        if (!current.signal.aborted) {latest.current=value;setPanel(value);setLoadError(false);}
      },async failure => {
        if (current.signal.aborted) return;
        if (failure instanceof ApiError && [401,403,404].includes(failure.status)) {latest.current=undefined;setPanel(undefined);onSessionLost();return;}
        setPanel(undefined);setLoadError(true);
        if (!await verifyScope(current.signal)) {
          if(!current.signal.aborted){latest.current=undefined;setPanel(undefined);onSessionLost();}
          return;
        }
        if(!current.signal.aborted)setPanel(latest.current);
      }).finally(()=>{if(active===current)active=undefined;});
    };
    const visibility=()=>{
      if(document.visibilityState==='hidden') {active?.abort();active=undefined;}
      else refresh();
    };
    refresh();
    const interval=window.setInterval(refresh,30_000);
    document.addEventListener('visibilitychange',visibility);
    window.addEventListener('online',refresh);
    return ()=>{active?.abort();window.clearInterval(interval);document.removeEventListener('visibilitychange',visibility);
      window.removeEventListener('online',refresh);};
  },[slug,readOnly,onSessionLost,revision,verifyScope]);
  return {panel,loadError,reload:()=>setRevision(value=>value+1)};
}

type Props = {
  slug:string;base:string;businessName:string;readOnly:boolean;busy:boolean;initialDay:string;explicitDay:boolean;
  logout:()=>void;onSessionLost:()=>void;navigate:(target:string)=>void;heading:RefObject<HTMLHeadingElement|null>;
  firstOwnerEntry:ReactNode;error:string;session:Session;initialStaff?:ResourceId;onStaffChange:(staff?:ResourceId)=>void;
};

export function OwnerDashboard({slug,base,businessName,readOnly,busy,initialDay,explicitDay,logout,onSessionLost,navigate,heading,firstOwnerEntry,error,session,initialStaff,onStaffChange}: Props) {
  const [day,setDay]=useState(initialDay);
  const [staff,setStaff]=useState<ResourceId|undefined>(initialStaff);
  const [followToday,setFollowToday]=useState(!explicitDay);
  const [serverToday,setServerToday]=useState<string>();
  const [tick,setTick]=useState(0);
  const verifyScope=useCallback(async (signal:AbortSignal)=>{
    try {
      const [fresh,tenant]=await Promise.all([
        api<Session>('/auth/me',{signal}),
        api<{slug:string}>('/auth/tenant-context/'+encodeURIComponent(slug),{signal}),
      ]);
      return !signal.aborted&&tenant.slug===slug&&fresh.principal.role==='OWNER'&&
        fresh.principal.business_id===session.principal.business_id&&fresh.principal.subject===session.principal.subject&&
        fresh.csrf_token===session.csrf_token;
    }catch{return false;}
  },[slug,session]);
  const options=useOwnerRead<Options>(slug,catalogPath(),onSessionLost,verifyScope);
  const notices=useNotices(slug,readOnly,onSessionLost,verifyScope);
  const today=serverToday??initialDay;
  useEffect(()=>{
    const tick=()=>{if(document.visibilityState!=='hidden')setTick(value=>value+1);};
    const timer=window.setInterval(tick,30_000);
    document.addEventListener('visibilitychange',tick);
    window.addEventListener('online',tick);
    return ()=>{window.clearInterval(timer);document.removeEventListener('visibilitychange',tick);window.removeEventListener('online',tick);};
  },[]);
  useEffect(()=>{if(followToday&&serverToday)setDay(serverToday);},[followToday,serverToday]);
  useEffect(()=>{heading.current?.focus();},[heading]);
  function choose(value:string) {
    if (!validDay(value)||value==='9999-12-31') return;
    setFollowToday(false);setDay(value);
    // Persist only the explicit civil-day route locator (no appointment data).
    // Back/reload returns to the selected day; the private filter is kept
    // solely in same-owner+tenant in-memory preferences by the parent.
    window.history.replaceState(null,'',base+'/owner/dashboard?date='+value);
  }
  function changeStaff(value?:ResourceId){setStaff(value);onStaffChange(value);}
  function chooseToday(){
    if(!serverToday)return;
    setFollowToday(true);setDay(serverToday);
    window.history.replaceState(null,'',base+'/owner/dashboard');
  }
  const links: {target:string;label:string;icon:keyof typeof icons}[]=[
    {target:'owner/dashboard',label:'היום במספרה',icon:'home'},
    {target:'owner/calendar?date='+day,label:'יומן',icon:'calendar'},
    ...(!readOnly?[{target:'owner/team',label:'צוות והרשאות',icon:'team' as const}]:[]),
    {target:'owner/setup',label:'הגדרות המספרה',icon:'settings'},
  ];
  return <main className="owner-dashboard-shell">
    <aside className="dashboard-sidebar">
      <div className="dashboard-brand"><span className="dashboard-mark" aria-hidden="true"><svg viewBox="0 0 24 24" width="23" height="23" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round"><circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="m8 8 13 13M8 16l13-13M12 12l-2-2"/></svg></span>
        <span><b><bdi>{businessName}</bdi></b><small>מרכז ניהול</small></span></div>
      <nav aria-label="ניווט ראשי" className="dashboard-nav">{links.map(item=><OwnerLink key={item.target}
        base={base} target={item.target} navigate={navigate} current={item.target==='owner/dashboard'}><Icon name={item.icon}/>{item.label}</OwnerLink>)}</nav>
      <div className="dashboard-profile"><span className="dashboard-avatar" aria-hidden="true">ב</span><span><b>בעלים</b><small>ניהול המספרה</small></span>
        <button type="button" disabled={busy} onClick={logout}>יציאה</button></div>
    </aside>
    <div className="dashboard-body">
      <header className="dashboard-topbar">
        <span><OwnerLink base={base} target="" navigate={navigate}><bdi>{businessName}</bdi></OwnerLink><span aria-hidden="true" className="dashboard-crumb"> / </span><b className="dashboard-crumb">היום במספרה</b></span>
        <span className="dashboard-top-actions">{firstOwnerEntry}<button type="button" className="dashboard-mobile-logout" disabled={busy} onClick={logout}>יציאה</button></span>
      </header>
      {readOnly && <p className="dashboard-banner" role="status">עותק משוחזר לצפייה בלבד. ההזמנות סגורות.</p>}
      {error && <p className="dashboard-banner" role="alert">{error}</p>}
      <header className="dashboard-hero"><div><span className="dashboard-eyebrow">{labelDay(day)}</span>
        <h1 ref={heading} tabIndex={-1}>{serverToday&&day===serverToday?'היום במספרה':'סקירת יום במספרה'}</h1><p>התורים, הצוות וכל מה שדורש תשומת לב.</p></div>
        {!readOnly && <OwnerLink className="dashboard-primary" base={base} target={'owner/book?date='+day} navigate={navigate}><Icon name="plus"/>תור ידני</OwnerLink>}
      </header>
      <DashboardContent key={day} slug={slug} base={base} day={day} today={today} tick={tick} serverToday={serverToday} readOnly={readOnly}
        choose={choose} chooseToday={chooseToday} changeServerToday={setServerToday} verifyScope={verifyScope} staff={staff} changeStaff={changeStaff} navigate={navigate}
        onSessionLost={onSessionLost} options={options} notices={notices}/>
    </div>
  </main>;
}

function DashboardContent({slug,base,day,today,tick,serverToday,readOnly,choose,chooseToday,changeServerToday,verifyScope,staff,changeStaff,navigate,onSessionLost,options,notices}: {
  slug:string;base:string;day:string;today:string;tick:number;serverToday?:string;readOnly:boolean;choose:(day:string)=>void;chooseToday:()=>void;
  changeServerToday:(day:string|undefined)=>void;verifyScope:ScopeCheck;staff?:ResourceId;changeStaff:(staff?:ResourceId)=>void;navigate:(target:string)=>void;onSessionLost:()=>void;
  options:ReturnType<typeof useOwnerRead<Options>>;notices:ReturnType<typeof useNotices>;
}) {
  const content=useRef<HTMLDivElement>(null);
  const heading=useRef<HTMLHeadingElement>(null);
  const oldFocus=useRef<HTMLElement|null>(null);
  const capture=useCallback(()=>{const element=document.activeElement;oldFocus.current=element instanceof HTMLElement&&content.current?.contains(element)?element:null;},[]);
  const query=new URLSearchParams({from_date:day,to_date_exclusive:shiftDay(day,1),limit:'200'});
  const {pages,freshnessError,busy,refresh,receivedAt}=useOwnerCalendarData(slug,'/appointments?'+query.toString(),onSessionLost,capture,true,verifyScope);
  // Monotonic receipt age detects a stalled read, not the business clock.
  // The actual scheduling instant is always the offset timestamp from the
  // same server read snapshot, and is never advanced using device Date.
  const old=receivedAt!==undefined&&performance.now()-receivedAt>65_000;
  const stale=freshnessError || (old?'המידע לא עודכן לאחרונה. מוצגים התורים מהטעינה האחרונה.':'');
  const projection=dashboardRows(pages,stale);
  const zone=projection.zone;
  const clock=old||freshnessError?undefined:dashboardClock(pages[0]);
  let clockDay:string|undefined;
  if(clock&&zone)try{clockDay=businessDay(clock.instant,zone);}catch{/* Unsupported clock: no temporal claims. */}
  useEffect(()=>{changeServerToday(clockDay);},[clockDay,changeServerToday,tick]);
  useLayoutEffect(()=>{
    const prior=oldFocus.current;oldFocus.current=null;
    if(!prior||document.activeElement!==document.body)return;
    (prior.isConnected?prior:heading.current)?.focus();
  },[pages]);
  const summary=projection.authoritative?dashboardSummary(projection.appointments,day):undefined;
  let dayData:ReturnType<typeof dashboardDay>|undefined;
  if(summary&&clock&&zone) {
    try {dayData=dashboardDay(projection.appointments,day,clock.instant,zone,clock.fraction);} catch {/* Invalid clock: suppress time-dependent hints. */}
  }
  const allGroups=dashboardGroups(projection.appointments,options.data?.staff??[]);
  const groups=allGroups.filter(group=>!staff||group.id===staff);
  const visible=groups.reduce((sum,group)=>sum+group.appointments.length,0);
  const selectedExists=staff===undefined||allGroups.some(group=>group.id===staff);
  const alerts=dashboardAlerts(day,summary?{issues:summary.issues,reminders:dayData?.reminders??[]}:undefined,notices.panel);
  const detail=(id:ResourceId, date=day)=>'owner/appointments/'+id+'?date='+date;
  const canSayEmpty=Boolean(dayData&&(readOnly||notices.panel&&!notices.loadError));
  const noSummary=pages.length>0&&!summary;
  return <>
    <div className="dashboard-controls">
      <div className="dashboard-filter-fields">
        <label className="dashboard-date-label">תאריך
          <span className="dashboard-date-control">
            <span aria-hidden="true"><bdi>{new Intl.DateTimeFormat('he-IL',{timeZone:'UTC',day:'numeric',month:'long'}).format(new Date(day+'T00:00:00Z'))}</bdi><Icon name="calendar"/></span>
            <input aria-label="תאריך בלוח הבקרה" type="date" value={day} max="9999-12-30"
              onClick={event=>{try {event.currentTarget.showPicker?.();}catch {/* Native input remains available. */}}}
              onChange={event=>choose(event.target.value)}/>
          </span>
        </label>
        <label>ספרים <select aria-label="סינון צוות ביומן" value={staff??''} onChange={event=>changeStaff(event.target.value?resourceId(event.target.value):undefined)}>
          <option value="">כל הצוות</option>{allGroups.map(group=><option key={group.id} value={group.id}>{group.name}</option>)}
          {!selectedExists&&staff&&<option value={staff}>הספר שנבחר (אין תורים)</option>}
        </select></label>
      </div>
      <div className="dashboard-filter-tools">
        <span className="dashboard-clock">{dayData?'שעון המספרה בעת העדכון: '+dayData.clock:clockDay?'לפי שעון המספרה':'שעון המספרה אינו זמין'}</span>
        <button type="button" onClick={chooseToday} disabled={!serverToday||day===today}>היום</button>
        <button type="button" className="dashboard-refresh" disabled={busy} onClick={()=>{refresh();options.reload();notices.reload();}}>רענון</button>
      </div>
    </div>
    <div ref={content} className="dashboard-layout">
      <section className="dashboard-card dashboard-next" aria-labelledby="dashboard-next-title">
        <h2 id="dashboard-next-title">התור הבא בכל הצוות</h2><p className="dashboard-sub">ביום שנבחר, ללא תלות בסינון ספר.</p>
        {dayData?day<dayData.today?<p className="dashboard-empty">זהו יום שעבר. אין תור הבא ביום הזה.</p>
          :dayData.next.length?dayData.next.map(item=><div className="dashboard-next-row" key={item.appointment_id}>
              <bdi className="dashboard-next-time">{timeOf(item.start_datetime)}</bdi>
              <div><b><bdi>{item.customer_name}</bdi></b><small><bdi>{item.staff_name}</bdi> · {item.items.map(service=><bdi key={service.service_id}>{service.service_name} </bdi>)}</small></div>
              <OwnerLink className="dashboard-secondary" base={base} target={detail(item.appointment_id)} navigate={navigate} label={'פרטי תור '+item.customer_name+' · '+item.staff_name+' · '+timeOf(item.start_datetime)}>פרטי תור</OwnerLink>
            </div>):<p className="dashboard-empty">אין תורים נוספים ביום הזה.</p>
          :<p className="dashboard-empty" role="status">{noSummary||stale?'לא ניתן לקבוע את התור הבא מתוך תמונת מצב חלקית.':summary?'שעון המספרה אינו זמין; לא ניתן לקבוע את התור הבא.':'טוענים את תורי הצוות…'}</p>}
      </section>

      <section className="dashboard-card dashboard-summary" aria-labelledby="dashboard-summary-title">
        <h2 id="dashboard-summary-title">סיכום יומי · כל הצוות</h2>
        <div className="dashboard-metrics">{['תורים שנרשמו','תורים פעילים','הושלמו','בוטלו / לא הגיעו'].map((label,i)=>
          <div className="dashboard-metric" key={label}><b aria-label={summary?undefined:'נתון לא זמין'}>{summary?summary.counts[i]:'—'}</b><span>{label}</span></div>)}</div>
        {noSummary||stale?<p className="dashboard-sub">הסיכום אינו זמין כתמונת מצב מלאה אחת. אפשר לרענן או לפתוח את היומן.</p>:
          <p className="dashboard-sub">לפי יום תחילת התור.</p>}
      </section>

      <section className="dashboard-card dashboard-alerts" aria-labelledby="dashboard-alerts-title">
        <h2 id="dashboard-alerts-title">לתשומת לב</h2><p className="dashboard-sub">כל הצוות · היום שנבחר · הודעות אחרונות.</p>
        {notices.loadError&&<p role="alert">לא ניתן לעדכן את ההודעות האחרונות. {notices.panel?'מוצגות ההודעות מהטעינה האחרונה.':''}</p>}
        {!readOnly&&!notices.panel&&!notices.loadError&&<p role="status">טוענים הודעות…</p>}
        {!dayData&&<p className="dashboard-sub">{summary?'שעון המספרה אינו זמין; תזכורות הזמן אינן זמינות.':'לא ניתן לחשב תזכורות מהיומן עד לטעינה מלאה ועדכנית.'}</p>}
        {alerts.length?alerts.map(alert=><div className="dashboard-alert-row" key={alert.key}>
          <div><b><bdi>{alert.title}</bdi></b><small><bdi>{alert.description}</bdi></small></div>
          <OwnerLink className="dashboard-secondary" base={base} target={detail(alert.id,alert.date)} navigate={navigate} label={'בדיקת התור: '+alert.title+' · '+alert.description}>בדיקה</OwnerLink>
        </div>):canSayEmpty?<p className="dashboard-empty">אין מצבים להצגה בנתונים שנטענו.</p>:null}
      </section>

      <section className="dashboard-agenda" aria-labelledby="dashboard-agenda-title">
        <div className="dashboard-section-head"><div><h2 id="dashboard-agenda-title" ref={heading} tabIndex={-1}>{serverToday&&day===serverToday?'יומן היום':'יומן היום שנבחר'} · לפי ספר</h2>
          {!!pages.length&&<span className="dashboard-sub">מוצגים {visible} תורים ביומן</span>}</div>
          <OwnerLink base={base} target={'owner/calendar?date='+day} navigate={navigate}>ליומן המלא</OwnerLink>
        </div>
        {stale&&<OwnerError message={stale} retry={refresh}/>}
        {pages.length>1&&!stale&&<p className="dashboard-banner" role="status">היום כולל מספר עמודי תורים. מוצגות הרשומות שהתקבלו; אין סיכום אטומי אחד.</p>}
        {options.error!==undefined&&<OwnerError message="רשימת אנשי הצוות לא נטענה. ניתן לסנן לפי הספרים בתורים שהתקבלו." retry={options.reload}/>}
        {!pages.length&&!stale?<p role="status">טוענים את התורים…</p>:pages.length>0&&<div className="dashboard-card dashboard-team">
          {groups.length?groups.map(group=><section className="dashboard-member" key={group.id}>
            <header><span className="dashboard-avatar" aria-hidden="true">{Array.from(group.name.trim())[0]??'ס'}</span><h3><bdi>{group.name}</bdi></h3><small>{group.appointments.length} תורים מוצגים</small></header>
            {group.appointments.length?<ul>{group.appointments.map(item=><li className="dashboard-appointment" key={item.appointment_id} data-appointment-id={item.appointment_id}>
              <span className="dashboard-time"><bdi>{timeOf(item.start_datetime)}–{timeOf(item.end_datetime)}</bdi>
                {(item.start_datetime.slice(0,10)!==day||item.end_datetime.slice(0,10)!==day)&&<small><bdi>{item.start_datetime.slice(0,10)} → {item.end_datetime.slice(0,10)}</bdi></small>}</span>
              <div><b><bdi>{item.customer_name}</bdi></b><small>{item.items.map(service=><bdi key={service.service_id}>{service.service_name} </bdi>)}</small></div>
              <span className={'dashboard-flag dashboard-'+item.status.toLowerCase()}>{statuses[item.status]}</span>
              <OwnerLink className="dashboard-secondary" base={base} target={detail(item.appointment_id,item.start_datetime.slice(0,10))} navigate={navigate} label={'פרטי תור '+item.customer_name+' · '+item.staff_name+' · '+timeOf(item.start_datetime)}>פרטים</OwnerLink>
            </li>)}</ul>:<p className="dashboard-empty">{summary?'אין תורים לספר זה ביום שנבחר.':'אין תורים לספר זה ברשומות שהתקבלו.'}</p>}
          </section>):<p className="dashboard-empty">{summary?'אין תורים בטווח שנבחר.':'לא התקבלו תורים להצגה.'}</p>}
        </div>}
      </section>
    </div>
  </>;
}
