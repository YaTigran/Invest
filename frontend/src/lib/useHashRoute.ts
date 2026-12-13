import { useEffect, useState } from 'react';

export type Route = 'dashboard' | 'profit' | 'accounts' | 'operations' | 'rates';
const ROUTES: Route[] = ['dashboard', 'profit', 'accounts', 'operations', 'rates'];

function read(): Route {
  const h = window.location.hash.replace(/^#\/?/, '');
  return (ROUTES as string[]).includes(h) ? (h as Route) : 'dashboard';
}

/** Hash routing: works when FastAPI serves only index.html at "/". */
export function useHashRoute(): [Route, (r: Route) => void] {
  const [route, setRoute] = useState<Route>(read);
  useEffect(() => {
    const on = () => setRoute(read());
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  const go = (r: Route) => {
    window.location.hash = `/${r}`;
  };
  return [route, go];
}
