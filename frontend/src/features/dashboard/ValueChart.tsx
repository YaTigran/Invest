import { useMemo, useState } from 'react';
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipProps } from 'recharts';
import { BarChart3, Table2 } from 'lucide-react';
import type { Account, Currency, HistoryPoint } from '../../api/types';
import { Segmented } from '../../components/ui/Segmented';
import { Skeleton } from '../../components/ui/Skeleton';
import { cn } from '../../components/ui/cn';
import { OTHER_DARK, OTHER_LIGHT, seriesColors } from '../../lib/colors';
import { dateAxis, dateLong, dateShort, daysBetween } from '../../lib/dates';
import { compact, money, toNumber } from '../../lib/format';

interface Series {
  key: string;
  name: string;
  color: string;
  ids: string[];
}

interface Props {
  history: HistoryPoint[] | undefined;
  loading: boolean;
  slow: boolean;
  accounts: Account[];
  slots: Record<string, number>;
  currency: Currency;
  dark: boolean;
}

type Mode = 'stack' | 'total';
type View = 'chart' | 'table';

export function ValueChart({ history, loading, slow, accounts, slots, currency, dark }: Props) {
  const [mode, setMode] = useState<Mode>('stack');
  const [view, setView] = useState<View>('chart');

  const palette = seriesColors(dark);
  const animate = !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const ink = dark
    ? { grid: '#242428', axis: '#34343a', tick: '#a1a1aa', surface: '#111113', cursor: '#52525b' }
    : { grid: '#ececf0', axis: '#d4d4da', tick: '#6b6b73', surface: '#ffffff', cursor: '#a1a1aa' };

  // Series follow account order; accounts without a colour slot fold into "Другие".
  const series: Series[] = useMemo(() => {
    const out: Series[] = [];
    const other: string[] = [];
    for (const a of accounts) {
      const s = slots[a.id];
      if (s === undefined || s < 0) other.push(a.id);
      else out.push({ key: `a_${a.id}`, name: a.name, color: palette[s], ids: [a.id] });
    }
    if (other.length) out.push({ key: '__other', name: 'Другие', color: dark ? OTHER_DARK : OTHER_LIGHT, ids: other });
    return out;
  }, [accounts, slots, palette, dark]);

  const rows = useMemo(
    () =>
      (history ?? []).map((p) => {
        const r: Record<string, number | string> = { date: p.date, total: toNumber(p.total) };
        for (const s of series) r[s.key] = s.ids.reduce((acc, id) => acc + toNumber(p.accounts[id]), 0);
        return r;
      }),
    [history, series],
  );

  const stacked = mode === 'stack' && series.length > 1;
  const span = rows.length > 1 ? daysBetween(String(rows[0].date), String(rows[rows.length - 1].date)) : 0;
  const last = history && history.length ? history[history.length - 1] : undefined;

  return (
    <div className="card shadow-card">
      <div className="flex items-start justify-between gap-4 px-6 pt-5">
        <div>
          <h2 className="text-[15px] font-semibold tracking-tight">Стоимость портфеля</h2>
          <p className="mt-0.5 text-[13px] text-muted">
            {stacked ? 'По счетам, накопленным итогом' : 'Итого по всем счетам'}, {currency}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {series.length > 1 && view === 'chart' && (
            <Segmented<Mode>
              ariaLabel="Разбивка"
              value={mode}
              onChange={setMode}
              options={[
                { value: 'stack', label: 'По счетам' },
                { value: 'total', label: 'Итого' },
              ]}
            />
          )}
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

      {/* Legend: always present for ≥ 2 series; shows the latest value of each. */}
      {stacked && view === 'chart' && (
        <div className="flex flex-wrap gap-x-5 gap-y-1.5 px-6 pt-4">
          {series.map((s) => (
            <div key={s.key} className="flex items-center gap-2 text-[13px]">
              <span className="h-2.5 w-2.5 rounded-[3px]" style={{ backgroundColor: s.color }} />
              <span className="text-muted">{s.name}</span>
              {last && (
                <span className="num font-medium text-fg">
                  {money(
                    s.ids.reduce((acc, id) => acc + toNumber(last.accounts[id]), 0),
                    currency,
                  )}
                </span>
              )}
            </div>
          ))}
        </div>
      )}

      <div className={cn('relative px-2 pb-4 pt-4 transition-opacity duration-200', loading && history && 'opacity-50')}>
        {!history ? (
          <div className="h-[320px] px-4">
            <Skeleton className="h-full w-full rounded-xl" />
            {slow && (
              <p className="absolute inset-x-0 top-1/2 -translate-y-1/2 text-center text-[13px] text-muted">
                Загружаем курсы ЦБ РФ — первый запрос может занять время…
              </p>
            )}
          </div>
        ) : rows.length === 0 ? (
          <div className="flex h-[320px] items-center justify-center text-[13px] text-muted">Нет данных за период</div>
        ) : view === 'table' ? (
          <HistoryTable rows={rows} series={stacked || series.length > 1 ? series : []} currency={currency} />
        ) : (
          <div className="h-[320px]">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={rows} margin={{ top: 8, right: 16, bottom: 0, left: 8 }}>
                <defs>
                  <linearGradient id="g-total" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={palette[0]} stopOpacity={dark ? 0.28 : 0.2} />
                    <stop offset="100%" stopColor={palette[0]} stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid vertical={false} stroke={ink.grid} strokeWidth={1} />
                <XAxis
                  dataKey="date"
                  tickFormatter={(d: string) => dateAxis(d, span)}
                  tick={{ fill: ink.tick, fontSize: 12 }}
                  tickLine={false}
                  axisLine={{ stroke: ink.axis }}
                  minTickGap={48}
                  tickMargin={10}
                  height={32}
                />
                <YAxis
                  tickFormatter={(v: number) => compact(v)}
                  tick={{ fill: ink.tick, fontSize: 12, fontVariantNumeric: 'tabular-nums' } as never}
                  tickLine={false}
                  axisLine={false}
                  width={64}
                  tickMargin={8}
                  domain={[0, 'auto']}
                />
                <Tooltip
                  cursor={{ stroke: ink.cursor, strokeWidth: 1 }}
                  content={<ChartTooltip series={stacked ? series : []} currency={currency} />}
                  isAnimationActive={false}
                />
                {stacked ? (
                  series.map((s) => (
                    <Area
                      key={s.key}
                      type="monotone"
                      dataKey={s.key}
                      name={s.name}
                      stackId="1"
                      stroke={s.color}
                      strokeWidth={2}
                      fill={s.color}
                      fillOpacity={dark ? 0.16 : 0.12}
                      activeDot={{ r: 4, strokeWidth: 2, stroke: ink.surface, fill: s.color }}
                      isAnimationActive={animate}
                      animationDuration={500}
                    />
                  ))
                ) : (
                  <Area
                    type="monotone"
                    dataKey="total"
                    name="Итого"
                    stroke={palette[0]}
                    strokeWidth={2}
                    fill="url(#g-total)"
                    activeDot={{ r: 4, strokeWidth: 2, stroke: ink.surface, fill: palette[0] }}
                    isAnimationActive={animate}
                      animationDuration={500}
                  />
                )}
              </AreaChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>
    </div>
  );
}

function ChartTooltip({
  active,
  payload,
  label,
  series,
  currency,
}: TooltipProps<number, string> & { series: Series[]; currency: Currency }) {
  if (!active || !payload || !payload.length) return null;
  const row = payload[0].payload as Record<string, number>;
  return (
    <div className="min-w-[220px] rounded-xl border border-line bg-surface/95 px-3.5 py-3 shadow-pop backdrop-blur">
      <div className="mb-2 text-xs text-muted">{dateLong(String(label))}</div>
      <div className="num text-[15px] font-semibold">{money(row.total, currency)}</div>
      {series.length > 0 && (
        <div className="mt-2.5 space-y-1.5 border-t border-line pt-2.5">
          {[...series].reverse().map((s) => (
            <div key={s.key} className="flex items-center gap-2 text-[13px]">
              <span className="h-[2px] w-3 rounded-full" style={{ backgroundColor: s.color }} />
              <span className="num font-medium">{money(row[s.key] ?? 0, currency)}</span>
              <span className="ml-auto truncate pl-3 text-muted">{s.name}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function HistoryTable({ rows, series, currency }: { rows: Record<string, number | string>[]; series: Series[]; currency: Currency }) {
  return (
    <div className="mx-4 max-h-[320px] overflow-auto rounded-lg border border-line">
      <table className="w-full text-[13px]">
        <thead className="sticky top-0 bg-surface-2 text-left text-xs text-muted">
          <tr>
            <th className="px-3 py-2 font-medium">Дата</th>
            {series.map((s) => (
              <th key={s.key} className="px-3 py-2 text-right font-medium">
                {s.name}
              </th>
            ))}
            <th className="px-3 py-2 text-right font-medium">Итого</th>
          </tr>
        </thead>
        <tbody className="num">
          {[...rows].reverse().map((r) => (
            <tr key={String(r.date)} className="border-t border-line">
              <td className="px-3 py-1.5 text-muted">{dateShort(String(r.date))}</td>
              {series.map((s) => (
                <td key={s.key} className="px-3 py-1.5 text-right">
                  {money(Number(r[s.key] ?? 0), currency)}
                </td>
              ))}
              <td className="px-3 py-1.5 text-right font-medium">{money(Number(r.total), currency)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
