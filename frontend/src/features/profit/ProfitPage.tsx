import { useCallback, type ReactNode } from 'react';
import { ArrowLeftRight, Coins, HelpCircle, Landmark, PiggyBank, Receipt, TrendingUp } from 'lucide-react';
import { api } from '../../api/client';
import type { AssetProfit, Currency, Profit, Security } from '../../api/types';
import { CoinIcon } from '../../components/CoinIcon';
import { Delta } from '../../components/Delta';
import { EmptyState } from '../../components/EmptyState';
import { pnlClass } from '../../components/HoldingChip';
import { HoverTip, TipRows } from '../../components/ui/HoverTip';
import { Skeleton } from '../../components/ui/Skeleton';
import { useToast } from '../../components/ui/Toast';
import { cn } from '../../components/ui/cn';
import { useApp } from '../../lib/app';
import { dateLong, dateShort } from '../../lib/dates';
import { assetAmount, money, percent, plural, sign, toNumber } from '../../lib/format';
import { useSecurities } from '../../lib/securities';
import { useApi } from '../../lib/useApi';
import { Tile } from '../dashboard/KpiTiles';
import { assetTitles } from '../dashboard/PositionsCard';

/** Crypto prices move: refresh like the dashboard does. */
const POLL_MS = 60_000;

const th = 'px-3 py-2.5 text-xs font-medium text-muted';
const td = 'num whitespace-nowrap px-3 py-3 text-right';

type Sums = Pick<AssetProfit, 'invested' | 'proceeds' | 'payments' | 'accrued_paid' | 'accrued_received' | 'payments_net' | 'fees' | 'value' | 'price_result' | 'result' | 'rate'>;

/** Sums of one table (display only: float sum of 2-digit amounts, shown with 2 digits). */
function sums(rows: AssetProfit[]): Sums {
  const f = (k: keyof Sums) => rows.reduce((s, r) => s + toNumber(r[k]), 0);
  const invested = f('invested');
  const fees = f('fees');
  const result = f('result');
  const s2 = (n: number) => n.toFixed(2);
  return {
    invested: s2(invested),
    proceeds: s2(f('proceeds')),
    payments: s2(f('payments')),
    accrued_paid: s2(f('accrued_paid')),
    accrued_received: s2(f('accrued_received')),
    payments_net: s2(f('payments_net')),
    fees: s2(fees),
    value: s2(f('value')),
    price_result: s2(f('price_result')),
    result: s2(result),
    rate: invested + fees > 0 ? String(result / (invested + fees)) : null,
  };
}

const byResult = (a: AssetProfit, b: AssetProfit) => toNumber(b.result) - toNumber(a.result);

export function ProfitPage() {
  const { currency, version, accounts } = useApp();
  const toast = useToast();
  const securities = useSecurities();
  const onError = useCallback((e: Error) => toast.error(e.message), [toast]);
  const hasCrypto = !!accounts?.some((a) => a.kind === 'crypto');
  const q = useApi(accounts ? (s) => api.profit(currency, undefined, s) : null, [currency, version, !!accounts], {
    onError,
    pollMs: hasCrypto ? POLL_MS : undefined,
  });
  const data = q.data;
  const dim = q.loading && !!data;
  const open = data?.assets.filter((a) => a.status === 'open').sort(byResult);
  const closed = data?.assets.filter((a) => a.status === 'closed').sort(byResult);
  // Tax refunds: one extra row, shown apart from the positions (it is in the totals).
  const taxRefund = data?.assets.find((a) => a.status === 'tax_refund');
  const otherExpenses = data?.assets.find((a) => a.status === 'expense');
  const empty = (accounts && accounts.length === 0) || (data && data.assets.length === 0);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Прибыль</h1>
        <p className="mt-1 text-[13px] text-muted">
          По каждой бумаге и монете за всё время владения · в {currency}, каждая сумма по курсу ЦБ на дату операции
          {data ? `, стоимость — на ${dateLong(data.on)}` : ''}
        </p>
        <p className="mt-1 max-w-[920px] text-xs leading-5 text-subtle">
          Итого = получено от продаж и погашений + выплаты + текущая стоимость − вложено − комиссии. Выплаты чистыми — купоны и дивиденды
          минус НКД, уплаченный при покупке (плюс НКД, полученный при продаже); в итог по портфелю входят и возвраты налога. Позиции на «Обзоре» показывают только изменение цены, без
          выплат.
        </p>
      </div>

      {empty ? (
        <div className="card shadow-card">
          <EmptyState
            icon={TrendingUp}
            title="Пока нечего считать"
            text="Здесь появится прибыль по бумагам и криптовалюте: покупки, продажи, купоны и дивиденды. Купите актив или загрузите отчёт брокера на вкладке «Счета»."
          />
        </div>
      ) : (
        <>
          <ProfitKpis data={data} currency={currency} dim={dim} openCount={open?.length ?? 0} closedCount={closed?.length ?? 0} />
          {!data ? (
            <TableSkeleton />
          ) : (
            <>
              {open && open.length > 0 && (
                <ProfitTable
                  title="Открытые позиции"
                  subtitle="Активы, которые есть сейчас: в «Итого» входит их текущая стоимость"
                  rows={open}
                  open
                  currency={currency}
                  securities={securities}
                  dim={dim}
                />
              )}
              {closed && closed.length > 0 && (
                <ProfitTable
                  title="Закрытые позиции"
                  subtitle="Проданные и погашенные активы: результат зафиксирован"
                  rows={closed}
                  open={false}
                  currency={currency}
                  securities={securities}
                  dim={dim}
                />
              )}
              {taxRefund && <TaxRefundCard r={taxRefund} currency={currency} dim={dim} />}
              {otherExpenses && <OtherExpensesCard r={otherExpenses} currency={currency} dim={dim} />}
            </>
          )}
        </>
      )}
    </div>
  );
}

