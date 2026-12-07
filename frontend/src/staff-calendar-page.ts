import type {ResourceId} from './transport';

type CalendarRow = {appointment_id: ResourceId};

export function mergeStaffCalendarPage<Row extends CalendarRow>(previous: readonly Row[], next: readonly Row[]): Row[] {
  // The server orders the next slice after the last cursor. If a moved
  // appointment reappears there, the next slice has the authoritative row.
  // Drop the stale copy before appending so the frontend respects that order.
  const current = new Set(next.map(row => row.appointment_id));
  return [...previous.filter(row => !current.has(row.appointment_id)), ...next];
}
