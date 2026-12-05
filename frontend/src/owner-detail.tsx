import {useEffect, useState} from 'react';
import type {FormEvent} from 'react';
import {ApiError} from './api';
import {catalogPath, ownerRequest} from './owner-api';
import type {Detail, Options} from './owner-api';
import {AppointmentWhen, OwnerError, ownerError, statuses, useOwnerAction, useOwnerRead} from './owner-common';
import {minuteOf, movedStartAt, timeOf, validDay} from './owner-date';
import {resourceId} from './transport';
import type {ResourceId} from './transport';
import {OwnerLink} from './owner-navigation';
import {OwnerStatusActions} from './owner-status-actions';
import type {DetailFeedback} from './owner-status-actions';
import {availableStatusActions} from './owner-status';
import type {FinalStatus} from './owner-status';

export function OwnerDetail({slug, base, navigate, id, day, csrf, newlySaved, onSessionLost}: {
  slug: string; base: string; navigate: (target: string) => void; id: ResourceId; day: string; csrf: string; newlySaved: boolean; onSessionLost: () => void;
}) {
  const path = '/appointments/' + id;
  const result = useOwnerRead<Detail>(slug, path, onSessionLost);
  const [feedback, setFeedback] = useState<DetailFeedback>();
  const [choice, setChoice] = useState<FinalStatus>();
  const [moving, setMoving] = useState(false);
  const appointment = result.data;
  const etag = result.headers?.get('ETag');
  const versioned = etag && /^"[a-f0-9]{64}"$/.test(etag);
  const reload = () => {setMoving(false); setChoice(undefined); result.reload();};
  const [now, setNow] = useState(() => new Date());
  const booked = appointment?.status === 'BOOKED';
  useEffect(() => {
    if (!booked) return;
    setNow(new Date());
    const timer = window.setInterval(() => setNow(new Date()), 250);
    return () => window.clearInterval(timer);
  }, [booked]);
  const actions = booked ? availableStatusActions(appointment.start_datetime, now) : [];
  const editable = actions.includes('CANCELLED');
  return <section className="owner-panel">
    <p><OwnerLink base={base} target={'owner/calendar?date=' + day} navigate={navigate}>חזרה ליומן</OwnerLink></p>
    <h2>פרטי תור</h2>
    {newlySaved && !feedback && appointment && <p role="status">התור נשמר.</p>}
    {feedback && <p role={feedback.kind}>{feedback.message}</p>}
    {result.error !== undefined ? <OwnerError message={ownerError(result.error, 'לא ניתן לטעון את פרטי התור.')} retry={result.reload}/>
      : !appointment ? <p role="status">טוענים את פרטי התור…</p> : <>
        <AppointmentWhen appointment={appointment}/>
        <dl className="owner-detail-data">
          <dt>לקוח</dt><dd><bdi>{appointment.customer_name}</bdi></dd>
          <dt>איש צוות</dt><dd><bdi>{appointment.staff_name}</bdi></dd>
          <dt>מצב</dt><dd>{statuses[appointment.status]}</dd>
          {appointment.customer_phone && <><dt>טלפון</dt><dd><bdi>{appointment.customer_phone}</bdi></dd></>}
          {appointment.notes && <><dt>הערה</dt><dd className="owner-note"><bdi>{appointment.notes}</bdi></dd></>}
          <dt>מחיר כולל</dt><dd><bdi>{appointment.total_price} ₪</bdi></dd>
          <dt>משך</dt><dd>{appointment.total_duration_minutes} דקות</dd>
        </dl>
        <h3>שירותים בתור</h3>
        <ul>{appointment.items.map(item => <li key={item.service_id}><bdi>{item.service_name}</bdi> · {item.duration_minutes} דקות · <bdi>{item.price} ₪</bdi></li>)}</ul>
        {appointment.status === 'BOOKED' && !versioned &&
          <p role="alert">לא ניתן לאמת את גרסת התור. רעננו את הדף לפני שינוי.</p>}
        {(editable || moving) && versioned && !choice && <Move slug={slug} path={path} csrf={csrf} etag={etag}
          appointment={appointment} onSessionLost={onSessionLost} reload={reload} feedback={setFeedback}
          editing={moving} setEditing={setMoving} editable={editable}/>}
        {appointment.status === 'BOOKED' && versioned && !moving &&
          <OwnerStatusActions slug={slug} path={path} csrf={csrf} etag={etag} appointment={appointment}
            onSessionLost={onSessionLost} reload={reload} feedback={setFeedback} actions={actions} choice={choice} setChoice={setChoice}/>}
      </>}
  </section>;
}

