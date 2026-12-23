import { useCallback, useMemo, useState } from 'react';
import { Plus, RefreshCw, Sparkles, WalletCards } from 'lucide-react';
import { api } from '../../api/client';
import { positionKey } from '../../api/types';
import { EmptyState } from '../../components/EmptyState';
import { Button } from '../../components/ui/Button';
import { Dialog } from '../../components/ui/Dialog';
import { Input, Label } from '../../components/ui/Field';
import { Skeleton } from '../../components/ui/Skeleton';
import { useToast } from '../../components/ui/Toast';
import { useApp } from '../../lib/app';
import { addMonths, todayISO } from '../../lib/dates';
import { readLS, writeLS } from '../../lib/storage';
import { useApi } from '../../lib/useApi';
import { AccountsTable } from './AccountsTable';
import { KpiTiles } from './KpiTiles';
import { PeriodPicker } from './PeriodPicker';
import { assignSlots } from '../../lib/colors';
import { PositionsCard } from './PositionsCard';
import { SharesCards } from './SharesCards';
import { resolvePeriod, type Period, type Preset } from './period';
import { ValueChart } from './ValueChart';

const HISTORY_POINTS = 60;
/** Live data (summary, returns, crypto prices) refresh interval. */
const POLL_MS = 60_000;

function initialPeriod(): Period {
  const v = readLS('invest.period') as Preset | null;
  return { kind: 'preset', preset: v && ['1m', '3m', '6m', 'ytd', '1y', 'all'].includes(v) ? v : 'all' };
}

