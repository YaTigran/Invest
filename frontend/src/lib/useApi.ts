import { useCallback, useEffect, useRef, useState } from 'react';

export interface ApiState<T> {
  data: T | undefined;
  error: Error | undefined;
  /** True while a foreground request is in flight (not for silent polls). */
  loading: boolean;
  /** True after a foreground request has been in flight for a while. */
  slow: boolean;
  /** Time (ms) of the last successful response. */
  fetchedAt: number | undefined;
  reload: () => void;
}

interface Options {
  onError?: (e: Error) => void;
  /**
   * Poll interval in ms. Polls run only while the page is visible; when the
   * page becomes visible again, data is refetched at once. Polls are silent:
   * `loading` stays false and the previous data stays on screen.
   */
  pollMs?: number;
}

/**
 * Fetch data and keep the previous result while a new request runs
 * ("refetch keeps the frame"). Aborts stale requests.
 */
export function useApi<T>(fn: ((signal: AbortSignal) => Promise<T>) | null, deps: unknown[], opts?: Options): ApiState<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<Error>();
  const [loading, setLoading] = useState<boolean>(fn !== null);
  const [slow, setSlow] = useState(false);
  const [fetchedAt, setFetchedAt] = useState<number>();
  const [tick, setTick] = useState(0);
  const silent = useRef(false);
  const lastFetch = useRef(0);
  const onError = useRef(opts?.onError);
  onError.current = opts?.onError;
  const pollMs = opts?.pollMs;

  useEffect(() => {
    if (!fn) {
      setLoading(false);
      return;
    }
    const isSilent = silent.current;
    silent.current = false;
    const ctrl = new AbortController();
    let slowTimer: number | undefined;
    if (!isSilent) {
      setLoading(true);
      setSlow(false);
      slowTimer = window.setTimeout(() => setSlow(true), 1500);
    }
    lastFetch.current = Date.now();
    fn(ctrl.signal)
      .then((d) => {
        if (ctrl.signal.aborted) return;
        setData(d);
        setError(undefined);
        setFetchedAt(Date.now());
      })
      .catch((e: Error) => {
        if (ctrl.signal.aborted || e.name === 'AbortError') return;
        setError(e);
        onError.current?.(e);
      })
      .finally(() => {
        window.clearTimeout(slowTimer);
        if (!ctrl.signal.aborted && !isSilent) {
          setLoading(false);
          setSlow(false);
        }
      });
    return () => {
      window.clearTimeout(slowTimer);
      ctrl.abort();
      if (!isSilent) setLoading(false);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick, fn === null]);

  // Polling while the page is visible.
  const enabled = fn !== null;
  useEffect(() => {
    if (!pollMs || !enabled) return;
    let timer: number | undefined;
    const poll = () => {
      silent.current = true;
      setTick((t) => t + 1);
    };
    const schedule = () => {
      window.clearInterval(timer);
      timer = window.setInterval(() => {
        if (document.visibilityState === 'visible') poll();
      }, pollMs);
    };
    const onVisibility = () => {
      if (document.visibilityState !== 'visible') {
        window.clearInterval(timer);
        return;
      }
      // Back on the page: refresh now if the data is older than a few seconds.
      if (Date.now() - lastFetch.current > 5000) poll();
      schedule();
    };
    if (document.visibilityState === 'visible') schedule();
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [pollMs, enabled]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, slow, fetchedAt, reload };
}

/** Re-render every `ms` milliseconds (for "N seconds ago" labels). */
export function useNow(ms: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(t);
  }, [ms]);
  return now;
}
