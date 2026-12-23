import type {
  Account,
  CbrHistory,
  CbrLatest,
  Currency,
  HistoryPoint,
  ImportResult,
  Kind,
  MarketDataRefresh,
  Meta,
  NewOperation,
  Operation,
  PriceCheck,
  Prices,
  Profit,
  Returns,
  Security,
  SecurityDetails,
  SecurityCheck,
  Summary,
} from './types';

/** Error from the API. `message` is text for the user (from `detail`). */
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

export type Transport = (
  method: Method,
  path: string,
  body: unknown,
  signal?: AbortSignal,
) => Promise<unknown>;

// FastAPI returns `detail` as a string for business errors and as a list
// of `{loc, msg}` objects for request validation errors. Support both.
function detailToText(detail: unknown, status: number): string {
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((d) => (d && typeof d === 'object' && 'msg' in d ? String((d as { msg: unknown }).msg) : ''))
      .filter(Boolean);
    if (msgs.length) return msgs.join('; ');
  }
  if (status >= 500) return 'Сервер не отвечает или вернул ошибку. Проверьте, что бэкенд запущен.';
  return `Запрос не выполнен (код ${status})`;
}

const httpTransport: Transport = async (method, path, body, signal) => {
  // A file (Blob) goes as is (XML broker report); other bodies go as JSON.
  const file = body instanceof Blob;
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      signal,
      headers: file ? { 'Content-Type': 'application/xml' } : body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: file ? body : body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
    throw new ApiError(0, 'Нет связи с сервером. Проверьте, что бэкенд запущен.');
  }
  if (res.status === 204) return null;
  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!res.ok) {
    const detail = data && typeof data === 'object' ? (data as { detail?: unknown }).detail : undefined;
    throw new ApiError(res.status, detailToText(detail, res.status));
  }
  return data;
};

let transport: Transport = httpTransport;

/** Dev-only: replace the HTTP transport (used by the mock). */
export function setTransport(t: Transport) {
  transport = t;
}

function call<T>(method: Method, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  return transport(method, path, body, signal) as Promise<T>;
}

function qs(params: Record<string, string | number | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : '';
}

export const api = {
  meta: (signal?: AbortSignal) => call<Meta>('GET', '/meta', undefined, signal),

  accounts: (signal?: AbortSignal) => call<Account[]>('GET', '/accounts', undefined, signal),
  createAccount: (name: string, kind: Kind) => call<Account>('POST', '/accounts', { name, kind }),
  renameAccount: (id: string, name: string) =>
    call<Account>('PATCH', `/accounts/${encodeURIComponent(id)}`, { name }),
  deleteAccount: (id: string) => call<null>('DELETE', `/accounts/${encodeURIComponent(id)}`),

  operations: (accountId?: string, signal?: AbortSignal) =>
    call<Operation[]>('GET', `/operations${qs({ account_id: accountId })}`, undefined, signal),
  createOperation: (op: NewOperation) => call<Operation[]>('POST', '/operations', op),
  updateOperation: (id: number, op: NewOperation) => call<Operation[]>('PUT', `/operations/${id}`, op),
  deleteOperation: (id: number) => call<null>('DELETE', `/operations/${id}`),

  summary: (currency: Currency, on?: string, signal?: AbortSignal) =>
    call<Summary>('GET', `/summary${qs({ currency, on })}`, undefined, signal),
  returns: (currency: Currency, start: string, end: string, signal?: AbortSignal) =>
    call<Returns>('GET', `/returns${qs({ currency, start, end })}`, undefined, signal),
  history: (currency: Currency, start: string, end: string, points: number, signal?: AbortSignal) =>
    call<HistoryPoint[]>('GET', `/history${qs({ currency, start, end, points })}`, undefined, signal),

  profit: (currency: Currency, on?: string, signal?: AbortSignal) =>
    call<Profit>('GET', `/profit${qs({ currency, on })}`, undefined, signal),

  prices: (currency: Currency, signal?: AbortSignal) => call<Prices>('GET', `/prices${qs({ currency })}`, undefined, signal),
  refreshMarketData: (start: string, end: string, signal?: AbortSignal) =>
    call<MarketDataRefresh>('POST', `/marketdata/refresh${qs({ start, end })}`, undefined, signal),
  checkAsset: (asset: string, signal?: AbortSignal) =>
    call<PriceCheck>('GET', `/prices/check${qs({ asset })}`, undefined, signal),

  securities: (signal?: AbortSignal) => call<Security[]>('GET', '/securities', undefined, signal),
  securityDetails: (isin: string, signal?: AbortSignal) =>
    call<SecurityDetails>('GET', `/securities/${encodeURIComponent(isin)}/details`, undefined, signal),
  setSecurityFormula: (isin: string, formula: string | null) =>
    call<{ isin: string; formula: string | null; manual: boolean }>('PATCH', `/securities/${encodeURIComponent(isin)}/formula`, { formula }),
  checkSecurity: (isin: string, signal?: AbortSignal) =>
    call<SecurityCheck>('GET', `/securities/check${qs({ isin })}`, undefined, signal),
  /** Upload an Alfa-Investments broker report (XML file) into a brokerage account. */
  importAlfa: (accountId: string, file: Blob) => call<ImportResult>('POST', `/import/alfa${qs({ account_id: accountId })}`, file),

  cbrLatest: (signal?: AbortSignal) => call<CbrLatest>('GET', '/rates/cbr/latest', undefined, signal),
  cbrHistory: (codes: string[], start: string, end: string, signal?: AbortSignal) =>
    call<CbrHistory>('GET', `/rates/cbr/history${qs({ codes: codes.join(','), start, end })}`, undefined, signal),
};
