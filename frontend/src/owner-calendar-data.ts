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
export function useOwnerCalendarData(slug: string, path: string, onSessionLost: () => void, beforeUpdate: () => void) {
  const [pages, setPages] = useState<CalendarPage[]>([]);
  const [freshnessError, setFreshnessError] = useState('');
  const [paginationError, setPaginationError] = useState('');
  const [busy, setBusy] = useState(false);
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
    try {
      const depth = mode === 'auto' ? Math.max(1, previous.length) : 1;
      const next: CalendarPage[] = mode === 'more' ? [...previous] : [];
      for (let i = 0; i < depth; i++) {
        const {value} = await ownerRequest<CalendarPage>(
          slug, path + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''), signal);
        if (signal.aborted) return;
        next.push(value);
        cursor = value.next_cursor;
        if (!cursor) break;
      }
      beforeUpdate();
      latest.current = next;
      setPages(next);
      setPaginationError('');
      // A successful continuation does not verify the pages already shown.
      if (mode !== 'more') setFreshnessError('');
    } catch (failure) {
      if (signal.aborted) return;
      if (failure instanceof ApiError && failure.status === 401) onSessionLost();
      else if (mode === 'more') setPaginationError(ownerError(failure, 'לא ניתן לטעון תורים נוספים.'));
      else setFreshnessError(ownerError(failure, previous.length
        ? 'לא ניתן לעדכן את היומן כרגע. מוצגים התורים מהטעינה האחרונה.'
        : 'לא ניתן לטעון את היומן.'));
    } finally {
      if (active.current?.controller === controller) {
        active.current = null;
        if (!signal.aborted && mode !== 'auto') setBusy(false);
      }
    }
  }, [slug, path, beforeUpdate, onSessionLost]);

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

  return {pages, freshnessError, paginationError, busy, more: () => void read('more'), refresh: () => void read('manual')};
}