function ProfitKpis({
  data,
  currency,
  dim,
  openCount,
  closedCount,
}: {
  data: Profit | undefined;
  currency: Currency;
  dim: boolean;
  openCount: number;
  closedCount: number;
}) {
  const t = data?.totals;
  const big = 'text-2xl font-semibold tracking-tight';
  const sk = <Skeleton className="h-8 w-36" />;
  const skFoot = <Skeleton className="h-3.5 w-40" />;
  return (
    <div className="grid grid-cols-4 gap-4">
      <Tile
        label="Итого заработано"
        icon={<TrendingUp className="h-4 w-4" />}
        dim={dim}
        foot={
          t ? (
            <span>
              {openCount} {plural(openCount, 'открытая', 'открытые', 'открытых')} · {closedCount}{' '}
              {plural(closedCount, 'закрытая', 'закрытые', 'закрытых')} {plural(closedCount, 'позиция', 'позиции', 'позиций')}
            </span>
          ) : (
            skFoot
          )
        }
      >
        {t ? <div className={cn(big, pnlClass(t.result))}>{money(t.result, currency, { signed: true })}</div> : sk}
      </Tile>
      <Tile
        label="Из них выплаты чистыми"
        icon={<Coins className="h-4 w-4" />}
        dim={dim}
        foot={t ? <span className="num">купоны, дивиденды и возвраты налога {money(t.payments, currency)} без вычета НКД</span> : skFoot}
      >
        {t ? <div className={cn(big, pnlClass(t.payments_net))}>{money(t.payments_net, currency, { signed: true })}</div> : sk}
      </Tile>
      <Tile
        label="Курсовая разница"
        icon={<ArrowLeftRight className="h-4 w-4" />}
        dim={dim}
        foot="Изменение цены: продажи и текущая стоимость минус вложено и комиссии"
      >
        {t ? <div className={cn(big, pnlClass(t.price_result))}>{money(t.price_result, currency, { signed: true })}</div> : sk}
      </Tile>
      <Tile
        label="Вложено"
        icon={<PiggyBank className="h-4 w-4" />}
        dim={dim}
        foot={t ? <span className="num">сейчас стоит {money(t.value, currency)} · комиссии {money(t.fees, currency)}</span> : skFoot}
      >
        {t ? <div className={big}>{money(t.invested, currency)}</div> : sk}
      </Tile>
    </div>
  );
}

function HeadTip({ label, tip, align = 'center' }: { label: string; tip: string; align?: 'center' | 'end' | 'start' }) {
  return (
    <HoverTip align={align} tip={<span className="block w-[280px] whitespace-normal leading-5">{tip}</span>}>
      <span className="inline-flex cursor-help items-center gap-1">
        {label}
        <HelpCircle className="h-3.5 w-3.5 text-subtle" />
      </span>
    </HoverTip>
  );
}

