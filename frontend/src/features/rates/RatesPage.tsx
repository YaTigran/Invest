import { useCallback, useMemo, useState } from 'react';
import { CartesianGrid, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipProps } from 'recharts';
import { BarChart3, Table2 } from 'lucide-react';
import { api } from '../../api/client';
import type { CbrHistory, CbrRate } from '../../api/types';
import { RateChange } from '../../components/HeaderRates';
import { Segmented } from '../../components/ui/Segmented';
import { Skeleton } from '../../components/ui/Skeleton';
import { useToast } from '../../components/ui/Toast';
import { cn } from '../../components/ui/cn';
import { useApp } from '../../lib/app';
import { perNominal, RATE_CODES, rateNum, rateSymbol } from '../../lib/cbr';
import { seriesColors } from '../../lib/colors';
import { addMonths, dateAxis, dateLong, dateShort, daysBetween, parseISO, todayISO, toISO } from '../../lib/dates';
import { percent, sign } from '../../lib/format';
import { readLS, writeLS } from '../../lib/storage';
import { useApi } from '../../lib/useApi';

type Code = (typeof RATE_CODES)[number];
type Preset = '1m' | '3m' | '6m' | '1y' | '3y' | '5y';
type Mode = 'rate' | 'compare';
type View = 'chart' | 'table';

const PRESETS: { value: Preset; label: string; months: number }[] = [
  { value: '1m', label: '1М', months: 1 },
  { value: '3m', label: '3М', months: 3 },
  { value: '6m', label: '6М', months: 6 },
  { value: '1y', label: '1Г', months: 12 },
  { value: '3y', label: '3Г', months: 36 },
  { value: '5y', label: '5Г', months: 60 },
];

/** Colour follows the currency: fixed categorical slot per code (validated palette, first three slots). */
const SLOT: Record<Code, number> = { USD: 0, EUR: 1, AMD: 2 };
const POLL_MS = 60_000;

interface Row {
  date: string;
  t: number;
  USD?: number;
  EUR?: number;
  AMD?: number;
  // Indexed to the period start, in percent.
  iUSD?: number;
  iEUR?: number;
  iAMD?: number;
}

function buildRows(h: CbrHistory, end: string): Row[] {
  const rows: Row[] = h.points.map((p) => {
    const r: Row = { date: p.date, t: parseISO(p.date).getTime() };
    for (const c of RATE_CODES) if (p.rates[c] !== undefined) r[c] = parseFloat(p.rates[c]);
    return r;
  });
  // The last rate stays in effect until the end of the period.
  const last = rows[rows.length - 1];
  if (last && last.date < end) rows.push({ ...last, date: end, t: parseISO(end).getTime() });
  const first = rows[0];
  if (first)
    for (const r of rows)
      for (const c of RATE_CODES) {
        const v0 = first[c];
        const v = r[c];
        if (v0 !== undefined && v !== undefined && v0 !== 0) r[`i${c}`] = (v / v0 - 1) * 100;
      }
  return rows;
}

function timeTicks(rows: Row[], n = 6): number[] {
  if (rows.length < 2) return rows.map((r) => r.t);
  const a = rows[0].t;
  const b = rows[rows.length - 1].t;
  return Array.from({ length: n }, (_, i) => Math.round(a + ((b - a) * i) / (n - 1)));
}

/** Round axis: a "nice" step (1, 2, 2.5, 5 × 10^k) and ticks that cover [lo, hi]. */
function niceAxis(lo: number, hi: number, count = 5): { domain: [number, number]; ticks: number[]; decimals: number } {
  const span = hi - lo || Math.abs(hi) || 1;
  const raw = span / count;
  const p10 = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * p10).find((s) => s >= raw) ?? 10 * p10;
  const a = Math.floor(lo / step) * step;
  const b = Math.ceil(hi / step) * step;
  const ticks: number[] = [];
  for (let v = a; v <= b + step / 2; v += step) ticks.push(Number(v.toFixed(10)));
  const decimals = Math.max(0, -Math.floor(Math.log10(step) + 1e-9) + (step / p10 === 2.5 ? 1 : 0));
  return { domain: [a, b], ticks, decimals };
}

const pct = (v: number, digits = 2) =>
  new Intl.NumberFormat('ru-RU', { minimumFractionDigits: digits, maximumFractionDigits: digits, signDisplay: 'exceptZero' }).format(v) + ' %';

