import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Security } from '../api/types';
import { useApp } from './app';

// Names of securities known from imports. One request per data version
// (`version` grows after every change, for example an import), shared by all users of the hook.
let cached: { version: number; promise: Promise<Security[]> } | null = null;

function load(version: number): Promise<Security[]> {
  if (!cached || cached.version !== version) {
    const promise = api.securities().catch((e: Error) => {
      if (cached?.promise === promise) cached = null; // try again next time
      throw e;
    });
    cached = { version, promise };
  }
  return cached.promise;
}

/** Securities by ISIN. Empty until loaded; errors are ignored (names are decoration). */
export function useSecurities(): Map<string, Security> {
  const { version } = useApp();
  const [map, setMap] = useState<Map<string, Security>>(() => new Map());
  useEffect(() => {
    let alive = true;
    load(version)
      .then((list) => {
        if (alive) setMap(new Map(list.map((s) => [s.isin, s])));
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [version]);
  return map;
}
