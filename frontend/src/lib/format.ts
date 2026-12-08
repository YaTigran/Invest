import { isFiat, isSecurity, type Asset, type Currency, type Kind, type OperationType } from '../api/types';

// Intl.NumberFormat.format accepts decimal strings in modern browsers
// (Intl.NumberFormat v3) and keeps full precision. Older engines convert
// the string to a number, which is fine for display.
type Fmt = (v: string | number) => string;
const cache = new Map<string, Intl.NumberFormat>();
function nf(key: string, opts: Intl.NumberFormatOptions): Fmt {
  let f = cache.get(key);
  if (!f) {
    f = new Intl.NumberFormat('ru-RU', opts);
    cache.set(key, f);
  }
  return f.format as unknown as Fmt;
}

export const CURRENCY_SYMBOL: Record<Currency, string> = { RUB: '₽', USD: '$', EUR: '€' };
export const CURRENCY_NAME: Record<Currency, string> = { RUB: 'Рубль', USD: 'Доллар', EUR: 'Евро' };

/** "1 234,50 ₽". */
export function money(amount: string | number, currency: Currency, opts?: { signed?: boolean }): string {
  const signed = opts?.signed ?? false;
  return nf(`m-${currency}-${signed}`, {
    style: 'currency',
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
    signDisplay: signed ? 'exceptZero' : 'auto',
  })(amount);
}

/** Money without fraction digits for large headline numbers is not used:
 *  the user wants exact numbers, so we always show kopecks. */
export function moneyParts(amount: string, currency: Currency): { main: string; frac: string; symbol: string } {
  const parts = new Intl.NumberFormat('ru-RU', {
    style: 'currency',
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).formatToParts(amount as unknown as number);
  let main = '';
  let frac = '';
  let symbol = '';
  let afterDecimal = false;
  for (const p of parts) {
    if (p.type === 'currency') symbol = p.value;
    else if (p.type === 'decimal') {
      afterDecimal = true;
      frac += p.value;
    } else if (p.type === 'fraction') frac += p.value;
    else if (p.type === 'literal') continue;
    else if (!afterDecimal) main += p.value;
  }
  return { main, frac, symbol };
}

/**
 * Quantity of any asset. Fiat: money format ("1 234,50 ₽").
 * Crypto: up to 8 fraction digits, no trailing zeros, symbol after ("0,0153 BTC").
 * Security: pieces ("12 шт."); quantities are integers, so no fraction digits show.
 * The caller shows the security name (see `assetName`).
 */
export function assetAmount(v: string | number, asset: Asset, opts?: { signed?: boolean }): string {
  if (isFiat(asset)) return money(v, asset, opts);
  const signed = opts?.signed ?? false;
  const n = nf(`q-${signed}`, {
    minimumFractionDigits: 0,
    maximumFractionDigits: 8,
    signDisplay: signed ? 'exceptZero' : 'auto',
  })(v);
  return `${n}\u00a0${assetSymbol(asset)}`;
}

/** Symbol for fiat (₽ $ €), "шт." for a security, the ticker for crypto. */
export function assetSymbol(asset: Asset): string {
  if (isFiat(asset)) return CURRENCY_SYMBOL[asset];
  return isSecurity(asset) ? 'шт.' : asset;
}

/** Display name of an asset: the security name if known, else the code (ISIN, ticker). */
export function assetName(asset: Asset, name?: string | null): string {
  return name || asset;
}

/** Price with adaptive precision: "97 120,55 $", "0,1234 $", "0,00001234 $". */
export function price(v: string | number, currency: Currency): string {
  const n = typeof v === 'number' ? v : parseFloat(v);
  const abs = Math.abs(n);
  let digits = 2;
  if (abs > 0 && abs < 1) digits = Math.min(8, Math.max(4, 2 - Math.floor(Math.log10(abs)) + 2));
  return nf(`pr-${currency}-${digits}`, {
    style: 'currency',
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: digits,
  })(v);
}

/** "12 сек назад", "3 мин назад". */
export function timeAgo(seconds: number): string {
  if (seconds < 5) return 'только что';
  if (seconds < 60) return `${Math.floor(seconds)} сек назад`;
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m} мин назад`;
  const h = Math.floor(m / 60);
  return `${h} ч назад`;
}

/** Plain number with up to 8 fraction digits: "1 000,5". */
export function amount(v: string | number, maxFrac = 8): string {
  return nf(`a-${maxFrac}`, { minimumFractionDigits: 0, maximumFractionDigits: maxFrac })(v);
}

/** Compact number for chart axes: "1,2 млн". */
export function compact(v: number): string {
  return nf('c', { notation: 'compact', maximumFractionDigits: 1 })(v);
}

/** rate "0.0512" -> "+5,12 %". */
export function percent(rate: string | null | undefined, opts?: { signed?: boolean }): string {
  if (rate === null || rate === undefined) return '—';
  const signed = opts?.signed ?? true;
  return nf(`p-${signed}`, {
    style: 'percent',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
    signDisplay: signed ? 'exceptZero' : 'auto',
  })(rate);
}

/** Sign of a decimal string without converting to float. */
export function sign(v: string | null | undefined): -1 | 0 | 1 {
  if (v === null || v === undefined) return 0;
  const s = v.trim();
  if (s.startsWith('-')) return /[1-9]/.test(s) ? -1 : 0;
  return /[1-9]/.test(s) ? 1 : 0;
}

export function toNumber(v: string | null | undefined): number {
  if (v === null || v === undefined) return 0;
  const n = parseFloat(v);
  return Number.isFinite(n) ? n : 0;
}

export const KIND_LABEL: Record<Kind, string> = {
  cash: 'Наличные',
  crypto: 'Криптовалюта',
  deposit: 'Вклад',
  brokerage: 'Брокерский счёт',
};

export const KIND_HINT: Record<Kind, string> = {
  cash: 'Рубли, доллары и евро на руках или на карте',
  crypto: 'Биржи и кошельки: BTC, ETH, USDT и другие',
  deposit: 'Банковские вклады с процентами',
  brokerage: 'Облигации, акции, фонды по ISIN; отчёт брокера',
};

export const OP_LABEL: Record<OperationType | 'transfer' | 'buy' | 'sell', string> = {
  deposit: 'Пополнение',
  withdrawal: 'Вывод',
  exchange: 'Обмен',
  income: 'Доход',
  tax_refund: 'Возврат налога',
  expense: 'Расход',
  transfer: 'Перевод',
  buy: 'Покупка',
  sell: 'Продажа',
};

export function plural(n: number, one: string, few: string, many: string): string {
  const m10 = n % 10;
  const m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
}
