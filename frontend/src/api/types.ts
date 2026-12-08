// Types follow docs/api.md exactly. Money amounts are decimal strings.

export type Currency = 'RUB' | 'USD' | 'EUR';
/** Fiat currency or crypto symbol in upper case: "RUB", "BTC", "USDT", ... */
export type Asset = string;
export type Kind = 'cash' | 'crypto' | 'deposit' | 'brokerage';
export type OperationType = 'deposit' | 'withdrawal' | 'exchange' | 'income' | 'tax_refund';

export const CURRENCIES: Currency[] = ['RUB', 'USD', 'EUR'];

export function isFiat(a: Asset): a is Currency {
  return a === 'RUB' || a === 'USD' || a === 'EUR';
}

export interface Account {
  id: string;
  name: string;
  kind: Kind;
}

export interface Operation {
  id: number;
  account_id: string;
  type: OperationType;
  date: string;
  amount: string;
  currency: Asset;
  bought_amount: string | null;
  bought_currency: Asset | null;
  fee_amount: string | null;
  fee_currency: Asset | null;
  counterparty: string | null;
  transfer_id: number | null;
  note: string;
}

export interface Money {
  amount: string;
  currency: Asset;
}

/**
 * Position: quantity of an asset, its value and purchase cost in the report
 * currency. avg_price is null when the asset is the report currency.
 */
export interface Position extends Money {
  value: string;
  avg_price: string | null;
  cost: string;
  pnl: string;
  pnl_rate: string | null;
}
/** Old name, kept for readability in components. */
export type Holding = Position;

export interface ReturnData {
  start_value: string;
  end_value: string;
  net_flows: string;
  profit: string;
  rate: string | null;
}

export interface SummaryAccount {
  id: string;
  name: string;
  kind: Kind;
  value: string;
  holdings: Position[];
}

export interface Summary {
  currency: Currency;
  on: string;
  total: string;
  accounts: SummaryAccount[];
  /** Whole portfolio, grouped by asset. */
  positions: Position[];
}

export type ByCurrency = Record<Currency, ReturnData>;

export interface Returns {
  currency: Currency;
  start: string;
  end: string;
  portfolio: ReturnData & { by_currency: ByCurrency };
  accounts: ({ id: string; name: string; kind: Kind; by_currency: ByCurrency } & ReturnData)[];
}

export interface HistoryPoint {
  date: string;
  total: string;
  accounts: Record<string, string>;
}

export interface PriceRow {
  asset: Asset;
  price: string;
  price_usd: string;
  change_24h: string | null;
  quantity: string;
  value: string;
  avg_price: string | null;
  pnl: string;
  pnl_rate: string | null;
}

export interface Prices {
  currency: Currency;
  updated_at: string;
  assets: PriceRow[];
}

export interface PriceCheck {
  asset: Asset;
  ok: boolean;
  price_usd: string | null;
}

/** CBR rate of one foreign currency: RUB for `nominal` units (4 digits after the point). */
export interface CbrRate {
  code: string;
  name: string;
  nominal: number;
  rate: string;
  date: string;
  prev_rate: string | null;
  change: string | null;
  change_rate: string | null;
}

export interface CbrLatest {
  today: string;
  rates: CbrRate[];
}

export interface CbrHistory {
  start: string;
  end: string;
  currencies: { code: string; name: string; nominal: number }[];
  points: { date: string; rates: Record<string, string> }[];
}

export interface Meta {
  first_operation_date: string | null;
  today: string;
}

interface OpBase {
  date: string;
  amount: string;
  currency: Asset;
  note?: string;
}

interface Fee {
  fee_amount?: string;
  fee_currency?: Asset;
}

export type NewOperation =
  | ({ type: 'deposit'; account_id: string } & OpBase)
  | ({ type: 'withdrawal'; account_id: string } & OpBase & Fee)
  | ({ type: 'exchange'; account_id: string; bought_amount: string; bought_currency: Asset } & OpBase & Fee)
  | ({ type: 'income'; account_id: string } & OpBase)
  | ({ type: 'tax_refund'; account_id: string } & OpBase)
  | ({ type: 'transfer'; from_account: string; to_account: string } & OpBase);
