import { ChevronDown, ChevronRight, HelpCircle } from 'lucide-react';
import { Fragment, useEffect, useMemo, useState } from 'react';
import { api } from '../../api/client';
import { isFiat, isSecurity, positionKey, type Currency, type Operation, type Position, type Prices, type Security, type SecurityDetails } from '../../api/types';
import { CoinIcon, securityKindLabel } from '../../components/CoinIcon';
import { Delta } from '../../components/Delta';
import { pnlClass } from '../../components/HoldingChip';
import { LiveBadge } from '../../components/LiveBadge';
import { HoverTip } from '../../components/ui/HoverTip';
import { Input, Select } from '../../components/ui/Field';
import { Skeleton } from '../../components/ui/Skeleton';
import { cn } from '../../components/ui/cn';
import { slotColor } from '../../lib/colors';
import { dateLong, dateShort } from '../../lib/dates';
import { assetAmount, assetName, CURRENCY_NAME, money, percent, price, sign, toNumber } from '../../lib/format';
import { useSecurities } from '../../lib/securities';

const th = 'px-4 py-2.5 text-xs font-medium text-muted';

export const AVG_PRICE_HELP =
  'Средняя цена покупки оставшихся лотов (FIFO: при продаже и выводе списываются самые ранние покупки). Внесённая валюта — по курсу ЦБ на дату внесения; купленная — по цене сделки с комиссией.';

export const COIN_NAME: Record<string, string> = {
  BTC: 'Bitcoin', ETH: 'Ethereum', USDT: 'Tether', USDC: 'USD Coin', SOL: 'Solana', TON: 'Toncoin', BNB: 'BNB', XRP: 'XRP', DOGE: 'Dogecoin', TRX: 'TRON',
};

/**
 * Title and secondary text of an asset: a security shows its name (ISIN below),
 * fiat and crypto show the code (full name below).
 */
export function assetTitles(p: Pick<Position, 'currency' | 'name' | 'account_name'>, sec?: Security): { title: string; sub: string } {
  const a = p.currency;
  if (isFiat(a)) return { title: a, sub: p.account_name ?? CURRENCY_NAME[a as Currency] };
  if (isSecurity(a)) {
    const name = p.name ?? sec?.name;
    return { title: assetName(a, name), sub: name ? a : securityKindLabel(sec?.kind) };
  }
  return { title: a, sub: COIN_NAME[a] ?? 'Криптовалюта' };
}

interface Props {
  positions: Position[] | undefined;
  /** Live crypto prices (only when the period ends today). */
  prices: Prices | undefined;
  currency: Currency;
  on: string | undefined;
  live: boolean;
  dim: boolean;
  assetSlots: Record<string, number>;
  dark: boolean;
  operations: Operation[] | undefined;
}

/**
 * All positions of the portfolio: quantity, average purchase price, current
 * price, value and unrealised P&L. Crypto rows add the live price and 24 h change.
 */