export function Dashboard() {
  const { currency, version, accounts, meta, slots, theme, setCreateAccountOpen, openAddOperation } = useApp();
  const toast = useToast();
  const [period, setPeriodState] = useState<Period>(initialPeriod);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshOpen, setRefreshOpen] = useState(false);
  const [refreshStart, setRefreshStart] = useState(() => addMonths(todayISO(), -1));
  const [refreshEnd, setRefreshEnd] = useState(() => todayISO());
  const setPeriod = (p: Period) => {
    setPeriodState(p);
    if (p.kind === 'preset') writeLS('invest.period', p.preset);
  };

  const today = meta?.today ?? todayISO();
  const firstOp = meta?.first_operation_date ?? null;
  const range = resolvePeriod(period, today, firstOp);
  const hasAccounts = !!accounts && accounts.length > 0;
  const hasOps = !!meta && meta.first_operation_date !== null;
  const ready = !!meta && hasAccounts;
  const hasCrypto = !!accounts && accounts.some((a) => a.kind === 'crypto');
  // The period ends today: values move with live crypto prices, so poll them.
  const live = range.end === today;
  const pollMs = live ? POLL_MS : undefined;

  const onError = useCallback((e: Error) => toast.error(e.message), [toast]);
  const summaryQ = useApi(ready ? (s) => api.summary(currency, range.end, s) : null, [currency, range.end, version], { onError, pollMs });
  const returnsQ = useApi(ready && hasOps ? (s) => api.returns(currency, range.start, range.end, s) : null, [currency, range.start, range.end, version], {
    onError,
    pollMs,
  });
  const pricesQ = useApi(ready && hasCrypto && live ? (s) => api.prices(currency, s) : null, [currency, version], { onError, pollMs: POLL_MS });
  const operationsQ = useApi(ready ? (s) => api.operations(undefined, s) : null, [version], { onError });
  // History is not polled: it refetches only on period/currency/data change.
  const historyQ = useApi(
    ready && hasOps ? (s) => api.history(currency, range.start, range.end, HISTORY_POINTS, s) : null,
    [currency, range.start, range.end, version],
    { onError },
  );

  const openRefresh = () => {
    setRefreshStart(addMonths(today, -1));
    setRefreshEnd(today);
    setRefreshOpen(true);
  };

  const forceRefresh = async () => {
    if (refreshStart > refreshEnd) {
      toast.error('Начало периода не может быть позже конца');
      return;
    }
    setRefreshing(true);
    try {
      const result = await api.refreshMarketData(refreshStart, refreshEnd);
      summaryQ.reload();
      returnsQ.reload();
      pricesQ.reload();
      historyQ.reload();
      toast.success(`Market-data обновлён: ${result.items.length} источников`);
      setRefreshOpen(false);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setRefreshing(false);
    }
  };

  // Asset colours: own namespace, so they never take an account colour.
  const positionKeys = summaryQ.data?.positions.map(positionKey).join(',') ?? '';
  const assetSlots = useMemo(() => (positionKeys ? assignSlots(positionKeys.split(','), 'assets') : {}), [positionKeys]);

  // Put the fresh (polled) summary into the last point of the chart.
  const history = useMemo(() => {
    const h = historyQ.data;
    const sm = summaryQ.data;
    if (!h || !h.length || !sm || sm.currency !== currency) return h;
    const last = h[h.length - 1];
    if (last.date !== sm.on) return h;
    const accs: Record<string, string> = { ...last.accounts };
    for (const a of sm.accounts) accs[a.id] = a.value;
    return [...h.slice(0, -1), { date: last.date, total: sm.total, accounts: accs }];
  }, [historyQ.data, summaryQ.data, currency]);

  // First load: wait for the account list and meta.
  if (!accounts || !meta) return <DashboardSkeleton />;

  if (!hasAccounts) {
    return (
      <div className="card shadow-card">
        <EmptyState
          icon={Sparkles}
          title="Добро пожаловать в Капитал"
          text="Здесь будет вся аналитика вашего портфеля: стоимость, доход и доходность в рублях, долларах и евро по курсу ЦБ. Начните с первого счёта."
          action={
            <Button variant="primary" onClick={() => setCreateAccountOpen(true)}>
              <Plus className="h-4 w-4" />
              Создать первый счёт
            </Button>
          }
        />
        <Steps />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Обзор</h1>
          <p className="mt-1 text-[13px] text-muted">Все суммы пересчитаны в {currency} по официальному курсу ЦБ РФ</p>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" onClick={openRefresh} title="Заново загрузить market-data за выбранный период">
            <RefreshCw className="h-3.5 w-3.5" />
            Обновить market-data
          </Button>
          {hasOps && <PeriodPicker period={period} onChange={setPeriod} range={range} today={today} min={firstOp} />}
        </div>
      </div>

      <Dialog
        open={refreshOpen}
        onClose={() => {
          if (!refreshing) setRefreshOpen(false);
        }}
        title="Обновить market-data"
        description="Заново загрузить курсы валют, криптовалют и бумаг за выбранный период."
        footer={
          <>
            <Button variant="ghost" onClick={() => setRefreshOpen(false)} disabled={refreshing}>
              Отмена
            </Button>
            <Button loading={refreshing} onClick={forceRefresh}>
              Обновить данные
            </Button>
          </>
        }
      >
        <div className="grid grid-cols-2 gap-3">
          <div>
            <Label htmlFor="market-refresh-start">С даты</Label>
            <Input id="market-refresh-start" type="date" value={refreshStart} max={refreshEnd} onChange={(e) => setRefreshStart(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="market-refresh-end">По дату</Label>
            <Input id="market-refresh-end" type="date" value={refreshEnd} min={refreshStart} max={today} onChange={(e) => setRefreshEnd(e.target.value)} />
          </div>
        </div>
      </Dialog>

      {!hasOps ? (
        <div className="card shadow-card">
          <EmptyState
            icon={WalletCards}
            title="Добавьте первую операцию"
            text="Счёт создан. Запишите пополнение — и здесь появятся стоимость портфеля, график и доходность."
            action={
              <Button variant="primary" onClick={() => openAddOperation()}>
                <Plus className="h-4 w-4" />
                Добавить операцию
              </Button>
            }
          />
        </div>
      ) : (
        <>
          <KpiTiles
            currency={currency}
            summary={summaryQ.data}
            summaryLoading={summaryQ.loading}
            ret={returnsQ.data?.portfolio}
            retLoading={returnsQ.loading}
            range={range}
          />
          <ValueChart
            history={history}
            loading={historyQ.loading}
            slow={historyQ.slow}
            accounts={accounts}
            slots={slots}
            currency={currency}
            dark={theme === 'dark'}
          />
          <SharesCards
            summary={summaryQ.data}
            currency={currency}
            accountSlots={slots}
            assetSlots={assetSlots}
            dark={theme === 'dark'}
            dim={summaryQ.loading && !!summaryQ.data}
          />
          <PositionsCard
            positions={summaryQ.data?.positions}
            prices={pricesQ.data}
            currency={currency}
            on={summaryQ.data?.on}
            live={live}
            dim={summaryQ.loading && !!summaryQ.data}
            assetSlots={assetSlots}
            dark={theme === 'dark'}
            operations={operationsQ.data}
          />
        </>
      )}

      <AccountsTable
        summary={summaryQ.data}
        returns={hasOps ? returnsQ.data : undefined}
        loading={summaryQ.loading || returnsQ.loading}
        currency={currency}
        slots={slots}
        dark={theme === 'dark'}
        live={live}
      />
    </div>
  );
}

function Steps() {
  const steps = [
    ['Создайте счёт', 'Например, «Наличные» или «Карта Тинькофф»'],
    ['Добавьте операции', 'Пополнения, выводы, обмены валют и переводы'],
    ['Смотрите аналитику', 'Доходность методом Модифицированного Дитца'],
  ];
  return (
    <div className="grid grid-cols-3 border-t border-line">
      {steps.map(([t, d], i) => (
        <div key={t} className="border-line px-6 py-5 [&:not(:last-child)]:border-r">
          <div className="flex items-center gap-2.5">
            <span className="num flex h-5 w-5 items-center justify-center rounded-full bg-surface-3 text-[11px] font-semibold text-muted">{i + 1}</span>
            <span className="text-[13px] font-medium">{t}</span>
          </div>
          <p className="mt-1.5 pl-[30px] text-xs text-muted">{d}</p>
        </div>
      ))}
    </div>
  );
}

function DashboardSkeleton() {
  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between">
        <div className="space-y-2">
          <Skeleton className="h-7 w-32" />
          <Skeleton className="h-4 w-72" />
        </div>
        <Skeleton className="h-8 w-[420px]" />
      </div>
      <div className="grid grid-cols-[minmax(0,1.4fr)_repeat(3,minmax(0,1fr))] gap-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="card space-y-4 p-5">
            <Skeleton className="h-4 w-28" />
            <Skeleton className="h-8 w-40" />
            <Skeleton className="h-3 w-32" />
          </div>
        ))}
      </div>
      <div className="card p-6">
        <Skeleton className="h-[340px] w-full rounded-xl" />
      </div>
    </div>
  );
}
