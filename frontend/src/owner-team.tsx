import {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {OwnerInvites} from './staff-invite';
import {ApiError} from './api';
import {ownerRequest} from './owner-api';
import {useOwnerAction} from './owner-common';
import {labelDay, timeOf} from './owner-date';
import type {ResourceId} from './transport';

type Member = {staff_id: ResourceId; staff_name: string; enabled: boolean; version: string};
type Move = {notice_id: ResourceId; staff_name: string; previous_start: string; new_start: string};
type Team = {staff: Member[]; moves: Move[]; next_after_id: ResourceId | null};
type Change = {id: ResourceId; wanted: boolean; acknowledged: boolean; state: 'verifying' | 'uncertain' | 'observed'};

function permissionMessage(change: Change | undefined, data: Team | undefined) {
  if (!change || change.state === 'verifying') return '';
  const member = data?.staff.find(row => row.staff_id === change.id);
  if (!member) return 'הספר כבר לא מופיע בעמוד הזה. רעננו את הצוות.';
  if (change.state === 'uncertain') return 'לא התקבל אישור לשמירה. מוצג המצב האחרון שקיבלנו מהשרת. נבדוק שוב אוטומטית.';
  if (change.acknowledged && member.enabled === change.wanted) return 'ההרשאה עודכנה.';
  return `ההרשאה של ${member.staff_name} ${member.enabled ? 'פעילה' : 'כבויה'} כעת.`;
}

export function OwnerTeam({slug, csrf, onSessionLost}: {slug: string; csrf: string; onSessionLost: () => void}) {
  const [data, setData] = useState<Team>();
  const [readError, setReadError] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [change, setChange] = useState<Change>();
  const [cursors, setCursors] = useState<Array<ResourceId | null>>([null]);
  const after = cursors.at(-1);
  const rosterHeading = useRef<HTMLHeadingElement>(null);
  const pageChanged = useRef(false);
  const verifying = change?.state === 'verifying';
  const status = readError ? '' : permissionMessage(change, data);
  const {act, busy} = useOwnerAction();

  useEffect(() => {
    if (busy) return;
    let active: AbortController | undefined;
    function poll() {
      if (active || document.visibilityState === 'hidden') return;
      const controller = new AbortController();
      active = controller;
      const path = '/staff-permissions' + (after ? '?' + new URLSearchParams({after_id: after}) : '');
      ownerRequest<Team>(slug, path, controller.signal).then(({value}) => {
        if (controller.signal.aborted) return;
        setData(value);
        setReadError(false);
        setChange(current => {
          if (!current || current.state === 'observed') return current;
          const member = value.staff.find(row => row.staff_id === current.id);
          if (member?.enabled === current.wanted || current.acknowledged || !member) {
            return {...current, state:'observed'};
          }
          if (current.state === 'uncertain') return current;
          return {...current, state:'uncertain'};
        });
      }).catch(failure => {
        if (controller.signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) onSessionLost();
        else setReadError(true);
      }).finally(() => {active = undefined;});
    }
    poll();
    const timer = window.setInterval(poll, 30_000);
    document.addEventListener('visibilitychange', poll);
    return () => {
      active?.abort();
      clearInterval(timer);
      document.removeEventListener('visibilitychange', poll);
    };
  }, [slug, onSessionLost, refresh, busy, after]);

  function flip(member: Member) {
    if (readError || verifying || busy) return;
    const enabled = !member.enabled;
    void act(async signal => {
      setChange(undefined);
      let ack = false;
      try {
        await ownerRequest(slug, '/staff-permissions/' + member.staff_id, signal,
          {method:'PATCH', csrf, etag:member.version, payload:{enabled}});
        ack = true;
      } catch (failure) {
        if (signal.aborted) return;
        if (failure instanceof ApiError && (failure.status === 401 || failure.message === 'CSRF_FAILED')) {
          onSessionLost();
          return;
        }
      }
      if (!signal.aborted) setChange({id:member.staff_id, wanted:enabled, acknowledged:ack, state:'verifying'});
    });
  }

  // Move focus after the new page label renders, even while loading.
  // Do not move it when a poll completes or the user is elsewhere.
  useLayoutEffect(() => {
    if (!pageChanged.current) return;
    pageChanged.current = false;
    rosterHeading.current?.focus();
  }, [after]);

  function page(next: Array<ResourceId | null>) {
    if (busy || verifying) return;
    setChange(undefined);
    setData(undefined);
    setReadError(false);
    pageChanged.current = true;
    setCursors(next);
  }

  return <section className="owner-panel">
    <h2>צוות והרשאות</h2>
    <OwnerInvites slug={slug} csrf={csrf}/>
    <p>ברירת המחדל היא צפייה בלבד. הרשאת הזזה מאפשרת לספר לשנות תאריך ושעה בתורים העתידיים שלו בלבד.</p>
    <h3 ref={rosterHeading} tabIndex={-1}>רשימת הצוות, עמוד {cursors.length}</h3>
    {readError && <><p role="alert">לא ניתן לאמת את ההרשאות כרגע.</p>
      <button type="button" onClick={() => {
        rosterHeading.current?.focus();
        setRefresh(n => n + 1);
      }}>רענון ההרשאות</button></>}
    {!data && !readError && <p role="status">טוענים את הצוות…</p>}
    {data && !data.staff.length && <p>{after ? 'אין ספרים בעמוד הזה.' : 'אין ספרים עם חשבון פעיל בסביבת הפיתוח.'}</p>}
    {data && <ul className="team-permissions" role="list">{data.staff.map(member =>
      <li key={member.staff_id}>
        <strong><bdi>{member.staff_name}</bdi></strong>
        <label><input type="checkbox" checked={member.enabled}
          aria-label={`אפשר להזיז תורים: ${member.staff_name}`}
          disabled={busy || readError || verifying} onChange={() => flip(member)}/> אפשר להזיז תורים</label>
        <span>{member.enabled ? 'הרשאת הזזה פעילה' : 'צפייה בלבד'}</span>
      </li>)}</ul>}
    {(cursors.length > 1 || data?.next_after_id) && <div className="owner-controls" aria-label="עמודי צוות">
      <button type="button" disabled={cursors.length <= 1 || busy || verifying}
        onClick={() => page(cursors.slice(0, -1))}>עמוד קודם</button>
      <span>עמוד {cursors.length}</span>
      <button type="button" disabled={!data?.next_after_id || busy || verifying || readError}
        onClick={() => {if (data?.next_after_id) page([...cursors, data.next_after_id]);}}>עמוד הבא</button>
    </div>}
    <p role="status">{busy || (verifying && !readError) ? 'בודקים את מצב ההרשאה בשרת…' : status}</p>
    {change?.state === 'uncertain' && !readError &&
      <button type="button" disabled={busy} onClick={() => setRefresh(n => n + 1)}>בדיקת מצב ההרשאה עכשיו</button>}
    <h3>הזזות אחרונות שביצע הצוות</h3>
    {data && (data.moves.length ? <ol>{data.moves.map(move =>
      <li key={move.notice_id}><bdi>{move.staff_name}</bdi> שינה תור מ{labelDay(move.previous_start.slice(0, 10))}
        {' בשעה '}<bdi>{timeOf(move.previous_start)}</bdi> ל{labelDay(move.new_start.slice(0, 10))}
        {' בשעה '}<bdi>{timeOf(move.new_start)}</bdi>.</li>)}</ol> : <p>אין הזזות מתועדות.</p>)}
  </section>;
}