export function PositionsCard({ positions, prices, currency, on, live, dim, assetSlots, dark, operations }: Props) {
  const securities = useSecurities();
  const [details, setDetails] = useState<Map<string, SecurityDetails>>(() => new Map());
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const priceBy = new Map((live ? prices?.assets ?? [] : []).map((p) => [p.asset, p]));
  const rows = positions ? [...positions].filter((p) => toNumber(p.amount) !== 0).sort((a, b) => toNumber(b.value) - toNumber(a.value)) : undefined;
  const groups = useMemo(() => {
    if (!rows) return undefined;
    const result = new Map<string, Position[]>();
    const label = (p: Position) => isSecurity(p.currency) ? 'Брокерские активы' : !isFiat(p.currency) ? 'Криптоактивы' : 'Денежные средства';
    for (const row of rows) {
      const name = label(row);
      const current = result.get(name) ?? [];
      current.push(row);
      result.set(name, current);
    }
    return ['Брокерские активы', 'Криптоактивы', 'Денежные средства']
      .filter((name) => result.has(name))
      .map((name) => ({ name, rows: result.get(name)! }));
  }, [rows]);
  // Load details for every ISIN. The local securities registry may not have a
  // kind yet, while the position itself is still a valid security.
  const securityIsins = useMemo(() => (rows ?? []).filter((p) => isSecurity(p.currency)).map((p) => p.currency), [rows]);
  useEffect(() => {
    let alive = true;
    const missing = securityIsins.filter((isin) => !details.has(isin));
    if (!missing.length) return () => { alive = false; };
    Promise.all(missing.map((isin) => api.securityDetails(isin).then((d) => [isin, d] as const).catch(() => null)))
      .then((loaded) => {
        if (!alive) return;
        const next = new Map(details);
        loaded.forEach((item) => item && next.set(item[0], item[1]));
        if (next.size !== details.size) setDetails(next);
      });
    return () => { alive = false; };
  }, [securityIsins.join(','), details]);
  if (rows && rows.length === 0) return null;
  const hasCrypto = !!rows?.some((r) => !isFiat(r.currency) && !isSecurity(r.currency));
  const hasSecurities = !!rows?.some((r) => isSecurity(r.currency));
  // Shares are of the assets only: a negative position (margin debt) is not a share.
  const total = rows?.reduce((sum, r) => sum + Math.max(0, toNumber(r.value)), 0) ?? 0;

  return (
    <div className={cn('card overflow-hidden shadow-card transition-opacity duration-200', dim && 'opacity-60')}>
      <div className="flex items-center justify-between px-6 py-4">
        <div>
          <h2 className="text-[15px] font-semibold tracking-tight">Позиции</h2>
          <p className="mt-0.5 text-[13px] text-muted">
            Весь портфель по активам{on ? `, на ${dateLong(on)}` : ''} · в {currency}
            {hasCrypto && ' · крипта по ценам Binance'}
            {hasSecurities && ' · бумаги по ценам MOEX'}
          </p>
        </div>
        {live && hasCrypto && prices && <LiveBadge at={prices.updated_at} />}
      </div>
      {/* Широкая таблица прокручивается по горизонтали, а не обрезается краем карточки */}
      <div className="overflow-x-auto">
        <table className="w-full text-[13px]">
          <thead className="border-y border-line bg-surface-2/50">
            <tr>
              <th className={cn(th, 'pl-6 text-left')}>Актив</th>
              <th className={cn(th, 'text-right')}>Количество</th>
              <th className={cn(th, 'text-right')}>
                <HoverTip align="center" tip={<span className="block w-[320px] whitespace-normal leading-5">{AVG_PRICE_HELP}</span>}>
                  <span className="inline-flex cursor-help items-center gap-1">
                    Средняя цена
                    <HelpCircle className="h-3.5 w-3.5 text-subtle" />
                  </span>
                </HoverTip>
              </th>
              <th className={cn(th, 'text-right')}>Цена сейчас</th>
              {live && hasCrypto && <th className={cn(th, 'text-right')}>За 24 ч</th>}
              <th className={cn(th, 'text-left')}>Доля</th>
              <th className={cn(th, 'text-right')}>Стоимость</th>
              <th className={cn(th, 'pr-6 text-right')}>Прибыль</th>
            </tr>
          </thead>
          <tbody>
            {!rows
              ? [0, 1, 2].map((i) => (
                  <tr key={i} className="border-b border-line last:border-0">
                    {Array.from({ length: 7 }, (_, j) => (
                      <td key={j} className={cn('px-4 py-4', j === 0 && 'pl-6')}>
                        <Skeleton className="h-4" />
                      </td>
                    ))}
                  </tr>
                ))
              : groups?.flatMap((group) => [
                  <tr key={`group-${group.name}`} className="border-y border-line bg-surface-2/50">
                    <td colSpan={8 + (live && hasCrypto ? 1 : 0)} className="px-6 py-2.5 text-xs font-semibold text-muted">
                      {group.name}
                    </td>
                  </tr>,
                  ...group.rows.map((r) => {
                  const live24 = priceBy.get(r.currency);
                  const same = r.currency === currency;
                  // Current price: live crypto price, else value / quantity (display only).
                  const now = live24 ? live24.price : same ? null : String(toNumber(r.value) / toNumber(r.amount));
                  const negative = sign(r.amount) < 0;
                  const sec = securities.get(r.currency);
                  const { title, sub } = assetTitles(r, sec);
                  const detail = details.get(r.currency);
                  const bond = isSecurity(r.currency) && (sec?.kind === 'bond' || detail?.available === true);
                  const key = positionKey(r);
                  return (
                    <Fragment key={key}>
                    <tr className="border-b border-line transition-colors last:border-0 hover:bg-surface-2/40">
                      <td className="py-3 pl-6 pr-4">
                        <div className="flex items-center gap-3">
                          {bond ? <button className="focus-ring rounded p-0.5 text-subtle hover:text-fg" onClick={() => setExpanded((old) => { const next = new Set(old); next.has(key) ? next.delete(key) : next.add(key); return next; })} aria-label="Показать параметры облигации">{expanded.has(key) ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}</button> : <span className="w-5" />}
                          <CoinIcon asset={r.currency} kind={sec?.kind} />
                          <div className="min-w-0">
                            <div className="max-w-[240px] truncate font-semibold tracking-tight" title={title}>
                              {title}
                            </div>
                            <div className="num text-xs text-subtle">{negative ? `${sub} · маржа` : sub}</div>
                          </div>
                        </div>
                      </td>
                      <td className={cn('num px-4 py-3 text-right', negative ? 'text-down' : 'text-muted')}>{assetAmount(r.amount, r.currency)}</td>
                      <td className="num px-4 py-3 text-right">
                        {r.avg_price !== null && !negative ? price(r.avg_price, currency) : <span className="text-subtle">—</span>}
                      </td>
                      <td className="px-4 py-3 text-right">
                        {bond ? <><div className="num font-medium">{price(toNumber(r.value) / Math.max(toNumber(r.amount), 1), currency)}</div></> : now !== null ? (
                          <>
                            <div className="num font-medium">{price(now, currency)}</div>
                            {live24 && currency !== 'USD' && <div className="num mt-0.5 text-xs text-subtle">{price(live24.price_usd, 'USD')}</div>}
                          </>
                        ) : (
                          <span className="text-subtle">—</span>
                        )}
                      </td>
                      {live && hasCrypto && (
                        <td className="px-4 py-3 text-right">
                          {live24 ? <Delta value={live24.change_24h} text={percent(live24.change_24h)} /> : <span className="text-subtle">—</span>}
                        </td>
                      )}
                      <td className="px-4 py-3">
                        {negative ? (
                          <span className="text-xs text-subtle" title="Долг брокеру не входит в доли активов">
                            долг, не в долях
                          </span>
                        ) : (
                          <ShareCell share={total > 0 ? toNumber(r.value) / total : 0} color={slotColor(assetSlots[positionKey(r)], dark)} />
                        )}
                      </td>
                      <td className={cn('num px-4 py-3 text-right font-medium', negative && 'text-down')}>{money(r.value, currency)}</td>
                      <td className="py-3 pl-4 pr-6 text-right">
                        {same || negative ? (
                          <span className="text-subtle">—</span>
                        ) : (
                          <>
                            <div className={cn('num font-medium', pnlClass(r.pnl))}>{money(r.pnl, currency, { signed: true })}</div>
                            {r.pnl_rate !== null && (
                              <div className="mt-0.5 flex justify-end">
                                <Delta value={r.pnl} text={percent(r.pnl_rate)} className="text-xs" />
                              </div>
                            )}
                          </>
                        )}
                      </td>
                    </tr>
                    {bond && expanded.has(key) && <BondDetailsRow detail={detail} position={r} operations={operations} />}
                    </Fragment>
                  );
                  }),
                ])}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function BondDetailsRow({ detail, position, operations }: { detail?: SecurityDetails; position: Position; operations?: Operation[] }) {
  const couponOps = (operations ?? []).filter((o) => o.type === 'income' && o.ref_asset === position.currency);
  const couponTotal = couponOps.reduce((sum, o) => sum + toNumber(o.amount), 0);
  const couponCurrency = couponOps[0]?.currency;
  const face = detail?.face_value ? toNumber(detail.face_value) : 0;
  const automaticFormula = detail?.coupon_formula_auto ?? (detail?.coupon_type?.toLowerCase().includes('float') ? `Плавающий купон${detail.coupon_type ? `: ${detail.coupon_type}` : ''}` : detail?.coupon_percent ? 'Фиксированный процент' : '');
  const initialFormula = parseFormula(detail?.coupon_formula_manual ? detail.coupon_formula : automaticFormula, detail);
  const [formulaKind, setFormulaKind] = useState<FormulaKind>(initialFormula.kind);
  const [fixedRate, setFixedRate] = useState(initialFormula.fixedRate);
  const [floatingBase, setFloatingBase] = useState(initialFormula.base);
  const [floatingSpread, setFloatingSpread] = useState(initialFormula.spread);
  const [savedManual, setSavedManual] = useState(!!detail?.coupon_formula_manual);
  useEffect(() => {
    const next = parseFormula(detail?.coupon_formula_manual ? detail.coupon_formula : automaticFormula, detail);
    setFormulaKind(next.kind);
    setFixedRate(next.fixedRate);
    setFloatingBase(next.base);
    setFloatingSpread(next.spread);
    setSavedManual(!!detail?.coupon_formula_manual);
  }, [detail?.coupon_formula, detail?.coupon_formula_manual, detail?.coupon_formula_auto]);
  const manualAnnualRate = formulaKind === 'fixed' && Number(fixedRate) > 0 ? Number(fixedRate) / 100 : null;
  const floatingRate = formulaKind === 'floating' && floatingBase !== 'RUONIA' && detail?.key_rate_percent && Number(floatingSpread) >= 0
    ? (toNumber(detail.key_rate_percent) + Number(floatingSpread)) / 100
    : null;
  const annualCoupon = manualAnnualRate ?? floatingRate ?? (detail?.coupon_percent ? toNumber(detail.coupon_percent) / 100 : detail?.coupon_value && detail.coupon_period && face ? (toNumber(detail.coupon_value) * 365) / detail.coupon_period / face : null);
  const currentPrice = toNumber(position.value) / Math.max(toNumber(position.amount), 1);
  const currentYield = annualCoupon && currentPrice > 0 && face ? (annualCoupon * face) / currentPrice : null;
  const ytm = detail?.yield_percent ? toNumber(detail.yield_percent) / 100 : detail ? bondYield(detail, currentPrice, manualAnnualRate ?? floatingRate) : null;
  const draftFormula = formulaKind === 'fixed'
    ? `${fixedRate || '0'}% годовых`
    : `${floatingBase} + ${floatingSpread || '0'} п.п.`;
  const formula = savedManual ? draftFormula : automaticFormula || '—';
  const saveFormula = () => {
    api.setSecurityFormula(position.currency, draftFormula).then(() => setSavedManual(true)).catch(() => undefined);
  };
  return (
    <tr className="border-b border-line bg-surface-2/30">
      <td colSpan={8} className="px-6 py-4">
        <div className="grid gap-x-8 gap-y-3 text-[12px] sm:grid-cols-2 lg:grid-cols-4">
          <BondMetric label="Доходность к погашению" value={ytm === null ? '—' : percent(String(ytm), { signed: false })} hint="Оценка по текущей цене, номиналу и графику фиксированного купона." />
          <BondMetric label="Текущая доходность" value={currentYield === null ? '—' : percent(String(currentYield), { signed: false })} hint="Годовой купон / текущая цена." />
          <BondMetric label="Получено купонов" value={couponCurrency ? money(couponTotal, couponCurrency as Currency) : '—'} />
          <BondMetric label="Текущий НКД" value={detail?.current_nkd ? `${price(detail.current_nkd, 'RUB')}` : '—'} hint="НКД по текущей котировке MOEX." />
          <BondMetric label="Размер купона" value={detail?.coupon_value ? `${detail.coupon_value} ${detail.face_unit ?? '₽'} за выплату${detail.coupon_period ? ` раз в ${detail.coupon_period} дн.` : ''}` : detail?.coupon_percent ? `${percent(String(toNumber(detail.coupon_percent) / 100), { signed: false })} годовых` : '—'} />
          <div className="sm:col-span-2 rounded-xl border border-line bg-surface-2/40 p-3">
            <div className="mb-3 flex items-center justify-between gap-3">
              <div>
                <div className="text-[13px] font-semibold">Формула купона</div>
                <div className="mt-0.5 text-xs text-subtle">{formula}</div>
              </div>
              <span className={cn('rounded-full px-2 py-1 text-[11px] font-medium', savedManual ? 'bg-accent/10 text-accent' : 'bg-surface-3 text-muted')}>
                {savedManual ? 'Введено вручную' : 'Автоматически'}
              </span>
            </div>
            <div className="grid gap-2 sm:grid-cols-[150px_1fr_auto] sm:items-end">
              <label className="text-xs text-muted">Тип купона<Select value={formulaKind} onChange={(event) => { setFormulaKind(event.target.value as FormulaKind); setSavedManual(false); }}>
                <option value="fixed">Фиксированный</option>
                <option value="floating">Плавающий</option>
              </Select></label>
              {formulaKind === 'fixed' ? (
                <label className="text-xs text-muted">Ставка, % годовых<Input type="number" min="0" step="0.01" value={fixedRate} onChange={(event) => { setFixedRate(event.target.value); setSavedManual(false); }} /></label>
              ) : (
                <div className="grid grid-cols-[1fr_130px] gap-2">
                  <label className="text-xs text-muted">Базовая ставка<Select value={floatingBase} onChange={(event) => { setFloatingBase(event.target.value); setSavedManual(false); }}>
                    <option>Ключевая ставка ЦБ РФ</option>
                    <option>RUONIA</option>
                  </Select></label>
                  <label className="text-xs text-muted">Спред, п.п.<Input type="number" step="0.01" value={floatingSpread} onChange={(event) => { setFloatingSpread(event.target.value); setSavedManual(false); }} /></label>
                </div>
              )}
              <button className="h-9 rounded-lg bg-accent px-3 text-xs font-medium text-white transition-colors hover:bg-accent/90 disabled:opacity-50" disabled={savedManual} onClick={saveFormula}>Сохранить</button>
            </div>
            {!savedManual && automaticFormula && <div className="mt-2 text-[11px] text-subtle">Автоматическое значение: {automaticFormula}</div>}
            {formulaKind === 'floating' && floatingBase !== 'RUONIA' && detail?.key_rate_percent && <div className="mt-2 text-[11px] text-subtle">Ключевая ставка ЦБ: {detail.key_rate_percent}% годовых · кэш на день</div>}
          </div>
          <BondMetric label="Погашение" value={detail?.maturity_date ? dateShort(detail.maturity_date) : '—'} />
          <BondMetric label="Следующий купон" value={detail?.coupon_date ? dateShort(detail.coupon_date) : '—'} />
        </div>
      </td>
    </tr>
  );
}

/** Approximate yield-to-maturity for fixed-rate bonds using periodic cash flows. */
function bondYield(detail: SecurityDetails, priceNow: number, annualRateOverride?: number | null): number | null {
  const face = detail.face_value ? toNumber(detail.face_value) : 0;
  const inferredPeriod = detail.coupon_value && detail.coupon_percent && face
    ? (365 * toNumber(detail.coupon_value)) / ((toNumber(detail.coupon_percent) / 100) * face)
    : null;
  const couponPeriod = detail.coupon_period ?? inferredPeriod;
  if (!detail.maturity_date || !couponPeriod || !face || priceNow <= 0) return null;
  if (annualRateOverride === null || annualRateOverride === undefined) {
    if (!detail.coupon_value && !detail.coupon_percent) return null;
  }
  const days = (Date.parse(`${detail.maturity_date}T00:00:00`) - Date.now()) / 86_400_000;
  if (days <= 0) return null;
  const periodYears = couponPeriod / 365;
  const periods = Math.max(1, Math.ceil(days / couponPeriod));
  const coupon = annualRateOverride !== null && annualRateOverride !== undefined
    ? annualRateOverride * face * periodYears
    : detail.coupon_value ? toNumber(detail.coupon_value) : (toNumber(detail.coupon_percent!) / 100) * face * periodYears;
  const pv = (rate: number) => {
    let result = 0;
    for (let i = 1; i <= periods; i++) result += (coupon + (i === periods ? face : 0)) / (1 + rate) ** i;
    return result;
  };
  let low = -0.99;
  let high = 10;
  for (let i = 0; i < 60; i++) {
    const mid = (low + high) / 2;
    if (pv(mid) > priceNow) low = mid;
    else high = mid;
  }
  return (1 + (low + high) / 2) ** (365 / couponPeriod) - 1;
}

type FormulaKind = 'fixed' | 'floating';

function parseFormula(formula: string | null | undefined, detail?: SecurityDetails): { kind: FormulaKind; fixedRate: string; base: string; spread: string } {
  const text = formula ?? '';
  const lower = text.toLowerCase();
  const kind: FormulaKind = lower.includes('ruonia') || lower.includes('ключев') || lower.includes('плава') ? 'floating' : 'fixed';
  const spread = text.match(/\+\s*([0-9]+(?:[.,][0-9]+)?)/)?.[1]?.replace(',', '.') ?? '';
  const fixedRate = detail?.coupon_percent ? String(toNumber(detail.coupon_percent)) : text.match(/([0-9]+(?:[.,][0-9]+)?)\s*%/)?.[1]?.replace(',', '.') ?? '';
  return { kind, fixedRate, base: lower.includes('ruonia') ? 'RUONIA' : 'Ключевая ставка ЦБ РФ', spread };
}

function BondMetric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return <div><div className="text-subtle">{label}</div><div className="mt-0.5 font-medium" title={hint}>{value}</div></div>;
}

/** Share of the portfolio: a short bar in the entity colour and the percent. */
export function ShareCell({ share, color }: { share: number; color: string }) {
  return (
    <div className="flex min-w-[120px] items-center gap-2.5">
      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-3">
        <div
          className="h-full rounded-full transition-[width] duration-500"
          style={{ width: `${Math.max(0, Math.min(100, share * 100))}%`, backgroundColor: color }}
        />
      </div>
      <span className="num w-12 text-right text-xs text-muted">{percent(String(share), { signed: false })}</span>
    </div>
  );
}
