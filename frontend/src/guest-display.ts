// Charge transit time against the server's remaining lifetime. Some platforms
// pause the monotonic clock during sleep. Neither clock may extend a grant.
export function displayMilliseconds(header: string | null, elapsed: number, wallElapsed: number) {
  if (!header || !/^[1-9]\d{0,3}$/.test(header) || elapsed < 0 || wallElapsed < 0) return 0;
  const ttl = Number(header);
  if (ttl > 5000) return 0;
  // Leave scheduling room before the five-second demo ceiling.
  return Math.max(0, Math.floor(Math.min(4750, ttl) - Math.max(elapsed, wallElapsed)));
}
