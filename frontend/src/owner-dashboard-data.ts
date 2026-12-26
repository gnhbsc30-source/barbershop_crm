import type {Appointment, CalendarPage, Staff} from './owner-api';
import type {OwnerNoticePanel} from './owner-cancellation';
import type {ResourceId} from './transport';
import {businessDay} from './owner-date.ts';

export type DashboardGroup = {id: ResourceId; name: string; appointments: Appointment[]};
export type DashboardAlert = {key: string; id: ResourceId; date: string; title: string; description: string};
const civil = (value: string) => value.slice(0,19) + '.' + value.slice(20).padEnd(6,'0');
const order = (a: Appointment,b: Appointment) => civil(a.start_datetime).localeCompare(civil(b.start_datetime))
  || (BigInt(a.appointment_id)<BigInt(b.appointment_id)?-1:BigInt(a.appointment_id)>BigInt(b.appointment_id)?1:0);
const time = (value: string) => value.slice(11,16);

export function dashboardRows(pages: CalendarPage[], freshnessError: string) {
  const rows = new Map<ResourceId, Appointment>();
  let consistent = true;
  const zone = pages[0]?.business_timezone;
  for (const page of pages) {
    if (page.business_timezone !== zone) consistent = false;
    for (const appointment of page.appointments) {
      if (rows.has(appointment.appointment_id)) consistent = false;
      rows.set(appointment.appointment_id, appointment);
    }
  }
  // The API provides a separate read snapshot per cursor page. Even a
  // completely fetched multi-page agenda cannot claim a single precise day
  // projection under concurrent writes, so suppress summaries/next/reminders.
  return {appointments: [...rows.values()].sort(order), zone,
    authoritative: pages.length === 1 && !pages[0].next_cursor && !freshnessError && consistent};
}

export function dashboardGroups(appointments: Appointment[], staff: Staff[], filter?: ResourceId): DashboardGroup[] {
  const groups = new Map<ResourceId, DashboardGroup>();
  for (const member of staff) groups.set(member.staff_id, {id: member.staff_id,name:member.staff_name,appointments:[]});
  for (const appointment of appointments) {
    if (!groups.has(appointment.staff_id)) groups.set(appointment.staff_id,{id:appointment.staff_id,name:appointment.staff_name,appointments:[]});
    groups.get(appointment.staff_id)!.appointments.push(appointment);
  }
  return [...groups.values()].filter(group => !filter || group.id === filter)
    .map(group => ({...group,appointments:[...group.appointments].sort(order)}));
}

/** Business-local civil scheduling time; never parse server wall times as device time. */
export function dashboardSummary(appointments: Appointment[], day: string) {
  const rows = appointments.filter(item => item.start_datetime.slice(0,10) === day).sort(order);
  const scheduled = rows.filter(item => item.status === 'BOOKED');
  const completed = rows.filter(item => item.status === 'COMPLETED');
  const issues = rows.filter(item => item.status === 'CANCELLED' || item.status === 'NO_SHOW');
  return {rows,scheduled,issues,counts:[rows.length,scheduled.length,completed.length,issues.length]};
}

/** A server timestamp with an explicit offset is required for time hints. */
export function dashboardClock(page: CalendarPage | undefined): {instant:Date;fraction:string} | undefined {
  if (!page?.calendar_clock_ready || typeof page.calendar_as_of !== 'string') return;
  const matched=/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.(\d{1,6}))?(?:[+-]\d{2}:\d{2}|Z)$/.exec(page.calendar_as_of);
  if(!matched)return;
  const instant=new Date(page.calendar_as_of);
  if(Number.isFinite(instant.getTime())) return {instant,fraction:(matched[1]??'').padEnd(6,'0')};
}

export function dashboardDay(appointments: Appointment[], day: string, now: Date, zone: string, fraction=String(now.getUTCMilliseconds()).padStart(3,'0')+'000') {
  const today = businessDay(now,zone);
  const clock = new Intl.DateTimeFormat('en-GB',{timeZone:zone,timeStyle:'medium',hourCycle:'h23'}).format(now);
  const exactNow = today + 'T' + clock + '.' + fraction;
  const summary=dashboardSummary(appointments,day);
  const {scheduled}=summary;
  const upcoming = day < today ? [] : scheduled.filter(item => day > today || civil(item.start_datetime) >= exactNow);
  const next = upcoming.filter(item => civil(item.start_datetime) === civil(upcoming[0].start_datetime));
  const reminders = day === today ? scheduled.filter(item => {
    const start = civil(item.start_datetime);
    const threshold = new Date(Date.parse(start.slice(0,19) + 'Z')+300_000).toISOString().slice(0,19)+start.slice(19);
    return exactNow >= threshold;
  }) : [];
  return {...summary,today,clock:clock.slice(0,5),next,reminders};
}

export function dashboardAlerts(day: string, dayData: Pick<ReturnType<typeof dashboardDay>,'reminders'|'issues'> | undefined, notices?: OwnerNoticePanel) {
  const alerts: DashboardAlert[] = [];
  for (const item of dayData?.reminders ?? []) alerts.push({key:'late:'+item.appointment_id,id:item.appointment_id,
    date:day,title:'נדרש עדכון סטטוס',description:time(item.start_datetime)+' · '+item.customer_name+' · '+item.staff_name});
  const customerCancelled = new Set(notices?.notices.filter(notice => notice.start_datetime.slice(0,10) === day)
    .map(notice => notice.appointment_id));
  for (const item of dayData?.issues ?? []) alerts.push({key:'issue:'+item.appointment_id,id:item.appointment_id,date:day,
    title:(item.status==='NO_SHOW'?'לא הגיע':customerCancelled.has(item.appointment_id)?'לקוח ביטל תור':'תור בוטל')+' · '+item.customer_name,
    description:time(item.start_datetime)+' · '+item.staff_name});
  for (const notice of notices?.notices ?? []) {
    if (notice.start_datetime.slice(0,10)!==day || dayData?.issues.some(item=>item.appointment_id===notice.appointment_id)) continue;
    alerts.push({key:'cancel:'+notice.appointment_id,id:notice.appointment_id,date:day,title:'לקוח ביטל תור',
      description:time(notice.start_datetime)});
  }
  for (const notice of notices?.reschedule_notices ?? []) {
    const before=notice.previous_start.slice(0,10),after=notice.new_start.slice(0,10);
    if (before!==day && after!==day) continue;
    alerts.push({key:'move:'+notice.notice_id,id:notice.appointment_id,date:after,title:'לקוח שינה תור',
      description:before+' '+time(notice.previous_start)+' ← '+after+' '+time(notice.new_start)});
  }
  return alerts;
}
