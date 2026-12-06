export function timeOf(value: string): string {
  const clock = value.slice(11).replace(/\.(\d*?[1-9])?0+$/, (_, fraction) => fraction ? '.' + fraction : '');
  return clock.length === 8 && clock.endsWith(':00') ? clock.slice(0, 5) : clock;
}
