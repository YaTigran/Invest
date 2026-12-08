import { useCallback, useState } from 'react';
import { ArrowRight, FileUp, Pencil, Plus, Trash2, WalletCards } from 'lucide-react';
import { api, ApiError } from '../../api/client';
import type { Account } from '../../api/types';
import { AccountAvatar, KindBadge } from '../../components/KindBadge';
import { EmptyState } from '../../components/EmptyState';
import { HoldingChip } from '../../components/HoldingChip';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { Skeleton } from '../../components/ui/Skeleton';
import { useToast } from '../../components/ui/Toast';
import { cn } from '../../components/ui/cn';
import { useApp } from '../../lib/app';
import { seriesColors } from '../../lib/colors';
import { money } from '../../lib/format';
import { useApi } from '../../lib/useApi';
import { RenameAccountDialog } from './AccountDialogs';
import { ImportReportDialog } from './ImportReportDialog';

export function AccountsPage({ onOpenOperations }: { onOpenOperations: (accountId: string) => void }) {
  const { accounts, accountsLoading, slots, theme, currency, version, bump, setCreateAccountOpen } = useApp();
  const toast = useToast();
  const [renaming, setRenaming] = useState<Account | null>(null);
  const [deleting, setDeleting] = useState<Account | null>(null);
  const [importing, setImporting] = useState<Account | null>(null);
  const palette = seriesColors(theme === 'dark');

  // Current values for each account (optional decoration).
  const onError = useCallback((e: Error) => toast.error(e.message), [toast]);
  const summaryQ = useApi(accounts && accounts.length ? (s) => api.summary(currency, undefined, s) : null, [currency, version, accounts?.length], {
    onError,
  });
  const valueById = new Map((summaryQ.data?.accounts ?? []).map((a) => [a.id, a]));

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Счета</h1>
          <p className="mt-1 text-[13px] text-muted">Части портфеля: наличные, криптовалюта и брокерские счета. Вклады — скоро.</p>
        </div>
        {accounts && accounts.length > 0 && (
          <Button variant="primary" onClick={() => setCreateAccountOpen(true)}>
            <Plus className="h-4 w-4" />
            Новый счёт
          </Button>
        )}
      </div>

      <div className={cn('card overflow-hidden shadow-card transition-opacity', accountsLoading && accounts && 'opacity-60')}>
        {!accounts ? (
          <div className="divide-y divide-line">
            {[0, 1, 2].map((i) => (
              <div key={i} className="flex items-center gap-4 px-6 py-4">
                <Skeleton className="h-8 w-8 rounded-lg" />
                <Skeleton className="h-4 w-48" />
                <Skeleton className="ml-auto h-4 w-24" />
              </div>
            ))}
          </div>
        ) : accounts.length === 0 ? (
          <EmptyState
            icon={WalletCards}
            title="Пока нет ни одного счёта"
            text="Создайте первый счёт, чтобы начать записывать операции."
            action={
              <Button variant="primary" onClick={() => setCreateAccountOpen(true)}>
                <Plus className="h-4 w-4" />
                Создать первый счёт
              </Button>
            }
          />
        ) : (
          <ul className="divide-y divide-line">
            {accounts.map((a) => {
              const slot = slots[a.id];
              const s = valueById.get(a.id);
              return (
                <li key={a.id} className="group flex items-center gap-4 px-6 py-3.5 transition-colors hover:bg-surface-2/40">
                  <AccountAvatar kind={a.kind} color={slot !== undefined && slot >= 0 ? palette[slot] : undefined} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium">{a.name}</div>
                    <div className="mt-1.5 flex min-h-6 flex-wrap gap-1.5 text-xs text-subtle">
                      {s ? (
                        s.holdings.length ? (
                          s.holdings.map((h) => <HoldingChip key={h.currency} h={h} currency={currency} />)
                        ) : (
                          'Пустой счёт'
                        )
                      ) : (
                        <Skeleton className="h-6 w-28" />
                      )}
                    </div>
                  </div>
                  {a.kind === 'brokerage' && (
                    <Button size="sm" variant="ghost" title="Загрузить отчёт брокера (XML)" onClick={() => setImporting(a)}>
                      <FileUp className="h-4 w-4" />
                      Загрузить отчёт брокера (XML)
                    </Button>
                  )}
                  <KindBadge kind={a.kind} />
                  <div className="num w-40 text-right text-sm font-medium">
                    {s ? money(s.value, currency) : <Skeleton className="ml-auto h-4 w-24" />}
                  </div>
                  <div className="flex items-center gap-1 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">

                    <Button size="icon" variant="ghost" title="Операции счёта" aria-label="Операции счёта" onClick={() => onOpenOperations(a.id)}>
                      <ArrowRight className="h-4 w-4" />
                    </Button>
                    <Button size="icon" variant="ghost" title="Переименовать" aria-label="Переименовать" onClick={() => setRenaming(a)}>
                      <Pencil className="h-4 w-4" />
                    </Button>
                    <Button
                      size="icon"
                      variant="ghost"
                      title="Удалить"
                      aria-label="Удалить"
                      className="hover:!bg-down/10 hover:!text-down"
                      onClick={() => setDeleting(a)}
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <RenameAccountDialog account={renaming} onClose={() => setRenaming(null)} />
      <ImportReportDialog account={importing} onClose={() => setImporting(null)} />
      <ConfirmDialog
        open={!!deleting}
        title={`Удалить счёт «${deleting?.name ?? ''}»?`}
        description="Удалить можно только счёт без операций. Это действие нельзя отменить."
        onClose={() => setDeleting(null)}
        errorExtra={(err) =>
          err instanceof ApiError && err.status === 409 && deleting ? (
            <button
              className="focus-ring inline-flex items-center gap-1 rounded text-[13px] font-medium text-accent hover:underline"
              onClick={() => {
                const id = deleting.id;
                setDeleting(null);
                onOpenOperations(id);
              }}
            >
              Открыть операции счёта
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          ) : null
        }
        onConfirm={async () => {
          if (!deleting) return;
          await api.deleteAccount(deleting.id);
          toast.success('Счёт удалён');
          bump();
        }}
      />
    </div>
  );
}
