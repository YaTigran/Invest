// DEV-ONLY in-memory mock of the backend, for UI work without the Python
// server. Enabled only by `npm run dev:mock` (VITE_MOCK=1 in dev mode).
// Add `?empty` to the URL to start with no data. Numbers are fake.
import { ApiError, setTransport, type Transport } from './client';
import { isFiat, isSecurity, type Account, type Asset, type Currency, type HistoryPoint, type ImportResult, type Kind, type NewOperation, type AssetProfit, type Operation, type Profit, type ReturnData, type Security } from './types';
import { addMonths, daysBetween, parseISO, toISO, todayISO } from '../lib/dates';

let accounts: Account[] = [];
let ops: Operation[] = [];
let nextOp = 1;
let nextTransfer = 1;
let nextAcc = 1;

// Fake CBR rates: RUB per unit, with slow drift by date.
function rubPer(c: Currency, date: string): number {
  if (c === 'RUB') return 1;
  const t = daysBetween('2024-01-01', date);
  const base = c === 'USD' ? 88 : 96;
  return base + 6 * Math.sin(t / 60) + t * 0.01;
}

// Fake Binance prices in USD.
const BASE_USD: Record<string, number> = {
  BTC: 95000, ETH: 3400, USDT: 1, USDC: 1, SOL: 180, TON: 5.5, BNB: 650, XRP: 2.2, DOGE: 0.32, TRX: 0.25, PEPE: 0.0000123,
};
const STABLE = new Set(['USDT', 'USDC']);
function priceUsd(asset: Asset, date: string): number | null {
  const base = BASE_USD[asset];
  if (base === undefined) return null;
  if (STABLE.has(asset)) return 1;
  const t = daysBetween('2024-01-01', date);
  const seed = asset.charCodeAt(0) + asset.length * 7;
  let p = base * (1 + 0.25 * Math.sin(t / 45 + seed) + 0.08 * Math.sin(t / 9 + seed * 2)) * (0.75 + t / 2400);
  if (date === todayISO()) {
    // Live price: changes every minute.
    const minute = Math.floor(Date.now() / 60000);
    p *= 1 + 0.004 * Math.sin(minute + seed);
  }
  return p;
}

// Fake securities (MOEX): price in RUB for 1 piece (bonds with accrued interest).
const SECURITIES: (Security & { base: number })[] = [
  { isin: 'RU000A1038V6', name: 'ОФЗ 26238', kind: 'bond', base: 620 },
  { isin: 'RU000A10D533', name: 'Облигация БО-01 (пример)', kind: 'bond', base: 1004 },
  { isin: 'RU000A1034U7', name: 'Фонд денежного рынка (пример)', kind: 'fund', base: 1.6 },
  { isin: 'RU000A105RV3', name: 'Облигация 001P-02 (погашена, пример)', kind: 'bond', base: 1000 },
];
/** Names are "known from imports": the mock imports RU000A1034U7 only by POST /import/alfa. */
const knownSecurities = new Set(['RU000A1038V6', 'RU000A10D533', 'RU000A105RV3']);
function securityRub(isin: Asset, date: string): number | null {
  const s = SECURITIES.find((x) => x.isin === isin);
  if (!s) return null;
  const t = daysBetween('2024-01-01', date);
  return s.base * (1 + 0.03 * Math.sin(t / 50 + s.base) + t * 0.00005);
}

function toCur(amount: number, asset: Asset, cur: Currency, date: string): number {
  if (isFiat(asset)) return (amount * rubPer(asset, date)) / rubPer(cur, date);
  if (isSecurity(asset)) return (amount * (securityRub(asset, date) ?? 0)) / rubPer(cur, date);
  const p = priceUsd(asset, date) ?? 0;
  return (amount * p * rubPer('USD', date)) / rubPer(cur, date);
}

function balances(accountId: string, on: string): Record<Asset, number> {
  const b: Record<Asset, number> = {};
  const add = (a: Asset, v: number) => (b[a] = (b[a] ?? 0) + v);
  for (const o of ops) {
    if (o.account_id !== accountId || o.date > on) continue;
    const a = parseFloat(o.amount);
    if (o.type === 'deposit' || o.type === 'income' || o.type === 'tax_refund') add(o.currency, a);
    else if (o.type === 'withdrawal' || o.type === 'expense') add(o.currency, -a);
    else {
      add(o.currency, -a);
      add(o.bought_currency!, parseFloat(o.bought_amount!));
    }
    if (o.fee_amount && o.fee_currency) add(o.fee_currency, -parseFloat(o.fee_amount));
  }
  for (const k of Object.keys(b)) if (Math.abs(b[k]) < 1e-12) delete b[k];
  return b;
}
function value(accountId: string, on: string, cur: Currency): number {
  const b = balances(accountId, on);
  return Object.keys(b).reduce((s, a) => s + toCur(b[a], a, cur, on), 0);
}
function anyNegative(): string | null {
  const dates = [...new Set(ops.map((o) => o.date))].sort();
  for (const a of accounts)
    for (const d of dates) {
      const b = balances(a.id, d);
      // Brokerage: fiat can be negative (margin).
      for (const k of Object.keys(b)) if (b[k] < -1e-9 && !(a.kind === 'brokerage' && isFiat(k))) return `Недостаточно средств: баланс ${k} на счёте «${a.name}» станет отрицательным на ${d}`;
    }
  return null;
}

