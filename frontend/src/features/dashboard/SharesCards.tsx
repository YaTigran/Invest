import type { Currency, Summary } from '../../api/types';
import { Skeleton } from '../../components/ui/Skeleton';
import { cn } from '../../components/ui/cn';
import { slotColor } from '../../lib/colors';
import { money, percent, toNumber } from '../../lib/format';
import { assetTitles } from './PositionsCard';

/** Parts past this count fold into «Другие» (dataviz: <= 6 parts in a segmented bar). */
const MAX_PARTS = 6;

export interface Part {
  key: string;
  name: string;
  hint?: string;
  value: number;
  color: string;
}

/** Negative parts (margin debt): they are not shares, the card lists them below. */
function negatives(parts: Part[]): Part[] {
  return parts.filter((p) => p.value < 0).sort((a, b) => a.value - b.value);
}

/** Sort by value, drop empty and negative parts, fold the tail into «Другие». */
export function foldParts(parts: Part[], dark: boolean): Part[] {
  const sorted = parts.filter((p) => p.value > 0).sort((a, b) => b.value - a.value);
  if (sorted.length <= MAX_PARTS) return sorted;
  const head = sorted.slice(0, MAX_PARTS - 1);
  const tail = sorted.slice(MAX_PARTS - 1);
  return [
    ...head,
    {
      key: '__other',
      name: 'Другие',
      hint: tail.map((p) => p.name).join(', '),
      value: tail.reduce((s, p) => s + p.value, 0),
      color: slotColor(-1, dark),
    },
  ];
}

interface Props {
  summary: Summary | undefined;
  currency: Currency;
  accountSlots: Record<string, number>;
  assetSlots: Record<string, number>;
  dark: boolean;
  dim: boolean;
}

/** Two cards side by side: shares of accounts and shares of assets in the portfolio. */
export function SharesCards({ summary, currency, accountSlots, assetSlots, dark, dim }: Props) {
  const accountParts: Part[] | undefined = summary?.accounts.map((a) => ({
    key: a.id,
    name: a.name,
    value: toNumber(a.value),
    color: slotColor(accountSlots[a.id], dark),
  }));
  const assetParts: Part[] | undefined = summary?.positions.map((p) => {
    const { title, sub } = assetTitles(p);
    return { key: p.currency, name: title, hint: sub, value: toNumber(p.value), color: slotColor(assetSlots[p.currency], dark) };
  });

  return (
    <div className={cn('grid grid-cols-2 gap-4 transition-opacity duration-200', dim && 'opacity-60')}>
      <SharesCard
        title="Доли счетов"
        parts={accountParts && foldParts(accountParts, dark)}
        debts={accountParts && negatives(accountParts)}
        currency={currency}
      />
      <SharesCard
        title="Доли активов"
        parts={assetParts && foldParts(assetParts, dark)}
        debts={assetParts && negatives(assetParts)}
        currency={currency}
      />
    </div>
  );
}

function SharesCard({ title, parts, debts, currency }: { title: string; parts: Part[] | undefined; debts?: Part[]; currency: Currency }) {
  const total = parts?.reduce((s, p) => s + p.value, 0) ?? 0;
  return (
    <div className="card p-6 shadow-card">
      <h2 className="text-[15px] font-semibold tracking-tight">{title}</h2>
      <p className="mt-0.5 text-[13px] text-muted">
        {debts && debts.length > 0 ? 'Доля в стоимости активов без учёта долга' : 'Доля в стоимости портфеля'}, в {currency}
      </p>
      {!parts ? (
        <div className="mt-5 space-y-3">
          <Skeleton className="h-2 w-full" />
          <Skeleton className="h-4 w-2/3" />
          <Skeleton className="h-4 w-1/2" />
        </div>
      ) : parts.length === 0 || total <= 0 ? (
        <p className="mt-5 text-[13px] text-subtle">Нет данных</p>
      ) : (
        <>
          <ShareBar parts={parts} total={total} currency={currency} />
          <ul className="mt-4 space-y-2.5">
            {parts.map((p) => (
              <li key={p.key} className="grid grid-cols-[10px_minmax(0,1fr)_auto_56px] items-center gap-x-3 text-[13px]">
                <span className="h-2.5 w-2.5 rounded-[3px]" style={{ backgroundColor: p.color }} aria-hidden />
                <span className="truncate" title={p.hint}>
                  <span className="font-medium">{p.name}</span>
                  {p.hint && p.key !== '__other' && <span className="ml-1.5 text-xs text-subtle">{p.hint}</span>}
                </span>
                <span className="num text-muted">{money(p.value, currency)}</span>
                <span className="num text-right font-medium">{percent(String(p.value / total), { signed: false })}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {parts && debts && debts.length > 0 && (
        <div className="mt-4 border-t border-line pt-3">
          <p className="text-xs text-subtle">Долг брокеру (маржа) — не входит в доли:</p>
          <ul className="mt-2 space-y-1.5">
            {debts.map((p) => (
              <li key={p.key} className="grid grid-cols-[10px_minmax(0,1fr)_auto_56px] items-center gap-x-3 text-[13px]">
                <span aria-hidden />
                <span className="truncate" title={p.hint}>
                  <span className="font-medium">{p.name}</span>
                  {p.hint && <span className="ml-1.5 text-xs text-subtle">{p.hint}</span>}
                </span>
                <span className="num text-down">{money(p.value, currency)}</span>
                <span aria-hidden />
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/**
 * Thin segmented bar (8px, rounded ends, 2px surface gap between parts, no text):
 * the list below carries the names and figures. Hover / focus shows a part.
 */
function ShareBar({ parts, total, currency }: { parts: Part[]; total: number; currency: Currency }) {
  const label = parts.map((p) => `${p.name}: ${percent(String(p.value / total), { signed: false })}`).join(', ');
  return (
    <div role="img" aria-label={label} className="mt-5 flex h-2 w-full gap-[2px]">
      {parts.map((p, i) => (
        <span
          key={p.key}
          tabIndex={0}
          className={cn(
            'focus-ring group/seg relative h-full min-w-[2px]',
            i === 0 && 'rounded-l-full',
            i === parts.length - 1 && 'rounded-r-full',
          )}
          style={{ flexGrow: p.value, flexBasis: 0, backgroundColor: p.color }}
        >
          <span
            role="tooltip"
            className="pointer-events-none absolute bottom-full left-1/2 z-30 mb-2 -translate-x-1/2 translate-y-1 whitespace-nowrap rounded-lg border border-line bg-surface px-3 py-2 text-xs text-muted opacity-0 shadow-pop transition-all duration-150 group-hover/seg:translate-y-0 group-hover/seg:opacity-100 group-focus/seg:translate-y-0 group-focus/seg:opacity-100"
          >
            <span className="font-medium text-fg">{p.name}</span>
            {p.key === '__other' && p.hint ? <span className="ml-1">({p.hint})</span> : null}
            <span className="num ml-2 text-fg">{percent(String(p.value / total), { signed: false })}</span>
            <span className="num ml-2">{money(p.value, currency)}</span>
          </span>
        </span>
      ))}
    </div>
  );
}
