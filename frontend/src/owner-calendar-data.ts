import {useCallback, useEffect, useRef, useState} from 'react';
import {ApiError} from './api';
import {ownerRequest} from './owner-api';
import type {CalendarPage} from './owner-api';
import {ownerError} from './owner-common';

type ReadMode = 'initial' | 'auto' | 'manual' | 'more';
const refreshInterval = 30_000;

// The appointment endpoint, not the bounded notification feed, owns agenda
// freshness. Rebuild loaded pages from fresh cursors instead of mixing old pages
// with a new first page. The component is scoped to one date/staff query.
export function useOwnerCalendarData(slug: string, path: string, onSessionLost: () => void, beforeUpdate: () => void, completeDay = false, verifyScope?: (signal:AbortSignal)=>Promise<boolean>) {
  const [pages, setPages] = useState<CalendarPage[]>([]);
  const [freshnessError, setFreshnessError] = useState('');
  const [paginationError, setPaginationError] = useState('');
  const [busy, setBusy] = useState(false);
  const [receivedAt,setReceivedAt]=useState<number>();
  const latest = useRef<CalendarPage[]>([]);
  const active = useRef<{mode: ReadMode; controller: AbortController} | null>(null);

  const read = useCallback(async (mode: ReadMode) => {
    const previous = latest.current;
    let cursor = mode === 'more' ? previous.at(-1)?.next_cursor : undefined;
    if (mode === 'more' && !cursor) return;
    if (active.current) {
      if (mode === 'auto' || active.current.mode !== 'auto') return;
      active.current.controller.abort();
    }
    const controller = new AbortController();
    const {signal} = controller;
    active.current = {mode, controller};
    if (mode !== 'auto') setBusy(true);
    if (mode === 'more') setPaginationError('');
    const next: CalendarPage[] = mode === 'more' ? [...previous] : [];
    try {
      const depth = completeDay ? 50 : mode === 'auto' ? Math.max(1, previous.length) : 1;
      const seen = new Set<string>();
      for (let i = 0; i < depth; i++) {
        const {value} = await ownerRequest<CalendarPage>(
          slug, path + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''), signal);
        if (signal.aborted) return;
        next.push(value);
        cursor = value.next_cursor;
        if (!cursor) break;
        if (completeDay && seen.has(cursor)) throw new Error('Repeated calendar cursor');
        if (cursor) seen.add(cursor);
      }
      if (completeDay && cursor) throw new Error('Dashboard day exceeds bounded read');
      beforeUpdate();
      latest.current = next;
      setPages(next);
      setReceivedAt(performance.now());
      setPaginationError('');
      // A successful continuation does not verify the pages already shown.
      if (mode !== 'more') setFreshnessError('');
    } catch (failure) {
      if (signal.aborted) return;
      if (failure instanceof ApiError && ([401,403,404].includes(failure.status))) {
        latest.current=[];setPages([]);setReceivedAt(undefined);onSessionLost();
        return;
      }
      // Stale dashboard rows are allowed after a transient failure only if
      // the same owner and tenant can still be independently verified.
      if (verifyScope) {
        beforeUpdate();
        setPages([]);setReceivedAt(undefined);
        setFreshnessError('בודקים הרשאה לפני הצגת מידע קודם.');
        if (!await verifyScope(signal)) {
          if(!signal.aborted){latest.current=[];setPages([]);setReceivedAt(undefined);onSessionLost();}
          return;
        }
      }
      if(signal.aborted)return;
      if (mode === 'more') setPaginationError(ownerError(failure, 'לא ניתן לטעון תורים נוספים.'));
      else if (completeDay && next.length) {
        beforeUpdate();
        latest.current = next;
        setPages(next);
        setReceivedAt(performance.now());
        setFreshnessError('טעינת היום לא הושלמה. מוצגים רק התורים שהתקבלו, ללא סיכום מלא.');
      } else {
        if (verifyScope && previous.length) {
          beforeUpdate();latest.current=previous;setPages(previous);
        }
        setFreshnessError(ownerError(failure, previous.length
          ? 'לא ניתן לעדכן את היומן כרגע. מוצגים התורים מהטעינה האחרונה.'
          : 'לא ניתן לטעון את היומן.'));
      }
    } finally {
      if (active.current?.controller === controller) {
        active.current = null;
        if (!signal.aborted && mode !== 'auto') setBusy(false);
      }
    }
  }, [slug, path, beforeUpdate, onSessionLost, completeDay,verifyScope]);

  useEffect(() => {
    void read('initial');
    const visible = () => { if (document.visibilityState !== 'hidden') void read('auto'); };
    const visibility = () => {
      if (document.visibilityState === 'hidden' && active.current?.mode === 'auto') {
        active.current.controller.abort();
        active.current = null;
      } else visible();
    };
    const timer = window.setInterval(visible, refreshInterval);
    document.addEventListener('visibilitychange', visibility);
    window.addEventListener('online', visible);
    return () => {
      active.current?.controller.abort();
      active.current = null;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', visibility);
      window.removeEventListener('online', visible);
    };
  }, [read]);

  return {pages, freshnessError, paginationError, busy, receivedAt, more: () => void read('more'), refresh: () => void read('manual')};
}
