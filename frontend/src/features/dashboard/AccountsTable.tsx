import { CURRENCIES, type Currency, type ReturnData, type Returns, type Summary } from '../../api/types';
import { HoldingChip } from '../../components/HoldingChip';
import { AccountAvatar } from '../../components/KindBadge';
import { Delta } from '../../components/Delta';
import { LiveDot } from '../../components/LiveBadge';
import { HoverTip, TipRows } from '../../components/ui/HoverTip';
import { Skeleton } from '../../components/ui/Skeleton';
import { cn } from '../../components/ui/cn';
import { seriesColors } from '../../lib/colors';
import { CURRENCY_SYMBOL, KIND_LABEL, money, percent, toNumber } from '../../lib/format';

interface Props {
  summary: Summary | undefined;
  returns: Returns | undefined;
  loading: boolean;
  currency: Currency;
  slots: Record<string, number>;
  dark: boolean;
  /** Period ends today: crypto rows get a live dot. */
  live?: boolean;
}

const th = 'px-4 py-2.5 text-xs font-medium text-muted';

/** Return % in one currency; profit and values on hover. */
function ReturnCell({ r, cur, selected, last }: { r: ReturnData | undefined; cur: Currency; selected: boolean; last: boolean }) {
  return (
    <td className={cn('px-3 py-3 text-right', selected && 'bg-accent/[0.06]', last && 'pr-6')}>
      {r ? (
        <HoverTip
          align="end"
          tip={
            <TipRows
              rows={[
                ['Доход', <span key="p" className={toNumber(r.profit) > 0 ? 'text-up' : toNumber(r.profit) < 0 ? 'text-down' : ''}>{money(r.profit, cur, { signed: true })}</span>],
                ['Было', money(r.start_value, cur)],
                ['Стало', money(r.end_value, cur)],
                ['Чистый поток', money(r.net_flows, cur, { signed: true })],
              ]}
            />
          }
        >
          <Delta value={r.rate} text={percent(r.rate)} className={cn(selected && 'font-semibold')} />
        </HoverTip>
      ) : (
        <span className="text-subtle">—</span>
      )}
    </td>
  );
}

export function AccountsTable({ summary, returns, loading, currency, slots, dark, live }: Props) {
  const palette = seriesColors(dark);
  // Shares are of positive values: an account in debt (margin) has no share.
  const total = summary ? summary.accounts.reduce((sum, a) => sum + Math.max(0, toNumber(a.value)), 0) : 0;
  const retById = new Map((returns?.accounts ?? []).map((r) => [r.id, r]));

  return (
    <div className={cn('card overflow-hidden shadow-card transition-opacity duration-200', loading && summary && 'opacity-60')}>
      <div className="flex items-center justify-between px-6 py-4">
        <div>
          <h2 className="text-[15px] font-semibold tracking-tight">Счета</h2>
          <p className="mt-0.5 text-[13px] text-muted">
            Доходность за период сразу в трёх валютах; наведите на число — доход и стоимость. На позицию — средняя цена и прибыль.
          </p>
        </div>
      </div>
      {/* Широкая таблица прокручивается по горизонтали, а не обрезается краем карточки */}
      <div className="overflow-x-auto">
        <table className="w-full">
          <thead className="border-y border-line bg-surface-2/50">
            <tr>
              <th className={cn(th, 'pl-6 text-left')} rowSpan={2}>
                Счёт
              </th>
              <th className={cn(th, 'text-left')} rowSpan={2}>
                Состав
              </th>
              <th className={cn(th, 'w-[130px] text-left')} rowSpan={2}>
                Доля
              </th>
              <th className={cn(th, 'text-right')} rowSpan={2}>
                Стоимость
              </th>
              <th className={cn(th, 'border-l border-line pb-0 pr-6 text-center')} colSpan={3}>
                Доходность
              </th>
            </tr>
            <tr>
              {CURRENCIES.map((c, i) => (
                <th
                  key={c}
                  className={cn(
                    th,
                    'w-[92px] pt-1 text-right',
                    i === 0 && 'border-l border-line',
                    i === 2 && 'pr-6',
                    c === currency ? 'bg-accent/[0.06] text-fg' : '',
                  )}
                >
                  {CURRENCY_SYMBOL[c]} {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="text-[13px]">
            {!summary
              ? [0, 1, 2].map((i) => (
                  <tr key={i} className="border-b border-line last:border-0">
                    {Array.from({ length: 7 }, (_, j) => (
                      <td key={j} className={cn('px-4 py-4', j === 0 && 'pl-6')}>
                        <Skeleton className="h-4" />
                      </td>
                    ))}
                  </tr>
                ))
              : summary.accounts.map((a) => {
                  const r = retById.get(a.id);
                  const negative = toNumber(a.value) < 0;
                  const share = total > 0 && !negative ? toNumber(a.value) / total : 0;
                  const slot = slots[a.id];
                  const color = slot !== undefined && slot >= 0 ? palette[slot] : undefined;
                  return (
                    <tr key={a.id} className="group border-b border-line transition-colors last:border-0 hover:bg-surface-2/40">
                      <td className="py-3 pl-6 pr-4">
                        <div className="flex items-center gap-3">
                          <AccountAvatar kind={a.kind} color={color} />
                          <div>
                            <div className="flex items-center gap-2">
                              <span className="whitespace-nowrap font-medium">{a.name}</span>
                              {live && a.kind === 'crypto' && (
                                <span title="Стоимость по живым ценам, обновляется раз в минуту">
                                  <LiveDot />
                                </span>
                              )}
                            </div>
                            <div className="text-xs text-subtle">{KIND_LABEL[a.kind]}</div>
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap gap-1.5">
                          {a.holdings.length === 0 && <span className="text-subtle">—</span>}
                          {a.holdings.map((h) => (
                            <HoldingChip key={h.currency} h={h} currency={currency} />
                          ))}
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-2.5">
                          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-3">
                            <div
                              className="h-full rounded-full transition-[width] duration-500"
                              style={{ width: `${Math.max(0, Math.min(100, share * 100))}%`, backgroundColor: color ?? palette[0] }}
                            />
                          </div>
                          <span className="num w-12 text-right text-xs text-muted">{negative ? '—' : percent(String(share), { signed: false })}</span>
                        </div>
                      </td>
                      <td className={cn('num whitespace-nowrap px-4 py-3 text-right font-medium', negative && 'text-down')}>{money(a.value, currency)}</td>
                      {CURRENCIES.map((c, i) => (
                        <ReturnCell key={c} r={r?.by_currency?.[c]} cur={c} selected={c === currency} last={i === 2} />
                      ))}
                    </tr>
                  );
                })}
          </tbody>
          {summary && summary.accounts.length > 1 && (
            <tfoot className="border-t border-line bg-surface-2/30 text-[13px]">
              <tr>
                <td className="py-3 pl-6 pr-4 font-medium" colSpan={3}>
                  Итого
                </td>
                <td className="num whitespace-nowrap px-4 py-3 text-right font-semibold">{money(summary.total, currency)}</td>
                {CURRENCIES.map((c, i) => (
                  <ReturnCell key={c} r={returns?.portfolio.by_currency?.[c]} cur={c} selected={c === currency} last={i === 2} />
                ))}
              </tr>
            </tfoot>
          )}
        </table>
      </div>
    </div>
  );
}
