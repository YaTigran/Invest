import { useCallback, useMemo, useState, type ReactNode } from 'react';
import { ArrowDownLeft, ArrowLeftRight, ArrowRight, ArrowUpRight, Coins, Landmark, Pencil, Plus, Receipt, ReceiptText, RefreshCw, ShoppingCart, BadgeDollarSign, Trash2, type LucideIcon } from 'lucide-react';
import { api } from '../../api/client';
import { isSecurity, type Asset, type Operation, type Security } from '../../api/types';
import { EmptyState } from '../../components/EmptyState';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { Select } from '../../components/ui/Field';
import { Skeleton } from '../../components/ui/Skeleton';
import { useToast } from '../../components/ui/Toast';
import { cn } from '../../components/ui/cn';
import { useApp } from '../../lib/app';
import { dateShort } from '../../lib/dates';
import { assetAmount, assetName, OP_LABEL, plural } from '../../lib/format';
import { useSecurities } from '../../lib/securities';
import { useApi } from '../../lib/useApi';
import { accountName, buildRows, type Row } from './rows';
import { exchangeKind, impliedRate } from './rate';

type RowType = 'deposit' | 'withdrawal' | 'exchange' | 'buy' | 'sell' | 'income' | 'tax_refund' | 'expense' | 'transfer';

const VIOLET = 'text-[#9887ef] bg-[#9887ef]/10 ring-[#9887ef]/20';
const TYPE_STYLE: Record<RowType, { icon: LucideIcon; cls: string }> = {
  deposit: { icon: ArrowDownLeft, cls: 'text-up bg-up/10 ring-up/20' },
  withdrawal: { icon: ArrowUpRight, cls: 'text-muted bg-surface-3 ring-line-strong' },
  exchange: { icon: RefreshCw, cls: VIOLET },
  buy: { icon: ShoppingCart, cls: VIOLET },
  sell: { icon: BadgeDollarSign, cls: VIOLET },
  income: { icon: Coins, cls: 'text-warn bg-warn/10 ring-warn/20' },
  tax_refund: { icon: Landmark, cls: 'text-warn bg-warn/10 ring-warn/20' },
  // Same colour as a withdrawal (money goes out), but it is a loss, not a flow.
  expense: { icon: ReceiptText, cls: 'text-muted bg-surface-3 ring-line-strong' },
  transfer: { icon: ArrowLeftRight, cls: 'text-accent bg-accent/10 ring-accent/20' },
};

function TypeChip({ type, imported }: { type: RowType; imported?: string | null }) {
  const { icon: Icon, cls } = TYPE_STYLE[type];
  return (
    <span className="inline-flex items-center gap-2">
      <span className={cn('flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ring-1 ring-inset', cls)}>
        <Icon className="h-3.5 w-3.5" strokeWidth={2.25} />
      </span>
      <span className="flex flex-col">
        <span className="text-[13px] font-medium">{OP_LABEL[type]}</span>
        {imported && (
          <span className="text-[11px] leading-4 text-subtle" title={`Загружено из отчёта брокера: ${imported}`}>
            импорт
          </span>
        )}
      </span>
    </span>
  );
}

/** Quantity of an asset; a security also shows its name (ISIN on hover). */
function Qty({ amount, asset, securities }: { amount: string; asset: Asset; securities: Map<string, Security> }) {
  const text = assetAmount(amount, asset);
  if (!isSecurity(asset)) return <>{text}</>;
  const name = securities.get(asset)?.name;
  return (
    <>
      {text}{' '}
      <span className="inline-block max-w-[200px] truncate align-bottom font-normal text-muted" title={`${name ? `${name} · ` : ''}${asset}`}>
        {assetName(asset, name)}
      </span>
    </>
  );
}

interface Props {
  filter: string;
  setFilter: (id: string) => void;
}