function Move({slug, path, csrf, etag, appointment, onSessionLost, reload, feedback, editing, setEditing, editable}: {
  slug: string; path: string; csrf: string; etag: string; appointment: Detail; onSessionLost: () => void;
  reload: () => void; feedback: (value: DetailFeedback | undefined) => void;
  editing: boolean; editable: boolean; setEditing: (value: boolean) => void;
}) {
  const [date, setDate] = useState(appointment.start_datetime.slice(0, 10));
  const [time, setTime] = useState(minuteOf(appointment.start_datetime));
  const [staff, setStaff] = useState(appointment.staff_id);
  const options = useOwnerRead<Options>(slug, editing ? catalogPath(appointment.items.map(item => item.service_id)) : null, onSessionLost);
  const {act, busy} = useOwnerAction();
  const nextStart = movedStartAt(appointment.start_datetime, date, time);
  const changedStaff = staff !== appointment.staff_id;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!editable || !options.data || !validDay(date) || !/^\d\d:\d\d$/.test(time) || (!nextStart && !changedStaff)) return;
    void act(async signal => {
      feedback(undefined);
      try {
        await ownerRequest<Detail>(slug, path, signal, {method: 'PATCH', csrf, etag, payload: {
          ...(changedStaff ? {staff_id: staff} : {}), ...(nextStart ? {start_datetime: nextStart} : {}),
        }});
        if (!signal.aborted) {
          feedback({kind: 'status', message: 'התור הוזז.'});
          reload();
        }
      } catch (error) {
        if (signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) {onSessionLost(); return;}
        const known = error instanceof ApiError && error.status < 500;
        feedback({kind: 'alert', message: known ? ownerError(error, 'לא ניתן להזיז את התור למועד שבחרתם.')
          : 'לא התקבל אישור להזזה. בדקו את השעה המעודכנת לפני ניסיון נוסף.'});
        if (!known || (error instanceof ApiError && [404, 412].includes(error.status))) reload();
      }
    });
  }
  if (!editing) return <button type="button" onClick={() => {feedback(undefined); setEditing(true);}}>הזזת תור</button>;
  return <form onSubmit={submit}>
    <h3>הזזת תור</h3>
    <p>השירותים והמחיר של התור נשארים ללא שינוי.</p>
    {options.error !== undefined && <OwnerError message="לא ניתן לטעון את רשימת אנשי הצוות להזזה." retry={options.reload}/>}
    {!options.data && options.error === undefined && <p role="status">טוענים אנשי צוות…</p>}
    <label className="owner-stack-label">איש צוות לתור<select value={staff} disabled={busy || !options.data}
      onChange={event => setStaff(resourceId(event.target.value))}>
      {!options.data?.staff.some(member => member.staff_id === appointment.staff_id) &&
        <option value={appointment.staff_id} disabled>{appointment.staff_name}</option>}
      {options.data?.staff.map(member => <option key={member.staff_id} value={member.staff_id}>{member.staff_name}</option>)}
    </select></label>
    <label className="owner-stack-label">תאריך חדש<input type="date" required value={date} disabled={busy} onChange={event => setDate(event.target.value)}/></label>
    <label className="owner-stack-label">שעה חדשה<input type="time" required value={time} disabled={busy} onChange={event => setTime(event.target.value)}/></label>
    {timeOf(appointment.start_datetime) !== minuteOf(appointment.start_datetime) &&
      <p>שעת התור המדויקת: <bdi>{timeOf(appointment.start_datetime)}</bdi>. שינוי תאריך בלבד ישמור על השעה הזו.</p>}
    {!editable && <p role="status">כבר לא ניתן להזיז את התור הזה.</p>}
    <div className="owner-actions">
      <button disabled={!editable || busy || !options.data?.staff.some(member => member.staff_id === staff) || (!nextStart && !changedStaff)}>שמירת מועד חדש</button>
      <button type="button" disabled={busy} onClick={() => setEditing(false)}>ביטול עריכה</button>
    </div>
  </form>;
}
