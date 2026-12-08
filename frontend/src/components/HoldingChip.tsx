import type { ReactNode } from 'react';
import { isSecurity, type Currency, type Position } from '../api/types';
import { assetAmount, assetName, money, percent, price, sign } from '../lib/format';
import { HoverTip, TipRows } from './ui/HoverTip';
import { cn } from './ui/cn';

export function pnlClass(v: string | null | undefined): string {
  const s = sign(v);
  return s > 0 ? 'text-up' : s < 0 ? 'text-down' : 'text-muted';
}

/**
 * Quantity of one asset with its unrealised P&L %. Hover/focus shows value,
 * average purchase price and P&L in the report currency.
 * A security shows its name; a negative fiat amount (margin) is red.
 */
export function HoldingChip({ h, currency }: { h: Position; currency: Currency }) {
  const same = h.currency === currency;
  const security = isSecurity(h.currency);
  const negative = sign(h.amount) < 0;
  const chip = (
    <span className="inline-flex h-6 max-w-[260px] items-center gap-1.5 rounded-md bg-surface-2 px-2 text-xs text-muted ring-1 ring-inset ring-line transition-colors group-hover/tip:text-fg">
      {security && (
        <span className="truncate font-medium text-fg/80" title={assetName(h.currency, h.name)}>
          {assetName(h.currency, h.name)}
        </span>
      )}
      <span className={cn('num whitespace-nowrap', negative && 'text-down')}>{assetAmount(h.amount, h.currency)}</span>
      {!same && !negative && h.pnl_rate !== null && <span className={cn('num text-[11px]', pnlClass(h.pnl))}>{percent(h.pnl_rate)}</span>}
    </span>
  );
  if (same && !negative) return chip;
  // Margin (negative fiat): purchase price and profit make no sense, show only the debt.
  const rows: [ReactNode, ReactNode][] = negative
    ? [
        ['Маржа', 'долг брокеру'],
        ['Стоимость', money(h.value, currency)],
      ]
    : [
        ...(security ? [['ISIN', h.currency] as [ReactNode, ReactNode]] : []),
        ['Стоимость', money(h.value, currency)],
        ['Средняя цена', h.avg_price !== null ? price(h.avg_price, currency) : '—'],
        ['Вложено', money(h.cost, currency)],
        [
          'Прибыль',
          <span key="p" className={pnlClass(h.pnl)}>
            {money(h.pnl, currency, { signed: true })}
            {h.pnl_rate !== null && ` · ${percent(h.pnl_rate)}`}
          </span>,
        ],
      ];
  return (
    <HoverTip tip={<TipRows rows={rows} />}>{chip}</HoverTip>
  );
}
