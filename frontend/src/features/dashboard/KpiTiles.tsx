import type { ReactNode } from 'react';
import { ArrowLeftRight, Percent, TrendingUp, Wallet } from 'lucide-react';
import { CURRENCIES, type Currency, type ReturnData, type Summary, type ByCurrency } from '../../api/types';
import { Delta } from '../../components/Delta';
import { Skeleton } from '../../components/ui/Skeleton';
import { cn } from '../../components/ui/cn';
import { dateLong, dateShort } from '../../lib/dates';
import { money, moneyParts, percent, plural, sign } from '../../lib/format';

interface Props {
  currency: Currency;
  summary: Summary | undefined;
  summaryLoading: boolean;
  ret: (ReturnData & { by_currency?: ByCurrency }) | undefined;
  retLoading: boolean;
  range: { start: string; end: string };
}

export function Tile({
  label,
  icon,
  children,
  foot,
  className,
  dim,
}: {
  label: string;
  icon: ReactNode;
  children: ReactNode;
  foot?: ReactNode;
  className?: string;
  dim?: boolean;
}) {
  return (
    <div className={cn('card flex flex-col p-5 shadow-card transition-opacity duration-200', dim && 'opacity-60', className)}>
      <div className="flex items-center gap-2 text-[13px] text-muted">
        <span className="text-subtle">{icon}</span>
        {label}
      </div>
      <div className="mt-3 flex-1">{children}</div>
      {foot && <div className="mt-3 text-xs text-subtle">{foot}</div>}
    </div>
  );
}

export function KpiTiles({ currency, summary, summaryLoading, ret, retLoading, range }: Props) {
  const total = summary ? moneyParts(summary.total, currency) : null;
  const n = summary?.accounts.length ?? 0;

  return (
    <div className="grid grid-cols-[minmax(0,1.4fr)_repeat(3,minmax(0,1fr))] gap-4">
      {/* Hero figure: the one number the dashboard leads with. */}
      <div
        className={cn(
          'card relative overflow-hidden p-6 shadow-card transition-opacity duration-200',
          summaryLoading && summary && 'opacity-60',
        )}
      >
        <div className="pointer-events-none absolute -right-20 -top-20 h-56 w-56 rounded-full bg-accent/10 blur-3xl" />
        <div className="flex items-center gap-2 text-[13px] text-muted">
          <Wallet className="h-4 w-4 text-subtle" />
          Стоимость портфеля
        </div>
        {total ? (
          <div className="mt-4 flex items-baseline tracking-tight">
            <span className="text-[40px] font-semibold leading-none">{total.main}</span>
            <span className="text-2xl font-medium text-muted">{total.frac}</span>
            <span className="ml-2 text-2xl font-medium text-muted">{total.symbol}</span>
          </div>
        ) : (
          <Skeleton className="mt-4 h-11 w-64" />
        )}
        <div className="mt-4 flex items-center gap-3 whitespace-nowrap text-xs text-subtle">
          {summary ? (
            <>
              <span>на {dateLong(summary.on)}</span>
              <span className="h-1 w-1 rounded-full bg-line-strong" />
              <span>
                {n} {plural(n, 'счёт', 'счёта', 'счетов')}
              </span>
            </>
          ) : (
            <Skeleton className="h-3.5 w-48" />
          )}
        </div>
      </div>

      <Tile
        label="Доход за период"
        icon={<TrendingUp className="h-4 w-4" />}
        dim={retLoading && !!ret}
        foot={
          ret ? (
            <span className="num">
              {money(ret.start_value, currency)} → {money(ret.end_value, currency)}
            </span>
          ) : (
            <Skeleton className="h-3.5 w-40" />
          )
        }
      >
        {ret ? (
          <div className={cn('text-2xl font-semibold tracking-tight', sign(ret.profit) > 0 ? 'text-up' : sign(ret.profit) < 0 ? 'text-down' : '')}>
            {money(ret.profit, currency, { signed: true })}
          </div>
        ) : (
          <Skeleton className="h-8 w-36" />
        )}
      </Tile>

      <Tile
        label="Доходность"
        icon={<Percent className="h-4 w-4" />}
        dim={retLoading && !!ret}
        foot={
          ret ? (
            ret.by_currency ? (
              <div className="flex flex-wrap gap-x-3 gap-y-1" title="Доходность за тот же период в каждой валюте">
                {CURRENCIES.filter((c) => c !== currency).map((c) => {
                  const r = ret.by_currency?.[c];
                  return (
                    <span key={c} className="inline-flex items-center gap-1">
                      <span className="text-subtle">в {c}</span>
                      <Delta value={r?.rate ?? null} text={percent(r?.rate)} icon={false} className="font-medium" />
                    </span>
                  );
                })}
              </div>
            ) : ret.rate === null ? (
              'Недостаточно данных для расчёта'
            ) : (
              <span>
                {dateShort(range.start)} — {dateShort(range.end)}
              </span>
            )
          ) : (
            <Skeleton className="h-3.5 w-32" />
          )
        }
      >
        {ret ? (
          <span title="Доходность на вложенные деньги с учётом времени: доход делится на средний капитал за период (сумма × время в работе). Пополнения и выводы не считаются доходом.">

            <Delta value={ret.rate} text={percent(ret.rate)} className="text-2xl font-semibold tracking-tight [&>svg]:h-6 [&>svg]:w-6" />
          </span>
        ) : (
          <Skeleton className="h-8 w-28" />
        )}
      </Tile>

      <Tile
        label="Чистый поток"
        icon={<ArrowLeftRight className="h-4 w-4" />}
        dim={retLoading && !!ret}
        foot="Пополнения минус выводы"
      >
        {ret ? (
          <div className="text-2xl font-semibold tracking-tight">{money(ret.net_flows, currency, { signed: true })}</div>
        ) : (
          <Skeleton className="h-8 w-36" />
        )}
      </Tile>
    </div>
  );
}
