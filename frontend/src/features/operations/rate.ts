import { isFiat, isSecurity, type Asset } from '../../api/types';
import { amount, assetSymbol, price } from '../../lib/format';

const STABLE = ['USDT', 'USDC', 'FDUSD', 'DAI', 'TUSD', 'USDE'];

/**
 * How "quote-like" an asset is: lower = more often used as the quote.
 * RUB < USD < EUR < stablecoins < other crypto.
 */
export function quoteRank(a: Asset): number {
  if (a === 'RUB') return 0;
  if (a === 'USD') return 1;
  if (a === 'EUR') return 2;
  const i = STABLE.indexOf(a);
  if (i !== -1) return 3 + i;
  return 100;
}

/** Exchange in a crypto context reads as a buy or a sell. */
export function exchangeKind(sold: Asset, bought: Asset): 'exchange' | 'buy' | 'sell' {
  if (isFiat(sold) && isFiat(bought)) return 'exchange';
  const rs = quoteRank(sold);
  const rb = quoteRank(bought);
  if (rb > rs) return 'buy';
  if (rs > rb) return 'sell';
  return 'exchange';
}

function fmt(value: number): string {
  if (value >= 100) return amount(value.toFixed(2), 2);
  if (value >= 1) return amount(value.toFixed(4), 4);
  // Small values: keep 4 significant digits, at most 8 fraction digits.
  const digits = Math.min(8, Math.max(4, 3 - Math.floor(Math.log10(value))));
  return amount(value.toFixed(digits), digits);
}

/**
 * Implied rate / price for display, e.g. "1 $ = 92,50 ₽" or "1 BTC = 97 120,5 USDT".
 * The base is the less quote-like asset; on a tie it is the sold asset.
 * Floats are used only for display.
 */
export function impliedRate(soldAmount: string, sold: Asset, boughtAmount: string, bought: Asset): string | null {
  const s = parseFloat(soldAmount);
  const b = parseFloat(boughtAmount);
  if (!(s > 0) || !(b > 0) || sold === bought) return null;
  const soldIsBase = quoteRank(sold) >= quoteRank(bought);
  const [base, quote, value] = soldIsBase ? [sold, bought, b / s] : [bought, sold, s / b];
  // Price of 1 security piece in money: always 2 fraction digits ("1 шт. = 1 006,00 ₽").
  if (isSecurity(base) && isFiat(quote)) return `1 ${assetSymbol(base)} = ${price(value, quote)}`;
  return `1 ${assetSymbol(base)} = ${fmt(value)} ${assetSymbol(quote)}`;
}
