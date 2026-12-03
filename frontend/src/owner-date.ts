// Server times are business-local wall times. UTC here only performs civil-date arithmetic.
const businessZone = 'Asia/Jerusalem';
const businessTime = new Intl.DateTimeFormat('en-GB', {timeZone: businessZone, timeStyle: 'medium', hourCycle: 'h23'});

export function businessDay(now: Date, zone = businessZone) {
  const parts = new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'})
    .formatToParts(now);
  const part = (name: Intl.DateTimeFormatPartTypes) => parts.find(p => p.type === name)?.value;
  return [part('year'), part('month'), part('day')].join('-');
}

export function businessNow(now: Date) {
  return businessDay(now) + 'T' + businessTime.format(now);
}

export function validDay(day: string): boolean {
  if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(day) || day.startsWith('0000')) return false;
  const stamp = Date.parse(day + 'T00:00:00Z');
  return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === day;
}

export function shiftDay(day: string, by: number): string {
  const shifted = new Date(Date.parse(day + 'T00:00:00Z') + by * 86_400_000);
  return shifted.toISOString().slice(0, 10);
}

export function startAt(day: string, time: string): string {
  return day + 'T' + time + ':00';
}

export const minuteOf = (value: string) => value.slice(11, 16);

export function timeOf(value: string): string {
  const clock = value.slice(11).replace(/\.(\d*?[1-9])?0+$/, (_, fraction) => fraction ? '.' + fraction : '');
  return clock.length === 8 && clock.endsWith(':00') ? clock.slice(0, 5) : clock;
}

// The time input edits whole minutes. A date-only move must carry the
// original server clock, not round it through the input or a Date object.
export function movedStartAt(original: string, day: string, minute: string): string | undefined {
  if (minute !== minuteOf(original)) return startAt(day, minute);
  if (day !== original.slice(0, 10)) return day + 'T' + original.slice(11);
  return undefined;
}

export function labelDay(day: string): string {
  return new Intl.DateTimeFormat('he-IL', {timeZone: 'UTC', weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'})
    .format(new Date(day + 'T00:00:00Z'));
}
