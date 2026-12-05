// Helpers for CBR exchange rates (RUB for `nominal` units of a foreign currency).
import { plural } from './format';

/** The codes the app shows. The header shows only USD and EUR. */
export const RATE_CODES = ['USD', 'EUR', 'AMD'] as const;
export const HEADER_CODES = ['USD', 'EUR'];

const SYMBOL: Record<string, string> = { USD: '$', EUR: '€', AMD: '֏' };
const UNITS: Record<string, [string, string, string]> = {
  USD: ['доллар', 'доллара', 'долларов'],
  EUR: ['евро', 'евро', 'евро'],
  AMD: ['драм', 'драма', 'драм'],
};

export function rateSymbol(code: string): string {
  return SYMBOL[code] ?? code;
}

/** "за 1 доллар", "за 100 драм". The nominal always comes from the API. */
export function perNominal(code: string, nominal: number): string {
  const u = UNITS[code];
  return u ? `за ${nominal} ${plural(nominal, u[0], u[1], u[2])}` : `за ${nominal} ${code}`;
}

const fmt = new Map<string, Intl.NumberFormat>();
/** Rate with a fixed number of fraction digits, e.g. "82,2700". */
export function rateNum(v: string | number, digits = 4, signed = false): string {
  const key = `${digits}-${signed}`;
  let f = fmt.get(key);
  if (!f) {
    f = new Intl.NumberFormat('ru-RU', {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
      signDisplay: signed ? 'exceptZero' : 'auto',
    });
    fmt.set(key, f);
  }
  return (f.format as unknown as (x: string | number) => string)(v);
}
