import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import type { Row } from '../features/operations/rows';
import { api } from '../api/client';
import type { Account, Currency, Meta } from '../api/types';
import { assignSlots } from './colors';
import { readLS, writeLS } from './storage';
import { useApi } from './useApi';
import { useToast } from '../components/ui/Toast';

type Theme = 'dark' | 'light';

interface AppState {
  currency: Currency;
  setCurrency: (c: Currency) => void;
  theme: Theme;
  toggleTheme: () => void;
  /** Increments after every successful change; analytics refetch on it. */
  version: number;
  bump: () => void;
  accounts: Account[] | undefined;
  accountsLoading: boolean;
  accountsError: Error | undefined;
  /** Colour slot by account id (-1 = no slot). */
  slots: Record<string, number>;
  meta: Meta | undefined;
  /** Global dialogs. */
  createAccountOpen: boolean;
  setCreateAccountOpen: (v: boolean) => void;
  addOperation: OperationDialogState;
  openAddOperation: (accountId?: string) => void;
  /** Open the operation dialog to change an existing operation (a table row). */
  openEditOperation: (row: Row) => void;
  closeAddOperation: () => void;
}

export type OperationDialogState = { open: boolean; accountId?: string; edit?: Row };

const Ctx = createContext<AppState | null>(null);

export function AppProvider({ children }: { children: ReactNode }) {
  const toast = useToast();
  const [currency, setCurrencyState] = useState<Currency>(() => {
    const v = readLS('invest.currency');
    return v === 'USD' || v === 'EUR' || v === 'RUB' ? v : 'RUB';
  });
  const [theme, setTheme] = useState<Theme>(() => (readLS('invest.theme') === 'light' ? 'light' : 'dark'));
  const [version, setVersion] = useState(0);
  const [createAccountOpen, setCreateAccountOpen] = useState(false);
  const [addOperation, setAddOperation] = useState<OperationDialogState>({ open: false });

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
    writeLS('invest.theme', theme);
  }, [theme]);

  const setCurrency = useCallback((c: Currency) => {
    setCurrencyState(c);
    writeLS('invest.currency', c);
  }, []);

  const onError = useCallback((e: Error) => toast.error(e.message), [toast]);
  const accountsQ = useApi((s) => api.accounts(s), [version], { onError });
  const metaQ = useApi((s) => api.meta(s), [version], { onError });

  const slots = useMemo(() => (accountsQ.data ? assignSlots(accountsQ.data.map((a) => a.id)) : {}), [accountsQ.data]);

  const value: AppState = {
    currency,
    setCurrency,
    theme,
    toggleTheme: () => setTheme((t) => (t === 'dark' ? 'light' : 'dark')),
    version,
    bump: () => setVersion((v) => v + 1),
    accounts: accountsQ.data,
    accountsLoading: accountsQ.loading,
    accountsError: accountsQ.error,
    slots,
    meta: metaQ.data,
    createAccountOpen,
    setCreateAccountOpen,
    addOperation,
    openAddOperation: (accountId) => setAddOperation({ open: true, accountId }),
    openEditOperation: (row) => setAddOperation({ open: true, edit: row }),
    closeAddOperation: () => setAddOperation((s) => ({ ...s, open: false })),
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useApp(): AppState {
  const v = useContext(Ctx);
  if (!v) throw new Error('useApp outside AppProvider');
  return v;
}
