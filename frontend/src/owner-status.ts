import {businessNow} from './owner-date.ts';
import type {Appointment} from './owner-api';

export type FinalStatus = Exclude<Appointment['status'], 'BOOKED'>;

// Preview only. The server makes the final decision using its own clock.
// Compare civil times as in the local scheduling backend, preserving fractional seconds.
export function availableStatusActions(start: string, now: Date): FinalStatus[] {
  const exactStart = start.slice(0, 19) + '.' + start.slice(20).padEnd(6, '0');
  const exactNow = businessNow(now) + '.' + String(now.getUTCMilliseconds()).padStart(3, '0') + '000';
  if (exactNow < exactStart) return ['CANCELLED'];
  const fiveMinutesLater = new Date(Date.parse(start.slice(0, 19) + 'Z') + 300_000);
  const noShowFrom = fiveMinutesLater.toISOString().slice(0, 19) + exactStart.slice(19);
  return exactNow >= noShowFrom ? ['COMPLETED', 'NO_SHOW'] : ['COMPLETED'];
}