const s2 = (n: number) => n.toFixed(2);
const q8 = (n: number) => String(Number(n.toFixed(8)));

interface Lot { qty: number; cost: number }

/** Average-cost positions per account, in the report currency (see docs/api.md). */
function lots(on: string, cur: Currency): Map<string, Map<Asset, Lot>> {
  const out = new Map<string, Map<Asset, Lot>>();
  const get = (acc: string, a: Asset) => {
    let m = out.get(acc);
    if (!m) out.set(acc, (m = new Map()));
    let l = m.get(a);
    if (!l) m.set(a, (l = { qty: 0, cost: 0 }));
    return l;
  };
  const unit = (a: Asset, d: string) => toCur(1, a, cur, d);
  const take = (l: Lot, q: number) => {
    const avg = l.qty > 0 ? l.cost / l.qty : 0;
    l.qty -= q;
    l.cost -= q * avg;
    return q * avg;
  };
  const moving = new Map<number, number>();
  const sorted = [...ops].filter((o) => o.date <= on).sort((x, y) => (x.date < y.date ? -1 : x.date > y.date ? 1 : x.id - y.id));
  for (const o of sorted) {
    const a = parseFloat(o.amount);
    const l = get(o.account_id, o.currency);
    if (o.type === 'deposit') {
      const moved = o.transfer_id !== null ? moving.get(o.transfer_id) : undefined;
      const given = o.cost_amount !== null && o.cost_currency ? parseFloat(o.cost_amount) * unit(o.cost_currency, o.date) : undefined;
      l.qty += a;
      l.cost += moved ?? given ?? a * unit(o.currency, o.date);
    } else if (o.type === 'income' || o.type === 'tax_refund') {
      l.qty += a;
      l.cost += a * unit(o.currency, o.date);
    } else if (o.type === 'expense') {
      take(l, a);
    } else if (o.type === 'withdrawal') {
      const c = take(l, a);
      if (o.transfer_id !== null) moving.set(o.transfer_id, c);
    } else {
      take(l, a);
      const b = get(o.account_id, o.bought_currency!);
      b.qty += parseFloat(o.bought_amount!);
      b.cost += a * unit(o.currency, o.date) + (o.fee_amount ? parseFloat(o.fee_amount) * unit(o.fee_currency!, o.date) : 0);
    }
    if (o.fee_amount && o.fee_currency) take(get(o.account_id, o.fee_currency), parseFloat(o.fee_amount));
  }
  return out;
}

function position(asset: Asset, l: Lot, on: string, cur: Currency) {
  const value = l.qty * toCur(1, asset, cur, on);
  const same = asset === cur;
  const cost = same ? value : l.cost;
  return {
    amount: isFiat(asset) ? s2(l.qty) : q8(l.qty),
    currency: asset,
    name: knownSecurities.has(asset) ? SECURITIES.find((x) => x.isin === asset)?.name ?? null : null,
    value: s2(value),
    avg_price: same || l.qty <= 0 ? null : (l.cost / l.qty).toFixed(l.cost / l.qty < 1 ? 8 : 2),
    cost: s2(cost),
    pnl: s2(value - cost),
    pnl_rate: same || Math.abs(cost) < 1e-9 ? null : ((value - cost) / cost).toFixed(6),
  };
}

function dietz(ids: string[], start: string, end: string, cur: Currency, external: boolean): ReturnData {
  const v0 = ids.reduce((s, id) => s + value(id, start, cur), 0);
  const v1 = ids.reduce((s, id) => s + value(id, end, cur), 0);
  const T = Math.max(1, daysBetween(start, end));
  let flows = 0;
  let weighted = 0;
  for (const o of ops) {
    // Exchange, income, tax refund and expense are not flows (they are profit or loss).
    if (!ids.includes(o.account_id) || o.date <= start || o.date > end || o.type === 'exchange' || o.type === 'income' || o.type === 'tax_refund' || o.type === 'expense') continue;
    if (external && o.counterparty && ids.includes(o.counterparty)) continue;
    const f = toCur(parseFloat(o.amount), o.currency, cur, o.date) * (o.type === 'deposit' ? 1 : -1);
    flows += f;
    weighted += f * ((T - daysBetween(start, o.date)) / T);
  }
  const profit = v1 - v0 - flows;
  const denom = v0 + weighted;
  return {
    start_value: s2(v0),
    end_value: s2(v1),
    net_flows: s2(flows),
    profit: s2(profit),
    rate: Math.abs(denom) < 1e-9 ? null : (profit / denom).toFixed(6),
  };
}

function byCur(ids: string[], start: string, end: string, external: boolean): Record<Currency, ReturnData> {
  return {
    RUB: dietz(ids, start, end, 'RUB', external),
    USD: dietz(ids, start, end, 'USD', external),
    EUR: dietz(ids, start, end, 'EUR', external),
  };
}


// ---- CBR rates (mock) ----
const CBR_META: Record<string, { name: string; nominal: number }> = {
  USD: { name: 'Доллар США', nominal: 1 },
  EUR: { name: 'Евро', nominal: 1 },
  AMD: { name: 'Армянских драмов', nominal: 100 },
};

/** CBR sets new rates on record dates Tue–Sat (business days). */
function isCbrDate(d: string): boolean {
  const wd = parseISO(d).getDay();
  return wd !== 0 && wd !== 1;
}

