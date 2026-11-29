import { useEffect, useState, type FormEvent } from 'react';
import { Check } from 'lucide-react';
import { api } from '../../api/client';
import type { Account, Kind } from '../../api/types';
import { KIND_ICON } from '../../components/KindBadge';
import { Button } from '../../components/ui/Button';
import { Dialog } from '../../components/ui/Dialog';
import { ErrorNote } from '../../components/ui/ErrorNote';
import { Input, Label } from '../../components/ui/Field';
import { useToast } from '../../components/ui/Toast';
import { cn } from '../../components/ui/cn';
import { useApp } from '../../lib/app';
import { KIND_HINT, KIND_LABEL } from '../../lib/format';

const KINDS: { kind: Kind; enabled: boolean }[] = [
  { kind: 'cash', enabled: true },
  { kind: 'crypto', enabled: true },
  { kind: 'deposit', enabled: false },
  { kind: 'brokerage', enabled: false },
];

export function CreateAccountDialog() {
  const { createAccountOpen, setCreateAccountOpen, bump } = useApp();
  const toast = useToast();
  const [name, setName] = useState('');
  const [kind, setKind] = useState<Kind>('cash');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (createAccountOpen) {
      setName('');
      setKind('cash');
      setError(null);
    }
  }, [createAccountOpen]);

  const close = () => setCreateAccountOpen(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      setError('Введите название счёта');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const a = await api.createAccount(name.trim(), kind);
      toast.success(`Счёт «${a.name}» создан`);
      bump();
      close();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={createAccountOpen}
      onClose={close}
      title="Новый счёт"
      description="Счёт — это часть портфеля: кошелёк, карта, вклад или брокер."
      width="w-[520px]"
    >
      <form onSubmit={submit} className="space-y-5">
        <div>
          <Label htmlFor="acc-name">Название</Label>
          <Input id="acc-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Например, Наличные" maxLength={80} />
        </div>
        <div>
          <Label>Тип счёта</Label>
          <div className="grid grid-cols-2 gap-2">
            {KINDS.map(({ kind: k, enabled }) => {
              const Icon = KIND_ICON[k];
              const active = kind === k;
              return (
                <button
                  key={k}
                  type="button"
                  disabled={!enabled}
                  onClick={() => setKind(k)}
                  className={cn(
                    'focus-ring relative flex items-start gap-3 rounded-xl border p-3 text-left transition-all duration-150',
                    active ? 'border-accent/60 bg-accent/[0.07] ring-1 ring-accent/30' : 'border-line hover:border-line-strong hover:bg-surface-2/60',
                    !enabled && 'cursor-not-allowed opacity-50 hover:border-line hover:bg-transparent',
                  )}
                >
                  <span className={cn('flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-line bg-surface-2', active ? 'text-accent' : 'text-muted')}>
                    <Icon className="h-4 w-4" />
                  </span>
                  <span className="min-w-0">
                    <span className="flex items-center gap-2 text-[13px] font-medium">
                      {KIND_LABEL[k]}
                      {!enabled && <span className="rounded bg-surface-3 px-1.5 py-px text-[10px] font-semibold uppercase tracking-wide text-muted">скоро</span>}
                    </span>
                    <span className="mt-0.5 block text-xs leading-4 text-subtle">{KIND_HINT[k]}</span>
                  </span>
                  {active && <Check className="absolute right-3 top-3 h-4 w-4 text-accent" strokeWidth={2.5} />}
                </button>
              );
            })}
          </div>
        </div>
        <ErrorNote text={error} />
        <div className="-mx-6 -mb-4 flex justify-end gap-2 border-t border-line px-6 py-4">
          <Button type="button" variant="ghost" onClick={close}>
            Отмена
          </Button>
          <Button type="submit" variant="primary" loading={busy}>
            Создать счёт
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function RenameAccountDialog({ account, onClose }: { account: Account | null; onClose: () => void }) {
  const { bump } = useApp();
  const toast = useToast();
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (account) {
      setName(account.name);
      setError(null);
    }
  }, [account]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!account) return;
    if (!name.trim()) {
      setError('Введите название счёта');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.renameAccount(account.id, name.trim());
      toast.success('Счёт переименован');
      bump();
      onClose();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={!!account} onClose={onClose} title="Переименовать счёт" width="w-[420px]">
      <form onSubmit={submit} className="space-y-4">
        <div>
          <Label htmlFor="ren-name">Название</Label>
          <Input id="ren-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} />
        </div>
        <ErrorNote text={error} />
        <div className="-mx-6 -mb-4 flex justify-end gap-2 border-t border-line px-6 py-4">
          <Button type="button" variant="ghost" onClick={onClose}>
            Отмена
          </Button>
          <Button type="submit" variant="primary" loading={busy}>
            Сохранить
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