export function RatesPage() {
  const { theme, meta } = useApp();
  const toast = useToast();
  const dark = theme === 'dark';
  const palette = seriesColors(dark);
  const color = (c: Code) => palette[SLOT[c]];
  const animate = !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const ink = dark
    ? { grid: '#242428', axis: '#34343a', tick: '#a1a1aa', surface: '#111113', cursor: '#52525b', zero: '#52525b' }
    : { grid: '#ececf0', axis: '#d4d4da', tick: '#6b6b73', surface: '#ffffff', cursor: '#a1a1aa', zero: '#a1a1aa' };

  const [code, setCodeState] = useState<Code>(() => {
    const v = readLS('invest.rates.code');
    return (RATE_CODES as readonly string[]).includes(v ?? '') ? (v as Code) : 'USD';
  });
  const [preset, setPresetState] = useState<Preset>(() => {
    const v = readLS('invest.rates.period');
    return PRESETS.some((p) => p.value === v) ? (v as Preset) : '1y';
  });
  const [mode, setMode] = useState<Mode>('rate');
  const [view, setView] = useState<View>('chart');
  const setCode = (c: Code) => {
    setCodeState(c);
    writeLS('invest.rates.code', c);
  };
  const setPreset = (p: Preset) => {
    setPresetState(p);
    writeLS('invest.rates.period', p);
  };

  const onError = useCallback((e: Error) => toast.error(e.message), [toast]);
  const latestQ = useApi((s) => api.cbrLatest(s), [], { onError, pollMs: POLL_MS });
  const today = latestQ.data?.today ?? meta?.today ?? todayISO();
  const months = PRESETS.find((p) => p.value === preset)!.months;
  const start = addMonths(today, -months);
  const histQ = useApi((s) => api.cbrHistory([...RATE_CODES], start, today, s), [start, today], { onError });

  const rows = useMemo(() => (histQ.data ? buildRows(histQ.data, histQ.data.end) : undefined), [histQ.data]);
  const latestBy = new Map((latestQ.data?.rates ?? []).map((r) => [r.code, r]));
  const selected = latestBy.get(code);
  const nominal = selected?.nominal ?? histQ.data?.currencies.find((c) => c.code === code)?.nominal ?? 1;
  const name = selected?.name ?? histQ.data?.currencies.find((c) => c.code === code)?.name ?? code;

  // Period stats for the selected currency.
  const stats = useMemo(() => {
    if (!rows || rows.length === 0) return null;
    const vals = rows.filter((r) => r[code] !== undefined);
    if (!vals.length) return null;
    let min = vals[0];
    let max = vals[0];
    for (const r of vals) {
      if (r[code]! < min[code]!) min = r;
      if (r[code]! > max[code]!) max = r;
    }
    const first = vals[0][code]!;
    const last = vals[vals.length - 1][code]!;
    return { min, max, first, last, change: first ? (last / first - 1) * 100 : 0 };
  }, [rows, code]);

  const span = rows && rows.length > 1 ? daysBetween(rows[0].date, rows[rows.length - 1].date) : 0;
  const yAxis = useMemo(() => {
    if (!rows || !rows.length) return null;
    const keys = mode === 'rate' ? [code] : RATE_CODES.map((c) => `i${c}`);
    let lo = Infinity;
    let hi = -Infinity;
    for (const r of rows)
      for (const k of keys) {
        const v = r[k as keyof Row] as number | undefined;
        if (v === undefined) continue;
        lo = Math.min(lo, v);
        hi = Math.max(hi, v);
      }
    if (!Number.isFinite(lo)) return null;
    if (mode === 'compare') {
      lo = Math.min(lo, 0);
      hi = Math.max(hi, 0);
    }
    // Room for the min/max labels, then round to clean ticks.
    const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.01 || 1;
    return niceAxis(lo - pad, hi + pad);
  }, [rows, mode, code]);

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Курсы валют</h1>
          <p className="mt-1 text-[13px] text-muted">Официальные курсы ЦБ РФ к рублю. Нажмите на карточку, чтобы построить график.</p>
        </div>
      </div>

      <div className="grid grid-cols-3 gap-4">
        {RATE_CODES.map((c) => (
          <RateCard
            key={c}
            code={c}
            rate={latestBy.get(c)}
            loading={!latestQ.data && !latestQ.error}
            selected={c === code && mode === 'rate'}
            color={color(c)}
            spark={rows?.map((r) => r[c]).filter((v): v is number => v !== undefined)}
            onClick={() => {
              setCode(c);
              setMode('rate');
            }}
          />
        ))}
      </div>

      <div className="card shadow-card">
        <div className="flex items-start justify-between gap-4 px-6 pt-5">
          <div>
            <h2 className="text-[15px] font-semibold tracking-tight">{mode === 'rate' ? `Курс ${code} к рублю` : 'Сравнение валют'}</h2>
            <p className="mt-0.5 text-[13px] text-muted">
              {mode === 'rate' ? `${name} · ЦБ РФ, ₽ ${perNominal(code, nominal)}` : 'Изменение курса к рублю с начала периода, %'}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Segmented<Preset> ariaLabel="Период" value={preset} onChange={setPreset} options={PRESETS.map(({ value, label }) => ({ value, label }))} />
            <Segmented<Mode>
              ariaLabel="Вид графика"
              value={mode}
              onChange={setMode}
              options={[
                { value: 'rate', label: 'Курс' },
                { value: 'compare', label: 'Сравнить, %' },
              ]}
            />
            <Segmented<View>
              ariaLabel="Вид"
              value={view}
              onChange={setView}
              options={[
                { value: 'chart', label: <BarChart3 className="h-4 w-4" />, title: 'График' },
                { value: 'table', label: <Table2 className="h-4 w-4" />, title: 'Таблица' },
              ]}
            />
          </div>
        </div>

        {mode === 'compare' && view === 'chart' && rows && (
          <div className="flex flex-wrap gap-x-5 gap-y-1.5 px-6 pt-4">
            {RATE_CODES.map((c) => {
              const last = rows[rows.length - 1]?.[`i${c}` as keyof Row] as number | undefined;
              return (
                <div key={c} className="flex items-center gap-2 text-[13px]">
                  <span className="h-[2px] w-3.5 rounded-full" style={{ backgroundColor: color(c) }} />
                  <span className="text-muted">{c}</span>
                  {last !== undefined && <span className="num font-medium text-fg">{pct(last)}</span>}
                </div>
              );
            })}
          </div>
        )}

        <div className={cn('relative px-2 pb-2 pt-4 transition-opacity duration-200', histQ.loading && rows && 'opacity-50')}>
          {!rows ? (
            <div className="h-[340px] px-4">
              <Skeleton className="h-full w-full rounded-xl" />
            </div>
          ) : rows.length === 0 ? (
            <div className="flex h-[340px] items-center justify-center text-[13px] text-muted">Нет данных за период</div>
          ) : view === 'table' ? (
            <RatesTable history={histQ.data!} />
          ) : (
            <div className="h-[340px]">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={rows} margin={{ top: 22, right: 20, bottom: 0, left: 8 }}>
                  <CartesianGrid vertical={false} stroke={ink.grid} strokeWidth={1} />
                  <XAxis
                    dataKey="t"
                    type="number"
                    scale="time"
                    domain={['dataMin', 'dataMax']}
                    ticks={timeTicks(rows)}
                    tickFormatter={(t: number) => dateAxis(toISO(new Date(t)), span)}
                    tick={{ fill: ink.tick, fontSize: 12 }}
                    tickLine={false}
                    axisLine={{ stroke: ink.axis }}
                    tickMargin={10}
                    height={32}
                  />
                  <YAxis
                    domain={yAxis?.domain ?? ['auto', 'auto']}
                    ticks={yAxis?.ticks}
                    interval={0}
                    tickFormatter={(v: number) => (mode === 'rate' ? rateNum(v, yAxis?.decimals ?? 2) : pct(v, yAxis?.decimals ?? 0))}
                    tick={{ fill: ink.tick, fontSize: 12, fontVariantNumeric: 'tabular-nums' } as never}
                    tickLine={false}
                    axisLine={false}
                    width={64}
                    tickMargin={8}
                  />
                  <Tooltip
                    cursor={{ stroke: ink.cursor, strokeWidth: 1 }}
                    isAnimationActive={false}
                    content={<RateTooltip mode={mode} code={code} nominal={nominal} colors={RATE_CODES.map((c) => color(c))} />}
                  />
                  {mode === 'compare' && <ReferenceLine y={0} stroke={ink.zero} strokeWidth={1} />}
                  {mode === 'rate' ? (
                    <Line
                      type="stepAfter"
                      dataKey={code}
                      stroke={color(code)}
                      strokeWidth={2}
                      dot={false}
                      activeDot={{ r: 4, strokeWidth: 2, stroke: ink.surface, fill: color(code) }}
                      isAnimationActive={animate}
                      animationDuration={500}
                    />
                  ) : (
                    RATE_CODES.map((c) => (
                      <Line
                        key={c}
                        type="stepAfter"
                        dataKey={`i${c}`}
                        name={c}
                        stroke={color(c)}
                        strokeWidth={2}
                        dot={false}
                        activeDot={{ r: 4, strokeWidth: 2, stroke: ink.surface, fill: color(c) }}
                        isAnimationActive={animate}
                        animationDuration={500}
                      />
                    ))
                  )}
                  {mode === 'rate' && stats && stats.max.t !== stats.min.t && (
                    <>
                      <ReferenceDot
                        x={stats.max.t}
                        y={stats.max[code]}
                        r={4}
                        fill={color(code)}
                        stroke={ink.surface}
                        strokeWidth={2}
                        label={{ value: `макс ${rateNum(stats.max[code]!, 2)}`, position: 'top', fill: ink.tick, fontSize: 11, offset: 8 }}
                      />
                      <ReferenceDot
                        x={stats.min.t}
                        y={stats.min[code]}
                        r={4}
                        fill={color(code)}
                        stroke={ink.surface}
                        strokeWidth={2}
                        label={{ value: `мин ${rateNum(stats.min[code]!, 2)}`, position: 'bottom', fill: ink.tick, fontSize: 11, offset: 8 }}
                      />
                    </>
                  )}
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        {/* Period summary: the min/max/change values are always readable without hover. */}
        {mode === 'rate' && stats && (
          <div className="num flex flex-wrap items-center gap-x-6 gap-y-1 border-t border-line px-6 py-3.5 text-[13px] text-muted">
            <span>
              мин <span className="font-medium text-fg">{rateNum(stats.min[code]!)} ₽</span>{' '}
              <span className="text-subtle">{dateShort(stats.min.date)}</span>
            </span>
            <span>
              макс <span className="font-medium text-fg">{rateNum(stats.max[code]!)} ₽</span>{' '}
              <span className="text-subtle">{dateShort(stats.max.date)}</span>
            </span>
            <span>
              изменение за период{' '}
              <span className={cn('font-medium', stats.change > 0 ? 'text-up' : stats.change < 0 ? 'text-down' : 'text-fg')}>
                {stats.change > 0 ? '▲ ' : stats.change < 0 ? '▼ ' : ''}
                {pct(stats.change)}
              </span>{' '}
              <span className="text-subtle">
                ({rateNum(stats.first)} → {rateNum(stats.last)})
              </span>
            </span>
            <span className="ml-auto text-subtle">
              {histQ.data && `${dateShort(histQ.data.start)} — ${dateShort(histQ.data.end)}`}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

function RateCard({
  code,
  rate,
  loading,
  selected,
  color,
  spark,
  onClick,
}: {
  code: Code;
  rate: CbrRate | undefined;
  loading: boolean;
  selected: boolean;
  color: string;
  spark: number[] | undefined;
  onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      aria-pressed={selected}
      className={cn(
        'focus-ring card relative flex flex-col p-5 text-left shadow-card transition-all duration-150',
        selected ? 'border-accent/50 bg-accent/[0.04] ring-1 ring-accent/30' : 'hover:border-line-strong hover:bg-surface-2/40',
      )}
    >
      <div className="flex items-center gap-3">
        <span className="relative flex h-8 w-8 items-center justify-center rounded-full border border-line bg-gradient-to-b from-surface-3 to-surface-2 text-[15px] font-semibold text-muted">
          {rateSymbol(code)}
          <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full ring-2 ring-surface" style={{ backgroundColor: color }} />
        </span>
        <div className="min-w-0">
          <div className="text-[13px] font-semibold tracking-tight">{code}</div>
          <div className="truncate text-xs text-subtle">{rate?.name ?? ' '}</div>
        </div>
        {spark && spark.length > 1 && <Sparkline values={spark} className="ml-auto" />}
      </div>
      {rate ? (
        <>
          <div className="mt-4 flex items-baseline gap-1.5">
            <span className="text-[28px] font-semibold leading-none tracking-tight">{rateNum(rate.rate)}</span>
            <span className="text-lg font-medium text-muted">₽</span>
          </div>
          <div className="mt-1 text-xs text-subtle">{perNominal(code, rate.nominal)}</div>
          <div className="mt-3 flex items-center gap-2 text-[13px]">
            {rate.change !== null ? (
              <>
                <RateChange r={rate} digits={4} className="font-medium" />
                <span className={cn('num', sign(rate.change) > 0 ? 'text-up' : sign(rate.change) < 0 ? 'text-down' : 'text-subtle')}>
                  ({percent(rate.change_rate)})
                </span>
              </>
            ) : (
              <span className="text-subtle">нет прошлого курса</span>
            )}
            <span className="ml-auto text-xs text-subtle">с {dateLong(rate.date)}</span>
          </div>
        </>
      ) : loading ? (
        <>
          <Skeleton className="mt-4 h-7 w-36" />
          <Skeleton className="mt-2 h-3 w-24" />
          <Skeleton className="mt-3 h-4 w-40" />
        </>
      ) : (
        <div className="mt-4 text-[13px] text-subtle">Нет данных</div>
      )}
    </button>
  );
}

/** Tiny trend line of the current period, in a de-emphasised ink. */
function Sparkline({ values, className }: { values: number[]; className?: string }) {
  const w = 88;
  const h = 28;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const k = hi - lo || 1;
  const d = values
    .map((v, i) => `${i === 0 ? 'M' : 'L'}${((i / (values.length - 1)) * w).toFixed(1)},${(h - 2 - ((v - lo) / k) * (h - 4)).toFixed(1)}`)
    .join(' ');
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className={cn('shrink-0 text-subtle', className)} aria-hidden>
      <path d={d} fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function RateTooltip({
  active,
  payload,
  mode,
  code,
  nominal,
  colors,
}: TooltipProps<number, string> & { mode: Mode; code: Code; nominal: number; colors: string[] }) {
  if (!active || !payload || !payload.length) return null;
  const row = payload[0].payload as Row;
  return (
    <div className="min-w-[200px] rounded-xl border border-line bg-surface/95 px-3.5 py-3 shadow-pop backdrop-blur">
      <div className="mb-2 text-xs text-muted">{dateLong(row.date)}</div>
      {mode === 'rate' ? (
        <>
          <div className="num text-[15px] font-semibold">{row[code] !== undefined ? `${rateNum(row[code]!)} ₽` : '—'}</div>
          <div className="mt-0.5 text-xs text-subtle">{perNominal(code, nominal)}</div>
        </>
      ) : (
        <div className="space-y-1.5">
          {RATE_CODES.map((c, i) => {
            const v = row[`i${c}` as keyof Row] as number | undefined;
            return (
              <div key={c} className="flex items-center gap-2 text-[13px]">
                <span className="h-[2px] w-3 rounded-full" style={{ backgroundColor: colors[i] }} />
                <span className="num font-medium">{v !== undefined ? pct(v) : '—'}</span>
                <span className="num ml-auto pl-3 text-muted">
                  {c} {row[c] !== undefined ? rateNum(row[c]!) : ''}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function RatesTable({ history }: { history: CbrHistory }) {
  // Raw CBR points (decimal strings), newest first. Missing codes carry the last value per the API.
  return (
    <div className="mx-4 mb-2 max-h-[340px] overflow-auto rounded-lg border border-line">
      <table className="w-full text-[13px]">
        <thead className="sticky top-0 bg-surface-2 text-left text-xs text-muted">
          <tr>
            <th className="px-3 py-2 font-medium">Дата курса</th>
            {history.currencies.map((c) => (
              <th key={c.code} className="px-3 py-2 text-right font-medium">
                {c.code} <span className="font-normal text-subtle">{perNominal(c.code, c.nominal)}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="num">
          {[...history.points].reverse().map((p) => (
            <tr key={p.date} className="border-t border-line">
              <td className="px-3 py-1.5 text-muted">{dateShort(p.date)}</td>
              {history.currencies.map((c) => (
                <td key={c.code} className="px-3 py-1.5 text-right">
                  {p.rates[c.code] !== undefined ? rateNum(p.rates[c.code]) : '—'}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
