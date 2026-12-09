import {useEffect, useState} from 'react';
import {ApiError} from './api';
import {ownerRequest} from './owner-api';
import {useOwnerAction} from './owner-common';
import {labelDay, timeOf} from './owner-date';
import type {ResourceId} from './transport';

type Member = {staff_id: ResourceId; staff_name: string; enabled: boolean; version: string};
type Move = {notice_id: ResourceId; staff_name: string; previous_start: string; new_start: string};
type Team = {staff: Member[]; moves: Move[]};

export function OwnerTeam({slug, csrf, onSessionLost}: {slug: string; csrf: string; onSessionLost: () => void}) {
  const [data, setData] = useState<Team>();
  const [readError, setReadError] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [intent, setIntent] = useState<{id: ResourceId; enabled: boolean; ack: boolean}>();
  const [status, setStatus] = useState('');
  const {act, busy} = useOwnerAction();

  useEffect(() => {
    if (busy) return;
    let active: AbortController | undefined;
    function poll() {
      if (active || document.visibilityState === 'hidden') return;
      const controller = new AbortController();
      active = controller;
      ownerRequest<Team>(slug, '/staff-permissions', controller.signal).then(({value}) => {
        if (controller.signal.aborted) return;
        setData(value);
        setReadError(false);
        if (intent) {
          const current = value.staff.find(member => member.staff_id === intent.id);
          setStatus(current?.enabled === intent.enabled
            ? (intent.ack ? 'ההרשאה עודכנה.' : 'מצב ההרשאה אומת מול השרת.')
            : 'השינוי לא בתוקף. מצב ההרשאה הנוכחי מוצג כאן.');
          setIntent(undefined);
        }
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
  }, [slug, onSessionLost, refresh, busy, intent]);

  function change(member: Member) {
    if (readError || intent || busy) return;
    const enabled = !member.enabled;
    void act(async signal => {
      setStatus('');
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
      if (!signal.aborted) setIntent({id:member.staff_id, enabled, ack});
    });
  }

  return <section className="owner-panel">
    <h2>צוות והרשאות</h2>
    <p>ברירת המחדל היא צפייה בלבד. הרשאת הזזה מאפשרת לספר לשנות תאריך ושעה בתורים העתידיים שלו בלבד.</p>
    {readError && <><p role="alert">לא ניתן לאמת את ההרשאות כרגע.</p>
      <button type="button" onClick={() => setRefresh(n => n + 1)}>רענון ההרשאות</button></>}
    {!data && !readError && <p role="status">טוענים את הצוות…</p>}
    {data && !data.staff.length && <p>אין ספרים עם חשבון פעיל בסביבת הפיתוח.</p>}
    {data && <ul className="team-permissions" role="list">{data.staff.map(member =>
      <li key={member.staff_id}>
        <strong><bdi>{member.staff_name}</bdi></strong>
        <label><input type="checkbox" checked={member.enabled}
          aria-label={`אפשר להזיז תורים: ${member.staff_name}`}
          disabled={busy || readError || Boolean(intent)} onChange={() => change(member)}/> אפשר להזיז תורים</label>
        <span>{member.enabled ? 'הרשאת הזזה פעילה' : 'צפייה בלבד'}</span>
      </li>)}</ul>}
    <p role="status">{busy || intent ? 'בודקים את מצב ההרשאה בשרת…' : status}</p>
    <h3>הזזות אחרונות שביצע הצוות</h3>
    {data && (data.moves.length ? <ol>{data.moves.map(move =>
      <li key={move.notice_id}><bdi>{move.staff_name}</bdi> שינה תור מ{labelDay(move.previous_start.slice(0, 10))}
        {' בשעה '}<bdi>{timeOf(move.previous_start)}</bdi> ל{labelDay(move.new_start.slice(0, 10))}
        {' בשעה '}<bdi>{timeOf(move.new_start)}</bdi>.</li>)}</ol> : <p>אין הזזות מתועדות.</p>)}
  </section>;
}