/** Coupons/dividends net of НКД; the tip shows the parts. */
function PaymentsCell({ r, currency }: { r: Sums; currency: Currency }) {
  const any = sign(r.payments) !== 0 || sign(r.accrued_paid) !== 0 || sign(r.accrued_received) !== 0;
  if (!any) return <span className="text-subtle">—</span>;
  return (
    <HoverTip
      align="end"
      tip={
        <TipRows
          rows={[
            ['Купоны и дивиденды', money(r.payments, currency)],
            ['НКД уплачен при покупке', sign(r.accrued_paid) ? `−${money(r.accrued_paid, currency)}` : money(0, currency)],
            ['НКД получен при продаже', sign(r.accrued_received) ? `+${money(r.accrued_received, currency)}` : money(0, currency)],
            ['Чистыми', money(r.payments_net, currency, { signed: true })],
          ]}
        />
      }
    >
      <span className={cn('num cursor-help border-b border-dotted border-line-strong', pnlClass(r.payments_net))}>
        {money(r.payments_net, currency, { signed: true })}
      </span>
    </HoverTip>
  );
}

const dash = <span className="text-subtle">—</span>;
const amt = (v: string, currency: Currency) => (sign(v) === 0 ? dash : money(v, currency));

function ProfitTable({
  title,
  subtitle,
  rows,
  open,
  currency,
  securities,
  dim,
}: {
  title: string;
  subtitle: string;
  rows: AssetProfit[];
  open: boolean;
  currency: Currency;
  securities: Map<string, Security>;
  dim: boolean;
}) {
  const total = sums(rows);
  const cells = (r: Sums): ReactNode[] => [
    <td key="inv" className={td}>
      {amt(r.invested, currency)}
    </td>,
    <td key="pro" className={td}>
      {amt(r.proceeds, currency)}
    </td>,
    ...(open
      ? [
          <td key="val" className={cn(td, 'font-medium')}>
            {money(r.value, currency)}
          </td>,
        ]
      : []),
    <td key="pay" className={td}>
      <PaymentsCell r={r} currency={currency} />
    </td>,
    <td key="pr" className={cn(td, pnlClass(r.price_result))}>
      {sign(r.price_result) === 0 ? dash : money(r.price_result, currency, { signed: true })}
    </td>,
    <td key="fee" className={cn(td, 'text-muted')}>
      {amt(r.fees, currency)}
    </td>,
    <td key="res" className="py-3 pl-3 pr-6 text-right">
      <div className={cn('num whitespace-nowrap font-semibold', pnlClass(r.result))}>{money(r.result, currency, { signed: true })}</div>
      <div className="mt-0.5 flex justify-end">
        <Delta value={r.result} text={percent(r.rate)} className="text-xs" />
      </div>
    </td>,
  ];

  return (
    <div className={cn('card overflow-hidden shadow-card transition-opacity duration-200', dim && 'opacity-60')}>
      <div className="px-6 py-4">
        <h2 className="text-[15px] font-semibold tracking-tight">
          {title} <span className="num ml-1 text-[13px] font-normal text-subtle">{rows.length}</span>
        </h2>
        <p className="mt-0.5 text-[13px] text-muted">{subtitle}</p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-[13px]">
          <thead className="border-y border-line bg-surface-2/50">
            <tr>
              <th className={cn(th, 'pl-6 text-left')}>Актив</th>
              <th className={cn(th, 'text-left')}>
                <HeadTip label="Период" tip="От первой покупки до последней операции с активом (покупка, продажа, выплата)." align="start" />
              </th>
              <th className={cn(th, 'text-right')}>
                <HeadTip label="Вложено" tip="Сколько заплатили за покупки, вместе с НКД. Внесённые извне активы — по цене покупки, если она указана, иначе по рыночной цене на дату." />
              </th>
              <th className={cn(th, 'text-right')}>
                <HeadTip label="Получено" tip="Сколько получили от продаж и погашений, вместе с НКД. Выводы — по рыночной цене на дату." />
              </th>
              {open && (
                <th className={cn(th, 'text-right')}>
                  <HeadTip label="Стоимость" tip="Рыночная стоимость сейчас (облигации — с текущим НКД)." />
                </th>
              )}
              <th className={cn(th, 'text-right')}>
                <HeadTip label="Выплаты чистыми" tip="Купоны и дивиденды минус НКД, уплаченный при покупке, плюс НКД, полученный при продаже. Купили с НКД 5 ₽, купон 7 ₽ — чистыми 2 ₽." />
              </th>
              <th className={cn(th, 'text-right')}>
                <HeadTip label="Курсовая" tip="Итого минус выплаты чистыми: сколько заработали на изменении цены." />
              </th>
              <th className={cn(th, 'text-right')}>Комиссии</th>
              <th className={cn(th, 'pr-6 text-right')}>
                <HeadTip
                  label="Итого"
                  tip="Получено + выплаты + стоимость − вложено − комиссии. Процент — итого / (вложено + комиссии) за всё время владения, не в годовых."
                  align="end"
                />
                <div className="mt-0.5 font-normal text-subtle">% за всё время</div>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const sec = securities.get(r.asset);
              const { title: name, sub } = assetTitles({ currency: r.asset, name: r.name, account_name: null }, sec);
              return (
                <tr key={r.asset} className="border-b border-line transition-colors last:border-0 hover:bg-surface-2/40">
                  <td className="py-3 pl-6 pr-3">
                    <div className="flex items-center gap-3">
                      <CoinIcon asset={r.asset} kind={r.kind === 'tax_refund' || r.kind === 'expense' ? undefined : r.kind ?? sec?.kind} />
                      <div className="min-w-0">
                        <div className="max-w-[220px] truncate font-semibold tracking-tight" title={name}>
                          {name}
                        </div>
                        <div className="num max-w-[220px] truncate text-xs text-subtle">
                          {sub}
                          {open && sign(r.quantity) !== 0 && ` · ${assetAmount(r.quantity, r.asset)}`}
                        </div>
                      </div>
                    </div>
                  </td>
                  <td className="num whitespace-nowrap px-3 py-3 text-xs text-muted">
                    {r.first_date ? (
                      <>
                        <div>{dateShort(r.first_date)}</div>
                        {r.last_date && r.last_date !== r.first_date && <div className="text-subtle">– {dateShort(r.last_date)}</div>}
                      </>
                    ) : (
                      dash
                    )}
                  </td>
                  {cells(r)}
                </tr>
              );
            })}
          </tbody>
          {rows.length > 1 && (
            <tfoot className="border-t border-line bg-surface-2/50">
              <tr>
                <td className="py-3 pl-6 pr-3 font-semibold" colSpan={2}>
                  Итого
                </td>
                {cells(total)}
              </tr>
            </tfoot>
          )}
        </table>
      </div>
    </div>
  );
}