function lastCbrDate(on: string): string {
  const d = parseISO(on);
  while (!isCbrDate(toISO(d))) d.setDate(d.getDate() - 1);
  return toISO(d);
}

function cbrRateOn(code: string, recordDate: string): number {
  const t = daysBetween('2020-01-01', recordDate);
  const noise = Math.sin(t * 1.7) * 0.35 + Math.sin(t * 0.31) * 0.6;
  if (code === 'USD') return rubPer('USD', recordDate) + noise;
  if (code === 'EUR') return rubPer('EUR', recordDate) + noise * 1.1;
  // 100 AMD ~ USD / 3.9
  return (rubPer('USD', recordDate) + noise) / 3.9 + Math.sin(t * 0.9) * 0.05;
}

const r4 = (n: number) => n.toFixed(4);

function sortOps() {
  ops.sort((x, y) => (x.date < y.date ? 1 : x.date > y.date ? -1 : y.id - x.id));
}

type Draft = Partial<Operation> & Pick<Operation, 'account_id' | 'type' | 'date' | 'amount' | 'currency'>;
const blank = {
  bought_amount: null,
  bought_currency: null,
  fee_amount: null,
  fee_currency: null,
  counterparty: null,
  transfer_id: null,
  note: '',
  cost_amount: null,
  cost_currency: null,
  external_id: null,
  accrued_amount: null,
  accrued_currency: null,
  ref_asset: null,
};

function seed() {
  const today = todayISO();
  const mk = (name: string, kind: Kind) => {
    const a = { id: `acc${nextAcc++}`, name, kind };
    accounts.push(a);
    return a.id;
  };
  const cash = mk('Наличные', 'cash');
  const card = mk('Карта Т-Банк', 'cash');
  const safe = mk('Валютная заначка', 'cash');
  const bybit = mk('Bybit', 'crypto');
  const ledger = mk('Ledger', 'crypto');
  const broker = mk('Альфа-Инвестиции', 'brokerage');
  const add = (o: Draft) => ops.push({ id: nextOp++, ...blank, ...o });
  const transfer = (from: string, to: string, date: string, amount: string, currency: Asset) => {
    const t = nextTransfer++;
    add({ account_id: from, type: 'withdrawal', date, amount, currency, counterparty: to, transfer_id: t });
    add({ account_id: to, type: 'deposit', date, amount, currency, counterparty: from, transfer_id: t });
  };
  const d = (m: number, day = 5) => {
    const x = parseISO(addMonths(today, -m));
    x.setDate(Math.min(day, 28));
    const s = toISO(x);
    return s > today ? today : s;
  };
  add({ account_id: card, type: 'deposit', date: d(14), amount: '250000.00', currency: 'RUB', note: 'Стартовый остаток' });
  add({ account_id: cash, type: 'deposit', date: d(14, 10), amount: '40000.00', currency: 'RUB' });
  for (let m = 13; m >= 1; m--) add({ account_id: card, type: 'deposit', date: d(m), amount: '85000.00', currency: 'RUB', note: 'Зарплата' });
  add({ account_id: card, type: 'exchange', date: d(12, 15), amount: '180000.00', currency: 'RUB', bought_amount: '2000.00', bought_currency: 'USD', note: 'Покупка долларов' });
  transfer(card, safe, d(12, 16), '2000.00', 'USD');
  add({ account_id: card, type: 'exchange', date: d(7, 20), amount: '200000.00', currency: 'RUB', bought_amount: '2050.00', bought_currency: 'EUR' });
  transfer(card, safe, d(7, 21), '2050.00', 'EUR');
  add({ account_id: card, type: 'tax_refund', date: d(5, 15), amount: '52000.00', currency: 'RUB', note: 'Вычет за ИИС' });
  add({ account_id: card, type: 'withdrawal', date: d(4, 12), amount: '120000.00', currency: 'RUB', note: 'Отпуск' });
  add({ account_id: cash, type: 'withdrawal', date: d(2, 3), amount: '15000.00', currency: 'RUB' });
  // Crypto.
  add({ account_id: bybit, type: 'deposit', date: d(10, 8), amount: '3000', currency: 'USDT', note: 'P2P' });
  add({ account_id: bybit, type: 'exchange', date: d(10, 9), amount: '1500', currency: 'USDT', bought_amount: '0.0213', bought_currency: 'BTC', fee_amount: '0.0000213', fee_currency: 'BTC' });
  add({ account_id: bybit, type: 'exchange', date: d(9, 14), amount: '900', currency: 'USDT', bought_amount: '0.3', bought_currency: 'ETH', fee_amount: '0.9', fee_currency: 'USDT' });
  for (let m = 8; m >= 1; m--) add({ account_id: bybit, type: 'income', date: d(m, 1), amount: '0.00105', currency: 'ETH', note: 'Стейкинг ETH' });
  // Closed crypto position: SOL bought and sold.
  add({ account_id: bybit, type: 'exchange', date: d(9, 20), amount: '300', currency: 'USDT', bought_amount: '2', bought_currency: 'SOL' });
  add({ account_id: bybit, type: 'exchange', date: d(7, 2), amount: '2', currency: 'SOL', bought_amount: '380', bought_currency: 'USDT', fee_amount: '0.38', fee_currency: 'USDT' });
  add({ account_id: bybit, type: 'exchange', date: d(6, 18), amount: '400', currency: 'USDT', bought_amount: '62.5', bought_currency: 'TON' });
  transfer(bybit, ledger, d(5, 22), '0.012', 'BTC');
  add({ account_id: bybit, type: 'withdrawal', date: d(3, 7), amount: '100', currency: 'USDT', fee_amount: '1', fee_currency: 'USDT', note: 'Вывод на карту' });
  add({ account_id: ledger, type: 'income', date: d(1, 20), amount: '15', currency: 'TON', note: 'Airdrop' });
  // Brokerage: two bonds, a coupon, a fee and margin (negative RUB).
  const ext = (id: string) => `alfa:mock:${id}`;
  // Closed bond: bought with accrued interest (НКД), one coupon, redeemed.
  add({ account_id: broker, type: 'deposit', date: d(12, 2), amount: '30000.00', currency: 'RUB', external_id: ext('in0') });
  add({ account_id: broker, type: 'exchange', date: d(11, 3), amount: '20400.00', currency: 'RUB', bought_amount: '20', bought_currency: 'RU000A105RV3', fee_amount: '6.12', fee_currency: 'RUB', accrued_amount: '300.00', accrued_currency: 'RUB', external_id: ext('t0') });
  add({ account_id: broker, type: 'income', date: d(9, 20), amount: '650.00', currency: 'RUB', ref_asset: 'RU000A105RV3', note: 'Купон', external_id: ext('c0') });
  add({ account_id: broker, type: 'exchange', date: d(8, 20), amount: '20', currency: 'RU000A105RV3', bought_amount: '20000.00', bought_currency: 'RUB', note: 'Погашение', external_id: ext('r0') });
  add({ account_id: broker, type: 'deposit', date: d(6, 2), amount: '100000.00', currency: 'RUB', external_id: ext('in1') });
  add({ account_id: broker, type: 'exchange', date: d(6, 3), amount: '61800.00', currency: 'RUB', bought_amount: '100', bought_currency: 'RU000A1038V6', fee_amount: '18.54', fee_currency: 'RUB', accrued_amount: '1250.00', accrued_currency: 'RUB', external_id: ext('t1') });
  add({ account_id: broker, type: 'exchange', date: d(5, 10), amount: '50300.00', currency: 'RUB', bought_amount: '50', bought_currency: 'RU000A10D533', note: 'В долг (маржа)', external_id: ext('t2') });
  add({ account_id: broker, type: 'income', date: d(3, 15), amount: '3490.00', currency: 'RUB', ref_asset: 'RU000A1038V6', note: 'Купон ОФЗ 26238', external_id: ext('c1') });
  add({ account_id: broker, type: 'expense', date: d(2, 1), amount: '215.40', currency: 'RUB', note: 'Проценты по марже', external_id: ext('m1') });
  add({ account_id: broker, type: 'deposit', date: d(1, 12), amount: '10', currency: 'RU000A10D533', cost_amount: '9900.00', cost_currency: 'RUB', note: 'Перевод от другого брокера' });
  sortOps();
}

