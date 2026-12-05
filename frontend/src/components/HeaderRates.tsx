import { ArrowDownRight, ArrowUpRight } from 'lucide-react';
import { api } from '../api/client';
import type { CbrRate } from '../api/types';
import { HEADER_CODES, perNominal, rateNum, rateSymbol } from '../lib/cbr';
import { dateLong } from '../lib/dates';
import { percent, sign } from '../lib/format';
import { useApi } from '../lib/useApi';
import { HoverTip, TipRows } from './ui/HoverTip';
import { Skeleton } from './ui/Skeleton';
import { cn } from './ui/cn';

const POLL_MS = 60_000;

/** Change vs the previous CBR rate: arrow icon + number (colour is never the only cue). */
export function RateChange({ r, digits = 2, className }: { r: CbrRate; digits?: number; className?: string }) {
  if (r.change === null) return null;
  const s = sign(r.change);
  const Icon = s > 0 ? ArrowUpRight : ArrowDownRight;
  return (
    <span className={cn('num inline-flex items-center gap-0.5', s > 0 ? 'text-up' : s < 0 ? 'text-down' : 'text-subtle', className)}>
      {s !== 0 && <Icon className="h-3 w-3 shrink-0" strokeWidth={2.5} aria-hidden />}
      <span className="sr-only">{s > 0 ? 'рост' : s < 0 ? 'снижение' : 'без изменений'}</span>
      {rateNum(r.change.replace('-', ''), digits)}
    </span>
  );
}

/** Compact CBR rates of USD and EUR for the top bar. Click opens the «Курсы валют» tab. */
export function HeaderRates({ onOpen }: { onOpen: () => void }) {
  // No error toast here: the header must stay quiet if the backend is down.
  const q = useApi((s) => api.cbrLatest(s), [], { pollMs: POLL_MS });
  const rates = HEADER_CODES.map((c) => q.data?.rates.find((r) => r.code === c)).filter((r): r is CbrRate => !!r);

  if (!q.data) {
    if (q.error) return null;
    return (
      <div className="flex items-center gap-3">
        <Skeleton className="h-4 w-20" />
        <Skeleton className="h-4 w-20" />
      </div>
    );
  }

  return (
    <div className="flex items-center gap-1" aria-label="Курсы ЦБ РФ">
      {rates.map((r) => (
        <HoverTip
          key={r.code}
          side="bottom"
          align="center"
          focusable={false}
          tip={
            <span className="block">
              <span className="mb-1.5 block text-fg">Курс ЦБ РФ на {dateLong(r.date)}, изменение к прошлому курсу</span>
              <TipRows
                rows={[
                  [`${r.name}, ${perNominal(r.code, r.nominal)}`, `${rateNum(r.rate)} ₽`],
                  ...(r.prev_rate !== null ? ([['Прошлый курс', `${rateNum(r.prev_rate)} ₽`]] as [string, string][]) : []),
                  ...(r.change !== null
                    ? ([['Изменение', `${rateNum(r.change, 4, true)} ₽ · ${percent(r.change_rate)}`]] as [string, string][])
                    : []),
                ]}
              />
            </span>
          }
        >
          <button
            onClick={onOpen}
            className="focus-ring flex h-8 items-center gap-1.5 rounded-md px-2 text-[13px] transition-colors hover:bg-surface-2"
          >
            <span className="text-subtle">{rateSymbol(r.code)}</span>
            <span className="num font-medium text-fg">{rateNum(r.rate, 2)}</span>
            <RateChange r={r} className="text-[11px]" />
          </button>
        </HoverTip>
      ))}
    </div>
  );
}