export function OperationsPage({ filter, setFilter }: Props) {
  const { accounts, version, bump, openAddOperation, openEditOperation, setCreateAccountOpen } = useApp();
  const toast = useToast();
  const [deleting, setDeleting] = useState<Row | null>(null);

  const onError = useCallback((e: Error) => toast.error(e.message), [toast]);
  const opsQ = useApi((s) => api.operations(filter || undefined, s), [filter, version], { onError });
  const rows = useMemo(() => buildRows(opsQ.data ?? []), [opsQ.data]);
  const securities = useSecurities();
  const filterValid = !filter || !accounts || accounts.some((a) => a.id === filter);

  const noAccounts = accounts && accounts.length === 0;

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Операции</h1>
          <p className="mt-1 text-[13px] text-muted">
            {opsQ.data ? `${rows.length} ${plural(rows.length, 'операция', 'операции', 'операций')}` : 'Загрузка…'}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {accounts && accounts.length > 0 && (
            <Select className="w-56" value={filterValid ? filter : ''} onChange={(e) => setFilter(e.target.value)} aria-label="Фильтр по счёту">
              <option value="">Все счета</option>
              {accounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </Select>
          )}
          {!noAccounts && (
            <Button variant="primary" onClick={() => openAddOperation(filter || undefined)} disabled={!accounts}>
              <Plus className="h-4 w-4" />
              Добавить операцию
            </Button>
          )}
        </div>
      </div>

      <div className={cn('card overflow-hidden shadow-card transition-opacity', opsQ.loading && opsQ.data && 'opacity-60')}>
        {noAccounts ? (
          <EmptyState
            icon={Receipt}
            title="Сначала создайте счёт"
            text="Операции записываются на счета. Создайте первый счёт — например, «Наличные»."
            action={
              <Button variant="primary" onClick={() => setCreateAccountOpen(true)}>
                <Plus className="h-4 w-4" />
                Создать первый счёт
              </Button>
            }
          />
        ) : !opsQ.data ? (
          <div className="divide-y divide-line">
            {[0, 1, 2, 3, 4].map((i) => (
              <div key={i} className="flex items-center gap-6 px-6 py-4">
                <Skeleton className="h-4 w-20" />
                <Skeleton className="h-7 w-28" />
                <Skeleton className="h-4 w-32" />
                <Skeleton className="ml-auto h-4 w-28" />
              </div>
            ))}
          </div>
        ) : rows.length === 0 ? (
          <EmptyState
            icon={Receipt}
            title={filter ? 'На этом счёте нет операций' : 'Операций пока нет'}
            text="Добавьте пополнение, вывод, обмен или покупку, доход, возврат налога, расход или перевод между счетами."
            action={
              <Button variant="primary" onClick={() => openAddOperation(filter || undefined)}>
                <Plus className="h-4 w-4" />
                Добавить операцию
              </Button>
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-[13px]">
              <thead className="border-b border-line bg-surface-2/50 text-xs text-muted">
                <tr>
                  <th className="w-32 py-2.5 pl-6 pr-4 text-left font-medium">Дата</th>
                  <th className="w-40 px-4 py-2.5 text-left font-medium">Тип</th>
                  <th className="px-4 py-2.5 text-left font-medium">Счёт</th>
                  <th className="px-4 py-2.5 text-right font-medium">Сумма</th>
                  <th className="px-4 py-2.5 text-left font-medium">Комментарий</th>
                  <th className="w-24 py-2.5 pr-4" />
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <OperationRow
                    key={r.kind === 'single' ? r.op.id : `t${r.id}`}
                    row={r}
                    securities={securities}
                    onEdit={() => openEditOperation(r)}
                    onDelete={() => setDeleting(r)}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <ConfirmDialog
        open={!!deleting}
        title={deleting?.kind === 'transfer' ? 'Удалить перевод?' : 'Удалить операцию?'}
        description={
          deleting?.kind === 'transfer'
            ? 'Будут удалены обе части перевода — списание и зачисление.'
            : 'Операция будет удалена. Это действие нельзя отменить.'
        }
        onClose={() => setDeleting(null)}
        onConfirm={async () => {
          if (!deleting) return;
          const id = deleting.kind === 'single' ? deleting.op.id : (deleting.from ?? deleting.to)!.id;
          await api.deleteOperation(id);
          toast.success(deleting.kind === 'transfer' ? 'Перевод удалён' : 'Операция удалена');
          bump();
        }}
      />
    </div>
  );
}

function Fee({ op }: { op: Operation }) {
  if (!op.fee_amount || !op.fee_currency) return null;
  return <span className="num mt-0.5 text-xs text-subtle">комиссия {assetAmount(op.fee_amount, op.fee_currency)}</span>;
}

/** Exchange: accrued interest (НКД) inside the fiat side. */
function Accrued({ op }: { op: Operation }) {
  if (!op.accrued_amount || !op.accrued_currency) return null;
  return <span className="num mt-0.5 text-xs text-subtle">в т.ч. НКД {assetAmount(op.accrued_amount, op.accrued_currency)}</span>;
}

/** Income: the security that paid it (coupon, dividend). */
function RefAsset({ op, securities }: { op: Operation; securities: Map<string, Security> }) {
  if (!op.ref_asset) return null;
  const name = securities.get(op.ref_asset)?.name;
  return (
    <span className="mt-0.5 max-w-[240px] truncate text-xs text-subtle" title={`${name ? `${name} · ` : ''}${op.ref_asset}`}>
      за {assetName(op.ref_asset, name)}
    </span>
  );
}

function Cost({ op }: { op: Operation }) {
  if (op.cost_amount === null || !op.cost_currency) return null;
  return <span className="num mt-0.5 text-xs text-subtle">цена покупки {assetAmount(op.cost_amount, op.cost_currency)}</span>;
}

function OperationRow({
  row,
  securities,
  onEdit,
  onDelete,
}: {
  row: Row;
  securities: Map<string, Security>;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { accounts } = useApp();
  const date = row.kind === 'single' ? row.op.date : row.date;
  const note = row.kind === 'single' ? row.op.note : row.note;
  const imported = row.kind === 'single' ? row.op.external_id : (row.from ?? row.to)?.external_id;

  let type: RowType;
  let account: ReactNode;
  let sum: ReactNode;

  if (row.kind === 'transfer') {
    type = 'transfer';
    const side = (row.from ?? row.to) as Operation;
    const amt = <Qty amount={side.amount} asset={side.currency} securities={securities} />;
    if (row.from && row.to) {
      account = (
        <span className="inline-flex items-center gap-1.5">
          {accountName(accounts, row.from.account_id)}
          <ArrowRight className="h-3.5 w-3.5 text-subtle" />
          {accountName(accounts, row.to.account_id)}
        </span>
      );
      sum = <span className="num font-medium">{amt}</span>;
    } else if (row.from) {
      account = (
        <span className="inline-flex items-center gap-1.5">
          {accountName(accounts, row.from.account_id)}
          <ArrowRight className="h-3.5 w-3.5 text-subtle" />
          <span className="text-muted">{accountName(accounts, row.from.counterparty)}</span>
        </span>
      );
      sum = <span className="num font-medium">−{amt}</span>;
    } else {
      account = (
        <span className="inline-flex items-center gap-1.5">
          {accountName(accounts, side.account_id)}
          <span className="text-subtle">←</span>
          <span className="text-muted">{accountName(accounts, side.counterparty)}</span>
        </span>
      );
      sum = <span className="num font-medium text-up">+{amt}</span>;
    }
  } else {
    const op = row.op;
    account = accountName(accounts, op.account_id);
    const amt = <Qty amount={op.amount} asset={op.currency} securities={securities} />;
    if (op.type === 'deposit' || op.type === 'income' || op.type === 'tax_refund') {
      type = op.type;
      sum = (
        <div className="flex flex-col items-end">
          <span className="num font-medium text-up">+{amt}</span>
          <RefAsset op={op} securities={securities} />
          <Cost op={op} />
        </div>
      );
    } else if (op.type === 'expense') {
      type = 'expense';
      sum = <span className="num font-medium">−{amt}</span>;
    } else if (op.type === 'withdrawal') {
      type = 'withdrawal';
      sum = (
        <div className="flex flex-col items-end">
          <span className="num font-medium">−{amt}</span>
          <Fee op={op} />
        </div>
      );
    } else {
      const bought = op.bought_currency ?? '';
      type = op.bought_currency ? exchangeKind(op.currency, bought) : 'exchange';
      const rate = op.bought_amount && op.bought_currency ? impliedRate(op.amount, op.currency, op.bought_amount, op.bought_currency) : null;
      sum = (
        <div className="flex flex-col items-end">
          <span className="num font-medium">
            −{amt} <span className="text-subtle">→</span>{' '}
            <span className="text-up">
              +{op.bought_amount && op.bought_currency ? <Qty amount={op.bought_amount} asset={op.bought_currency} securities={securities} /> : '—'}
            </span>
          </span>
          {rate && <span className="num mt-0.5 text-xs text-subtle">{rate}</span>}
          <Accrued op={op} />
          <Fee op={op} />
        </div>
      );
    }
  }

  return (
    <tr className="group border-b border-line transition-colors last:border-0 hover:bg-surface-2/40">
      <td className="num whitespace-nowrap py-3 pl-6 pr-4 text-muted">{dateShort(date)}</td>
      <td className="px-4 py-3">
        <TypeChip type={type} imported={imported} />
      </td>
      <td className="px-4 py-3 font-medium">{account}</td>
      <td className="whitespace-nowrap px-4 py-3 text-right">{sum}</td>
      <td className="px-4 py-3 text-muted">
        {/* max-width на <td> браузер игнорирует — ограничиваем ширину блоком внутри ячейки */}
        <div className="max-w-[240px] truncate" title={note || undefined}>
          {note || <span className="text-subtle">—</span>}
        </div>
      </td>
      <td className="whitespace-nowrap py-3 pr-4 text-right">
        <Button
          size="icon"
          variant="ghost"
          aria-label="Изменить"
          title="Изменить"
          onClick={onEdit}
          className="opacity-0 transition-opacity focus-visible:opacity-100 group-hover:opacity-100"
        >
          <Pencil className="h-4 w-4" />
        </Button>
        <Button
          size="icon"
          variant="ghost"
          aria-label="Удалить"
          title="Удалить"
          onClick={onDelete}
          className="opacity-0 transition-opacity hover:!bg-down/10 hover:!text-down focus-visible:opacity-100 group-hover:opacity-100"
        >
          <Trash2 className="h-4 w-4" />
        </Button>
      </td>
    </tr>
  );
}