function checkRules(b: NewOperation) {
  const acc = (id: string) => {
    const a = accounts.find((x) => x.id === id);
    if (!a) throw new ApiError(422, 'Счёт не найден');
    return a;
  };
  const assets: Asset[] = [b.currency];
  if (b.type === 'exchange') assets.push(b.bought_currency);
  if ((b.type === 'withdrawal' || b.type === 'exchange') && b.fee_currency) assets.push(b.fee_currency);
  for (const a of assets) {
    if (isFiat(a)) continue;
    if (isSecurity(a) ? securityRub(a, todayISO()) === null : priceUsd(a, todayISO()) === null)
      throw new ApiError(422, isSecurity(a) ? `Нет цены для бумаги ${a}` : `Нет цены для монеты ${a}`);
  }
  if (b.type === 'deposit' && (b.cost_amount === undefined) !== (b.cost_currency === undefined))
    throw new ApiError(422, 'Укажите и сумму, и валюту цены покупки');
  if (b.type === 'transfer') {
    const from = acc(b.from_account);
    const to = acc(b.to_account);
    if ((from.kind === 'cash' || to.kind === 'cash') && !isFiat(b.currency))
      throw new ApiError(422, 'На счёт с наличными можно переводить только RUB, USD или EUR');
    if (!isFiat(b.currency) && from.kind !== to.kind) throw new ApiError(422, 'Этот актив нельзя перевести на счёт другого типа');
    return;
  }
  const a = acc(b.account_id);
  if (b.type === 'exchange' && b.accrued_amount !== undefined) {
    const fiat = isFiat(b.currency) ? b : isFiat(b.bought_currency) ? { amount: b.bought_amount } : null;
    const sec = isSecurity(b.currency) || isSecurity(b.bought_currency);
    if (!fiat || !sec) throw new ApiError(422, 'НКД указывается только в сделке с бумагой за валюту');
    if (!(parseFloat(b.accrued_amount) > 0 && parseFloat(b.accrued_amount) <= parseFloat(fiat.amount)))
      throw new ApiError(422, 'НКД должен быть частью суммы в валюте');
  }
  if (b.type === 'income' && b.ref_asset !== undefined && !isSecurity(b.ref_asset)) throw new ApiError(422, 'Источник дохода — ISIN бумаги');
  if (b.type === 'tax_refund' && !isFiat(b.currency)) throw new ApiError(422, 'Возврат налога можно записать только в RUB, USD или EUR');
  if (a.kind === 'brokerage' && assets.some((x) => !isFiat(x) && !isSecurity(x)))
    throw new ApiError(422, 'На брокерском счёте допустимы только RUB, USD, EUR и ценные бумаги (ISIN)');
  if (a.kind === 'crypto' && assets.some(isSecurity)) throw new ApiError(422, 'Ценные бумаги допустимы только на брокерском счёте');
  if (a.kind === 'cash') {
    if (b.type === 'income') throw new ApiError(422, 'Доход можно записать только на криптосчёт');
    if (assets.some((x) => !isFiat(x))) throw new ApiError(422, 'На счёте с наличными допустимы только RUB, USD и EUR');
    if ((b.type === 'withdrawal' || b.type === 'exchange') && b.fee_amount) throw new ApiError(422, 'Комиссия допустима только на криптосчёте');
  }
}

