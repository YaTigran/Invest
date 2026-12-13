import { HelpCircle } from 'lucide-react';
import { isFiat, isSecurity, positionKey, type Currency, type Position, type Prices, type Security } from '../../api/types';
import { CoinIcon, securityKindLabel } from '../../components/CoinIcon';
import { Delta } from '../../components/Delta';
import { pnlClass } from '../../components/HoldingChip';
import { LiveBadge } from '../../components/LiveBadge';
import { HoverTip } from '../../components/ui/HoverTip';
import { Skeleton } from '../../components/ui/Skeleton';
import { cn } from '../../components/ui/cn';
import { slotColor } from '../../lib/colors';
import { dateLong } from '../../lib/dates';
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
}

/**
 * All positions of the portfolio: quantity, average purchase price, current
 * price, value and unrealised P&L. Crypto rows add the live price and 24 h change.
 */
export function PositionsCard({ positions, prices, currency, on, live, dim, assetSlots, dark }: Props) {
  const securities = useSecurities();
  const priceBy = new Map((live ? prices?.assets ?? [] : []).map((p) => [p.asset, p]));
  const rows = positions ? [...positions].filter((p) => toNumber(p.amount) !== 0).sort((a, b) => toNumber(b.value) - toNumber(a.value)) : undefined;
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
              : rows.map((r) => {
                  const live24 = priceBy.get(r.currency);
                  const same = r.currency === currency;
                  // Current price: live crypto price, else value / quantity (display only).
                  const now = live24 ? live24.price : same ? null : String(toNumber(r.value) / toNumber(r.amount));
                  const negative = sign(r.amount) < 0;
                  const sec = securities.get(r.currency);
                  const { title, sub } = assetTitles(r, sec);
                  return (
                    <tr key={positionKey(r)} className="border-b border-line transition-colors last:border-0 hover:bg-surface-2/40">
                      <td className="py-3 pl-6 pr-4">
                        <div className="flex items-center gap-3">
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
                        {now !== null ? (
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
                  );
                })}
          </tbody>
        </table>
      </div>
    </div>
  );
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