/** All tax refunds (deductions, НДФЛ returns): profit without an asset, so not a position. */
function TaxRefundCard({ r, currency, dim }: { r: AssetProfit; currency: Currency; dim: boolean }) {
  return (
    <div className={cn('card flex items-center gap-4 px-6 py-4 shadow-card transition-opacity duration-200', dim && 'opacity-60')}>
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-warn/10 text-warn ring-1 ring-inset ring-warn/20">
        <Landmark className="h-4 w-4" strokeWidth={2.25} />
      </span>
      <div className="min-w-0 flex-1">
        <div className="text-[15px] font-semibold tracking-tight">{r.name ?? 'Возвраты налога'}</div>
        <div className="mt-0.5 text-[13px] text-muted">
          Налоговые вычеты и возвраты НДФЛ. Это не позиция, но прибыль: сумма входит в «Итого заработано» и в выплаты чистыми
          {r.first_date && (
            <span className="num text-subtle">
              {' '}
              · {dateShort(r.first_date)}
              {r.last_date && r.last_date !== r.first_date && ` – ${dateShort(r.last_date)}`}
            </span>
          )}
        </div>
      </div>
      <div className={cn('num shrink-0 text-lg font-semibold tracking-tight', pnlClass(r.result))}>{money(r.result, currency, { signed: true })}</div>
    </div>
  );
}

/** Expenses outside deals (margin interest, money given away): a loss without an asset. */
function OtherExpensesCard({ r, currency, dim }: { r: AssetProfit; currency: Currency; dim: boolean }) {
  return (
    <div className={cn('card flex items-center gap-4 px-6 py-4 shadow-card transition-opacity duration-200', dim && 'opacity-60')}>
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-down/10 text-down ring-1 ring-inset ring-down/20">
        <Receipt className="h-4 w-4" strokeWidth={2.25} />
      </span>
      <div className="min-w-0 flex-1">
        <div className="text-[15px] font-semibold tracking-tight">{r.name ?? 'Прочие расходы'}</div>
        <div className="mt-0.5 text-[13px] text-muted">
          Расходы вне сделок: перенос маржинальной позиции, отданные деньги и другие. Сумма уменьшает «Итого заработано»
          {r.first_date && (
            <span className="num text-subtle">
              {' '}
              · {dateShort(r.first_date)}
              {r.last_date && r.last_date !== r.first_date && ` – ${dateShort(r.last_date)}`}
            </span>
          )}
        </div>
      </div>
      <div className={cn('num shrink-0 text-lg font-semibold tracking-tight', pnlClass(r.result))}>{money(r.result, currency, { signed: true })}</div>
    </div>
  );
}

function TableSkeleton() {
  return (
    <div className="card overflow-hidden p-6">
      <Skeleton className="h-5 w-48" />
      <div className="mt-5 space-y-4">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-8 w-full" />
        ))}
      </div>
    </div>
  );
}