/** Operations for a request body. A transfer gets two ids (withdrawal, deposit) and a transfer id. */
function makeOps(b: NewOperation, id: number, id2: number, transferId: number | null): Operation[] {
  const base = { ...blank, date: b.date, amount: b.amount, currency: b.currency, note: b.note ?? '' };
  if (b.type === 'transfer') {
    return [
      { ...base, id, account_id: b.from_account, type: 'withdrawal', counterparty: b.to_account, transfer_id: transferId },
      { ...base, id: id2, account_id: b.to_account, type: 'deposit', counterparty: b.from_account, transfer_id: transferId },
    ];
  }
  if (b.type === 'exchange') {
    return [
      {
        ...base,
        id,
        account_id: b.account_id,
        type: 'exchange',
        bought_amount: b.bought_amount,
        bought_currency: b.bought_currency,
        fee_amount: b.fee_amount ?? null,
        fee_currency: b.fee_currency ?? null,
        accrued_amount: b.accrued_amount ?? null,
        accrued_currency: b.accrued_amount ? ((isFiat(b.currency) ? b.currency : b.bought_currency) as Currency) : null,
      },
    ];
  }
  if (b.type === 'income') return [{ ...base, id, account_id: b.account_id, type: 'income', ref_asset: b.ref_asset ?? null }];
  if (b.type === 'withdrawal')
    return [{ ...base, id, account_id: b.account_id, type: 'withdrawal', fee_amount: b.fee_amount ?? null, fee_currency: b.fee_currency ?? null }];
  if (b.type === 'deposit')
    return [{ ...base, id, account_id: b.account_id, type: 'deposit', cost_amount: b.cost_amount ?? null, cost_currency: b.cost_currency ?? null }];
  return [{ ...base, id, account_id: b.account_id, type: b.type }];
}

