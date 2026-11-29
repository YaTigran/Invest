import type { Currency, Position } from '../api/types';
import { assetAmount, money, percent, price, sign } from '../lib/format';
import { HoverTip, TipRows } from './ui/HoverTip';
import { cn } from './ui/cn';

export function pnlClass(v: string | null | undefined): string {
  const s = sign(v);
  return s > 0 ? 'text-up' : s < 0 ? 'text-down' : 'text-muted';
}

/**
 * Quantity of one asset with its unrealised P&L %. Hover/focus shows value,
 * average purchase price and P&L in the report currency.
 */
export function HoldingChip({ h, currency }: { h: Position; currency: Currency }) {
  const same = h.currency === currency;
  const chip = (
    <span className="inline-flex h-6 items-center gap-1.5 rounded-md bg-surface-2 px-2 text-xs text-muted ring-1 ring-inset ring-line transition-colors group-hover/tip:text-fg">
      <span className="num">{assetAmount(h.amount, h.currency)}</span>
      {!same && h.pnl_rate !== null && <span className={cn('num text-[11px]', pnlClass(h.pnl))}>{percent(h.pnl_rate)}</span>}
    </span>
  );
  if (same) return chip;
  return (
    <HoverTip
      tip={
        <TipRows
          rows={[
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
          ]}
        />
      }
    >
      {chip}
    </HoverTip>
  );
}
