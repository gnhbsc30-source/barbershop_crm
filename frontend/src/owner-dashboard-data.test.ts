import assert from 'node:assert/strict';
import test from 'node:test';
import {dashboardAlerts,dashboardClock,dashboardDay,dashboardGroups,dashboardRows,dashboardSummary} from './owner-dashboard-data.ts';
import type {Appointment, CalendarPage} from './owner-api';
import type {ResourceId} from './transport';
const id=(n:number)=>String(n) as ResourceId;
const zone='Asia/Jerusalem';
const day='2027-01-04';
const appointment=(n:number,start:string,status:Appointment['status']='BOOKED',staff=1,end='2027-01-04T12:00:00'):Appointment=>({
  appointment_id:id(n),staff_id:id(staff),staff_name:'אותו שם',customer_name:'לקוח '+n,start_datetime:start,end_datetime:end,status,
  items:[{service_id:id(1),service_name:'תספורת',duration_minutes:30,price:'80.00'}],total_duration_minutes:30,total_price:'80.00',currency:'ILS',
});
const page=(appointments:Appointment[],next_cursor:string|null=null):CalendarPage=>({business_timezone:zone,appointments,next_cursor});
test('team next is exact civil time, parallel ties sorted by lossless id, final statuses excluded',()=>{
  const rows=[appointment(10,day+'T10:15:00','BOOKED',2),appointment(2,day+'T10:15:00','BOOKED',1),
    appointment(3,day+'T10:14:59.999999'),appointment(4,day+'T10:15:00','CANCELLED'),appointment(5,day+'T11:00:00')];
  const result=dashboardDay(rows,day,new Date('2027-01-04T08:15:00Z'),zone);
  assert.deepEqual(result.next.map(row=>row.appointment_id),[id(2),id(10)]);
  assert.deepEqual(result.counts,[5,4,0,1]);
  assert.deepEqual(dashboardDay(rows,day,new Date('2027-01-04T08:15:00.001Z'),zone).next.map(row=>row.appointment_id),[id(5)]);
});
test('reminder exactly +5 minutes, never changes status; crossing midnight remains out of daily totals',()=>{
  const crossing=appointment(1,'2027-01-03T23:50:00','BOOKED',1,day+'T00:20:00');
  const booked=appointment(2,day+'T00:00:00.123000');
  const rows=[crossing,booked];
  assert.equal(dashboardDay(rows,day,new Date('2027-01-03T22:05:00.122Z'),zone).reminders.length,0);
  const result=dashboardDay(rows,day,new Date('2027-01-03T22:05:00.123Z'),zone);
  assert.deepEqual(result.reminders.map(row=>row.appointment_id),[id(2)]);
  assert.deepEqual(result.counts,[1,1,0,0]);
  assert.equal(result.next.length,0);
  assert.equal(booked.status,'BOOKED');
  assert.equal(dashboardGroups(rows,[])[0].appointments.length,2);
});
test('past day has no next; a future day takes first booked; grouping distinct ids and inactive rows',()=>{
  const rows=[appointment(1,day+'T09:00:00','CANCELLED',1),appointment(2,day+'T09:30:00','BOOKED',2),appointment(3,day+'T10:30:00','COMPLETED',3)];
  assert.equal(dashboardDay(rows,day,new Date('2027-01-05T08:00:00Z'),zone).next.length,0);
  assert.deepEqual(dashboardDay(rows,day,new Date('2027-01-03T19:00:00Z'),zone).next.map(row=>row.appointment_id),[id(2)]);
  const staff=[{staff_id:id(1),staff_name:'אותו שם'},{staff_id:id(2),staff_name:'אותו שם'},{staff_id:id(4),staff_name:'ספר ללא תורים'}];
  assert.deepEqual(dashboardGroups(rows,staff).map(group=>[group.id,group.appointments.length]),[[id(1),1],[id(2),1],[id(4),0],[id(3),1]]);
  assert.deepEqual(dashboardGroups(rows,staff,id(2)).map(group=>group.id),[id(2)]);
});
test('multi-page/partial/stale/duplicate projections never claim authoritative counts or next',()=>{
  const first=appointment(1,day+'T10:00:00'),second=appointment(2,day+'T11:00:00');
  assert.equal(dashboardRows([], '').authoritative,false);
  assert.equal(dashboardRows([page([first])], '').authoritative,true);
  assert.equal(dashboardRows([page([first],'more')], '').authoritative,false);
  assert.equal(dashboardRows([page([first]),page([second])], '').authoritative,false);
  assert.equal(dashboardRows([page([first,first])], '').authoritative,false);
  assert.equal(dashboardRows([page([first])], 'stale').authoritative,false);
  assert.equal(dashboardRows([page([first],'more'),page([second])],'').appointments.length,2);
});
test('real notice matching selected day is deduplicated against cancelled row; reschedule out of day still visible',()=>{
  const row=appointment(1,day+'T10:00:00','CANCELLED');
  const summary=dashboardDay([row],day,new Date('2027-01-04T08:40:00Z'),zone);
  const result=dashboardAlerts(day,summary,{cutoff_hours:4,enabled:true,notices:[
    {appointment_id:id(1),start_datetime:day+'T10:00:00',cancelled_at:day+'T08:00:00'},
    {appointment_id:id(2),start_datetime:'2027-01-05T10:00:00',cancelled_at:day+'T08:00:00'}],
    reschedule_notices:[{notice_id:id(3),appointment_id:id(4),staff_id:id(1),previous_start:day+'T11:00:00',
      previous_end:day+'T11:30:00',new_start:'2027-01-05T11:00:00',new_end:'2027-01-05T11:30:00'}]});
  assert.deepEqual(result.map(alert=>[alert.id,alert.date]),[[id(1),day],[id(4),'2027-01-05']]);
});

test('server offset timestamp and microsecond boundary, missing clock retains counts',()=>{
  const rows=[appointment(1,day+'T10:10:00.123456'),appointment(2,day+'T10:15:00.123456')];
  const observed=dashboardClock({...page(rows),calendar_clock_ready:true,calendar_as_of:day+'T10:15:00.123456+02:00'})!;
  const result=dashboardDay(rows,day,observed.instant,zone,observed.fraction);
  assert.equal(result.reminders.length,1);assert.deepEqual(result.next.map(item=>item.appointment_id),[id(2)]);
  const earlier=dashboardClock({...page(rows),calendar_clock_ready:true,calendar_as_of:day+'T10:15:00.123455+02:00'})!;
  assert.equal(dashboardDay(rows,day,earlier.instant,zone,earlier.fraction).reminders.length,0);
  assert.equal(dashboardClock(page(rows)),undefined);
  assert.equal(dashboardClock({...page(rows),calendar_clock_ready:false,calendar_as_of:null}),undefined);
  assert.equal(dashboardClock({...page(rows),calendar_clock_ready:true,calendar_as_of:day+'T10:15:00'}),undefined);
  assert.deepEqual(dashboardSummary(rows,day).counts,[2,2,0,0]);
});