/** Profit by non-fiat asset over the whole time (rough copy of the backend rules, see docs/api.md). */
function profit(cur: Currency, on: string): Profit {
  interface Acc {
    invested: number; proceeds: number; payments: number; accrued_paid: number; accrued_received: number; fees: number;
    first: string | null; last: string | null; accounts: Set<string>;
  }
  const m = new Map<Asset, Acc>();
  const get = (a: Asset, o: Operation) => {
    let x = m.get(a);
    if (!x) {
      x = { invested: 0, proceeds: 0, payments: 0, accrued_paid: 0, accrued_received: 0, fees: 0, first: null, last: null, accounts: new Set() };
      m.set(a, x);
    }
    x.last = o.date;
    x.accounts.add(o.account_id);
    return x;
  };
  const sorted = [...ops].filter((o) => o.date <= on).sort((x, y) => (x.date < y.date ? -1 : x.date > y.date ? 1 : x.id - y.id));
  for (const o of sorted) {
    const conv = (amt: string, asset: Asset) => toCur(parseFloat(amt), asset, cur, o.date);
    const fee = o.fee_amount && o.fee_currency ? conv(o.fee_amount, o.fee_currency) : 0;
    if (o.transfer_id !== null) {
      if (!isFiat(o.currency)) get(o.currency, o);
      continue;
    }
    if (o.type === 'deposit' && !isFiat(o.currency)) {
      const x = get(o.currency, o);
      x.first ??= o.date;
      x.invested += o.cost_amount && o.cost_currency ? conv(o.cost_amount, o.cost_currency) : conv(o.amount, o.currency);
    } else if (o.type === 'withdrawal' && !isFiat(o.currency)) {
      const x = get(o.currency, o);
      x.proceeds += conv(o.amount, o.currency);
      x.fees += fee;
    } else if (o.type === 'exchange' && o.bought_currency && o.bought_amount) {
      const sold = o.currency;
      const got = o.bought_currency;
      const deal = isFiat(sold) ? conv(o.amount, sold) : isFiat(got) ? conv(o.bought_amount, got) : conv(o.amount, sold);
      const accrued = o.accrued_amount && o.accrued_currency ? conv(o.accrued_amount, o.accrued_currency) : 0;
      if (!isFiat(got)) {
        const x = get(got, o);
        x.first ??= o.date;
        x.invested += deal;
        x.accrued_paid += accrued;
        x.fees += fee;
      }
      if (!isFiat(sold)) {
        const x = get(sold, o);
        x.proceeds += deal;
        x.accrued_received += accrued;
        if (isFiat(got)) x.fees += fee;
      }
    } else if (o.type === 'income') {
      if (o.ref_asset) get(o.ref_asset, o).payments += conv(o.amount, o.currency);
      else if (!isFiat(o.currency)) get(o.currency, o).first ??= o.date; // staking: already in value
    }
  }
  // All tax refunds: one extra row (asset "TAX_REFUND"), payments only.
  const refunds = sorted.filter((o) => o.type === 'tax_refund');
  const refundSum = refunds.reduce((t, o) => t + toCur(parseFloat(o.amount), o.currency, cur, o.date), 0);
  const qty: Record<Asset, number> = {};
  for (const a of accounts) {
    const b = balances(a.id, on);
    for (const k of Object.keys(b)) qty[k] = (qty[k] ?? 0) + b[k];
  }
  const assets = [...m.entries()].map(([asset, x]) => {
    const q = qty[asset] ?? 0;
    const value = Math.abs(q) > 1e-12 ? toCur(q, asset, cur, on) : 0;
    const result = x.proceeds + x.payments + value - x.invested - x.fees;
    const paymentsNet = x.payments - x.accrued_paid + x.accrued_received;
    const sec = SECURITIES.find((y) => y.isin === asset);
    return {
      asset,
      name: sec && knownSecurities.has(asset) ? sec.name : null,
      kind: (sec ? sec.kind : null) as AssetProfit['kind'],
      status: (Math.abs(q) > 1e-12 ? 'open' : 'closed') as AssetProfit['status'],
      quantity: q8(q),
      first_date: x.first,
      last_date: x.last,
      accounts: [...x.accounts],
      invested: s2(x.invested),
      proceeds: s2(x.proceeds),
      payments: s2(x.payments),
      accrued_paid: s2(x.accrued_paid),
      accrued_received: s2(x.accrued_received),
      payments_net: s2(paymentsNet),
      fees: s2(x.fees),
      expenses: s2(0),
      value: s2(value),
      price_result: s2(result - paymentsNet),
      result: s2(result),
      rate: x.invested + x.fees > 0 ? (result / (x.invested + x.fees)).toFixed(6) : null,
    };
  });
  assets.sort((a, b) => (a.status !== b.status ? (a.status === 'open' ? -1 : 1) : parseFloat(b.result) - parseFloat(a.result)));
  if (refunds.length) {
    const z = s2(0);
    assets.push({
      asset: 'TAX_REFUND',
      name: 'Возвраты налога',
      kind: 'tax_refund',
      status: 'tax_refund',
      quantity: '0',
      first_date: refunds[0].date,
      last_date: refunds[refunds.length - 1].date,
      accounts: [...new Set(refunds.map((o) => o.account_id))],
      invested: z,
      proceeds: z,
      payments: s2(refundSum),
      accrued_paid: z,
      accrued_received: z,
      payments_net: s2(refundSum),
      fees: z,
      expenses: z,
      value: z,
      price_result: z,
      result: s2(refundSum),
      rate: null,
    });
  }
  const sum = (k: 'invested' | 'proceeds' | 'payments' | 'payments_net' | 'fees' | 'expenses' | 'value' | 'price_result' | 'result') =>
    s2(assets.reduce((t, a) => t + parseFloat(a[k]), 0));
  return {
    currency: cur,
    on,
    assets,
    totals: {
      invested: sum('invested'),
      proceeds: sum('proceeds'),
      payments: sum('payments'),
      payments_net: sum('payments_net'),
      fees: sum('fees'),
      expenses: sum('expenses'),
      value: sum('value'),
      price_result: sum('price_result'),
      result: sum('result'),
    },
  };
}

let importCount = 0;

const handle = async (method: string, path: string, body: unknown): Promise<unknown> => {
  await new Promise((r) => setTimeout(r, 250 + Math.random() * 250));
  const url = new URL(path, 'http://x');
  const q = (k: string) => url.searchParams.get(k) ?? undefined;
  const p = url.pathname;
  const cur = (q('currency') ?? 'RUB') as Currency;
  const today = todayISO();

  if (method === 'GET' && p === '/meta') {
    const first = ops.length ? ops.map((o) => o.date).sort()[0] : null;
    return { first_operation_date: first, today };
  }
  if (method === 'GET' && p === '/accounts') return accounts;
  if (method === 'POST' && p === '/accounts') {
    const { name, kind } = body as { name: string; kind: Kind };
    if (kind !== 'cash' && kind !== 'crypto' && kind !== 'brokerage') throw new ApiError(422, 'Этот тип счёта пока не поддерживается');
    const a = { id: `acc${nextAcc++}`, name, kind };
    accounts.push(a);
    return a;
  }
  let m = p.match(/^\/accounts\/(.+)$/);
  if (m) {
    const a = accounts.find((x) => x.id === m![1]);
    if (!a) throw new ApiError(404, 'Счёт не найден');
    if (method === 'PATCH') {
      a.name = (body as { name: string }).name;
      return a;
    }
    if (method === 'DELETE') {
      if (ops.some((o) => o.account_id === a.id)) throw new ApiError(409, 'Нельзя удалить счёт, по которому есть операции. Сначала удалите операции.');
      accounts = accounts.filter((x) => x !== a);
      return null;
    }
  }
  if (method === 'GET' && p === '/operations') {
    const id = q('account_id');
    return id ? ops.filter((o) => o.account_id === id) : ops;
  }
  if (method === 'POST' && p === '/operations') {
    const b = body as NewOperation;
    checkRules(b);
    const before = ops;
    const created = makeOps(b, nextOp++, b.type === 'transfer' ? nextOp++ : 0, b.type === 'transfer' ? nextTransfer++ : null);
    ops = [...created, ...ops];
    sortOps();
    const neg = anyNegative();
    if (neg) {
      ops = before;
      throw new ApiError(422, neg);
    }
    return created;
  }
  m = p.match(/^\/operations\/(\d+)$/);
  if (m && method === 'PUT') {
    const b = body as NewOperation;
    const o = ops.find((x) => x.id === Number(m![1]));
    if (!o) throw new ApiError(404, 'Операция не найдена');
    if ((o.transfer_id !== null) !== (b.type === 'transfer')) throw new ApiError(422, 'Перевод нельзя превратить в другую операцию и наоборот');
    checkRules(b);
    const before = ops;
    const sides = o.transfer_id !== null ? ops.filter((x) => x.transfer_id === o.transfer_id) : [o];
    const from = sides.find((x) => x.type === 'withdrawal') ?? sides[0];
    const to = sides.find((x) => x !== from) ?? from;
    const changed = makeOps(b, from.id, to.id, o.transfer_id).map((x) => ({ ...x, external_id: sides.find((y) => y.id === x.id)?.external_id ?? null }));
    ops = [...changed, ...ops.filter((x) => !sides.includes(x))];
    sortOps();
    const neg = anyNegative();
    if (neg) {
      ops = before;
      throw new ApiError(422, neg);
    }
    return changed;
  }
  m = p.match(/^\/operations\/(\d+)$/);
  if (m && method === 'DELETE') {
    const id = Number(m[1]);
    const o = ops.find((x) => x.id === id);
    if (!o) throw new ApiError(404, 'Операция не найдена');
    const before = ops;
    ops = ops.filter((x) => x.id !== id && (o.transfer_id === null || x.transfer_id !== o.transfer_id));
    if (anyNegative()) {
      ops = before;
      throw new ApiError(409, 'После удаления баланс станет отрицательным');
    }
    return null;
  }
  if (method === 'GET' && p === '/summary') {
    const on = q('on') ?? today;
    const L = lots(on, cur);
    const all = new Map<Asset, Lot>();
    const list = accounts.map((a) => {
      const holdings = [...(L.get(a.id) ?? new Map<Asset, Lot>()).entries()]
        .filter(([, l]) => Math.abs(l.qty) > 1e-12)
        .map(([asset, l]) => {
          const g = all.get(asset) ?? { qty: 0, cost: 0 };
          all.set(asset, { qty: g.qty + l.qty, cost: g.cost + l.cost });
          return position(asset, l, on, cur);
        });
      return { ...a, value: s2(holdings.reduce((s, h) => s + parseFloat(h.value), 0)), holdings };
    });
    const positions = [...all.entries()].map(([asset, l]) => position(asset, l, on, cur));
    return { currency: cur, on, total: s2(list.reduce((s, a) => s + parseFloat(a.value), 0)), accounts: list, positions };
  }
  if (method === 'GET' && p === '/profit') return profit(cur, q('on') ?? today);
  if (method === 'GET' && p === '/returns') {
    const start = q('start')!;
    const end = q('end')!;
    return {
      currency: cur,
      start,
      end,
      portfolio: { ...dietz(accounts.map((a) => a.id), start, end, cur, true), by_currency: byCur(accounts.map((a) => a.id), start, end, true) },
      accounts: accounts.map((a) => ({ ...a, ...dietz([a.id], start, end, cur, false), by_currency: byCur([a.id], start, end, false) })),
    };
  }
  if (method === 'GET' && p === '/history') {
    const start = q('start')!;
    const end = q('end')!;
    const n = Math.max(2, Number(q('points') ?? 60));
    const span = daysBetween(start, end);
    const out: HistoryPoint[] = [];
    const seen = new Set<string>();
    for (let i = 0; i < n; i++) {
      const dt = parseISO(start);
      dt.setDate(dt.getDate() + Math.round((span * i) / (n - 1)));
      const date = toISO(dt);
      if (seen.has(date)) continue;
      seen.add(date);
      const acc: Record<string, string> = {};
      let total = 0;
      for (const a of accounts) {
        const v = value(a.id, date, cur);
        acc[a.id] = s2(v);
        total += v;
      }
      out.push({ date, total: s2(total), accounts: acc });
    }
    return out;
  }
  if (method === 'GET' && p === '/prices') {
    const qty: Record<string, number> = {};
    for (const a of accounts) {
      const b = balances(a.id, today);
      for (const k of Object.keys(b)) if (!isFiat(k) && !isSecurity(k)) qty[k] = (qty[k] ?? 0) + b[k]; // crypto only
    }
    const yesterday = toISO(new Date(parseISO(today).getTime() - 86_400_000));
    const L = lots(today, cur);
    const costBy: Record<string, number> = {};
    for (const lm of L.values()) for (const [a, l] of lm) costBy[a] = (costBy[a] ?? 0) + l.cost;
    const minute = new Date(Math.floor(Date.now() / 60000) * 60000);
    return {
      currency: cur,
      updated_at: minute.toISOString(),
      assets: Object.keys(qty).map((asset) => {
        const pu = priceUsd(asset, today)!;
        const py = priceUsd(asset, yesterday)!;
        const pc = toCur(1, asset, cur, today);
        return {
          asset,
          price: s2(pc),
          price_usd: pu.toFixed(pu < 1 ? 8 : 2),
          change_24h: STABLE.has(asset) ? '0.0001' : ((pu - py) / py).toFixed(6),
          quantity: q8(qty[asset]),
          value: s2(pc * qty[asset]),
          avg_price: qty[asset] > 0 ? (costBy[asset] / qty[asset]).toFixed(2) : null,
          pnl: s2(pc * qty[asset] - costBy[asset]),
          pnl_rate: costBy[asset] > 0 ? ((pc * qty[asset] - costBy[asset]) / costBy[asset]).toFixed(6) : null,
        };
      }),
    };
  }
  if (method === 'GET' && p === '/securities') {
    return SECURITIES.filter((x) => knownSecurities.has(x.isin)).map(({ isin, name, kind }) => ({ isin, name, kind }));
  }
  if (method === 'GET' && p === '/securities/check') {
    const isin = (q('isin') ?? '').trim().toUpperCase();
    const pr = isSecurity(isin) ? securityRub(isin, today) : null;
    const name = pr === null ? null : SECURITIES.find((x) => x.isin === isin)?.name ?? null;
    return { isin, ok: pr !== null, name, price: pr === null ? null : s2(pr) };
  }
  if (method === 'POST' && p === '/import/alfa') {
    const a = accounts.find((x) => x.id === q('account_id'));
    if (!a) throw new ApiError(404, 'Счёт не найден');
    if (a.kind !== 'brokerage') throw new ApiError(422, 'Отчёт брокера можно загрузить только в брокерский счёт');
    if (!(body instanceof Blob) || body.size === 0) throw new ApiError(422, 'Пустой файл');
    // Fake import: the first upload adds a fund purchase and a coupon; next uploads add nothing.
    const start = addMonths(today, -1);
    const added: Operation[] = [];
    if (importCount++ === 0) {
      knownSecurities.add('RU000A1034U7');
      added.push(
        { ...blank, id: nextOp++, account_id: a.id, type: 'exchange', date: start, amount: '1600.00', currency: 'RUB', bought_amount: '1000', bought_currency: 'RU000A1034U7', external_id: 'alfa:mock:t3' },
        { ...blank, id: nextOp++, account_id: a.id, type: 'income', date: today, amount: '1250.00', currency: 'RUB', ref_asset: 'RU000A1038V6', note: 'Купон', external_id: 'alfa:mock:c2' },
      );
      ops = [...added, ...ops];
      sortOps();
    }
    const result: ImportResult = {
      added: added.length,
      skipped: importCount === 1 ? 5 : 7,
      securities: 3,
      period: [start, today],
      warnings: ['Строка 42: неизвестный тип операции «Перевод ЦБ» — пропущена'],
      mismatches: [{ asset: 'RUB', expected: '-38210.48', actual: '-38110.48' }],
    };
    return result;
  }
  if (method === 'GET' && p === '/prices/check') {
    const asset = (q('asset') ?? '').toUpperCase();
    const pu = isSecurity(asset) ? null : priceUsd(asset, today);
    return { asset, ok: pu !== null, price_usd: pu === null ? null : pu.toFixed(pu < 1 ? 8 : 2) };
  }
  if (method === 'GET' && p === '/rates/cbr/latest') {
    return {
      today,
      rates: Object.keys(CBR_META).map((code) => {
        const date = lastCbrDate(today);
        const before = parseISO(date);
        before.setDate(before.getDate() - 1);
        const prevDate = lastCbrDate(toISO(before));
        const rate = Number(r4(cbrRateOn(code, date)));
        const prev = Number(r4(cbrRateOn(code, prevDate)));
        return {
          code,
          ...CBR_META[code],
          rate: r4(rate),
          date,
          prev_rate: r4(prev),
          change: r4(rate - prev),
          change_rate: ((rate - prev) / prev).toFixed(6),
        };
      }),
    };
  }
  if (method === 'GET' && p === '/rates/cbr/history') {
    const codes = (q('codes') ?? Object.keys(CBR_META).join(',')).split(',').filter(Boolean);
    for (const c of codes) if (!CBR_META[c]) throw new ApiError(422, `Неизвестный код валюты: ${c}`);
    const start = q('start')!;
    const end = q('end') ?? today;
    const at = (d: string) => Object.fromEntries(codes.map((c) => [c, r4(cbrRateOn(c, lastCbrDate(d)))]));
    const points = [{ date: start, rates: at(start) }];
    const d = parseISO(start);
    d.setDate(d.getDate() + 1);
    for (let iso = toISO(d); iso <= end; d.setDate(d.getDate() + 1), iso = toISO(d)) {
      if (isCbrDate(iso)) points.push({ date: iso, rates: at(iso) });
    }
    return { start, end, currencies: codes.map((code) => ({ code, ...CBR_META[code] })), points };
  }
  throw new ApiError(404, `Mock: нет обработчика ${method} ${p}`);
};

// Return copies, like a real HTTP response (new objects on every call).
const route: Transport = async (method, path, body) => {
  const r = await handle(method, path, body);
  return r === null ? null : JSON.parse(JSON.stringify(r));
};

export function installMock() {
  if (!new URLSearchParams(window.location.search).has('empty')) seed();
  setTransport(route);
  console.info('[invest] Mock API is ON (dev only).');
}
