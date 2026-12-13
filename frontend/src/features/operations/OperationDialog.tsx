import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react';
import { AlertCircle, ArrowDown, ArrowDownLeft, ArrowLeftRight, ArrowUpRight, Coins, Landmark, Loader2, Plus, Receipt, RefreshCw, X } from 'lucide-react';
import { api } from '../../api/client';
import { isFiat, isSecurity, type Account, type Asset, type Currency, type NewOperation } from '../../api/types';
import { Button } from '../../components/ui/Button';
import { Dialog } from '../../components/ui/Dialog';
import { ErrorNote } from '../../components/ui/ErrorNote';
import { Input, Label, Select } from '../../components/ui/Field';
import { Segmented } from '../../components/ui/Segmented';
import { useToast } from '../../components/ui/Toast';
import { cn } from '../../components/ui/cn';
import { useApp } from '../../lib/app';
import { todayISO } from '../../lib/dates';
import { normalizeAmount, sanitizeAmountInput } from '../../lib/decimal';
import { amount as fmtAmount, assetSymbol, KIND_LABEL, price as fmtPrice } from '../../lib/format';
import { useSecurities } from '../../lib/securities';
import { useApi } from '../../lib/useApi';
import { assetAllowed, AssetPicker, useAssetCheck, type AssetMode, type CheckState } from './AssetInput';
import { impliedRate } from './rate';

type Tab = 'deposit' | 'withdrawal' | 'exchange' | 'income' | 'tax_refund' | 'expense' | 'transfer';

/*
 * Rules by account kind (docs/api.md):
 *   cash:      fiat only; no income; no fee.
 *   crypto:    fiat and crypto; income; optional fee on withdrawal/exchange.
 *   brokerage: fiat and securities (ISIN); income (coupons, dividends); optional fee;
 *              fiat can go negative (margin) — the server checks it.
 *   tax refund: any account, fiat only. Expense: any account.
 *   deposit of a non-fiat asset: optional purchase price (cost).
 *   transfer: any asset between crypto accounts; securities between brokerage accounts;
 *             else fiat only.
 */

/** Assets allowed for an account kind (`undefined`: no account yet). */
function modeForKind(kind: Account['kind'] | undefined): AssetMode {
  return kind === 'crypto' ? 'crypto' : kind === 'brokerage' ? 'security' : 'fiat';
}

function AmountField({
  id,
  label,
  value,
  onChange,
  asset,
  onAsset,
  mode,
  invalid,
  check,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (v: string) => void;
  asset: Asset;
  onAsset: (a: Asset) => void;
  mode: AssetMode;
  invalid?: boolean;
  check?: CheckState;
}) {
  return (
    <div>
      <Label htmlFor={id} hint={check ? <CheckHint asset={asset} check={check} /> : undefined}>
        {label}
      </Label>
      <div className="flex gap-2">
        <div className="relative flex-1">
          <Input
            id={id}
            inputMode="decimal"
            autoComplete="off"
            placeholder={isSecurity(asset) ? '0' : '0,00'}
            value={value}
            invalid={invalid}
            onChange={(e) => onChange(sanitizeAmountInput(e.target.value))}
            className="num pr-14 text-[15px] font-medium"
          />
          <span className="pointer-events-none absolute right-3 top-1/2 max-w-[48px] -translate-y-1/2 truncate text-sm text-subtle">
            {asset ? assetSymbol(asset) : ''}
          </span>
        </div>
        <AssetPicker
          id={`${id}-asset`}
          value={asset}
          onChange={onAsset}
          mode={mode}
          invalid={check?.status === 'bad' || (check?.status === 'invalid' && asset.length >= 12)}
        />
      </div>
    </div>
  );
}

function CheckHint({ asset, check }: { asset: Asset; check: CheckState }) {
  switch (check.status) {
    case 'checking':
      return (
        <span className="inline-flex items-center gap-1">
          <Loader2 className="h-3 w-3 animate-spin" />
          Проверяем {asset}…
        </span>
      );
    case 'ok':
      if (check.priceRub !== undefined)
        return (
          <span className="inline-flex max-w-[360px] items-baseline gap-1 text-muted" title={check.name ?? undefined}>
            <span className="truncate">{check.name ?? asset}</span>
            {check.priceRub && (
              <span className="num whitespace-nowrap">
                · 1 шт. ≈ <span className="font-medium text-fg">{fmtPrice(check.priceRub, 'RUB')}</span>
              </span>
            )}
          </span>
        );
      return check.priceUsd ? (
        <span className="num text-muted">
          1 {asset} ≈ <span className="font-medium text-fg">{fmtAmount(check.priceUsd, parseFloat(check.priceUsd) < 1 ? 6 : 2)} $</span>
        </span>
      ) : (
        <span className="text-muted">{asset}: цена есть</span>
      );
    case 'bad':
      return (
        <span className="inline-flex items-center gap-1 text-down">
          <AlertCircle className="h-3 w-3" />
          Нет цены для {asset}
        </span>
      );
    case 'invalid':
      return asset.length < 12 ? (
        <span className="text-subtle">ISIN — 12 символов</span>
      ) : (
        <span className="inline-flex items-center gap-1 text-down">
          <AlertCircle className="h-3 w-3" />
          Неверный ISIN
        </span>
      );
    case 'error':
      return <span className="text-down">Не удалось проверить символ</span>;
    default:
      return null;
  }
}

function AccountSelect({ id, label, value, onChange, accounts }: { id: string; label: string; value: string; onChange: (v: string) => void; accounts: Account[] }) {
  const kinds = [...new Set(accounts.map((a) => a.kind))];
  const option = (a: Account) => (
    <option key={a.id} value={a.id}>
      {a.name}
    </option>
  );
  return (
    <div>
      <Label htmlFor={id}>{label}</Label>
      <Select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        {kinds.length > 1
          ? kinds.map((k) => (
              <optgroup key={k} label={KIND_LABEL[k]}>
                {accounts.filter((a) => a.kind === k).map(option)}
              </optgroup>
            ))
          : accounts.map(option)}
      </Select>
    </div>
  );
}

const FIAT_DEFAULT: Asset = 'RUB';

export function OperationDialog() {
  const { addOperation, closeAddOperation, accounts, meta, bump } = useApp();
  const toast = useToast();
  const list = useMemo(() => accounts ?? [], [accounts]);
  // Income: crypto (staking) and brokerage (coupons, dividends) accounts.
  const incomeAccounts = useMemo(() => list.filter((a) => a.kind === 'crypto' || a.kind === 'brokerage'), [list]);
  const today = meta?.today ?? todayISO();
  const securities = useSecurities();

  const [tab, setTab] = useState<Tab>('deposit');
  const [accountId, setAccountId] = useState('');
  const [toId, setToId] = useState('');
  const [date, setDate] = useState(today);
  const [amount, setAmount] = useState('');
  const [asset, setAsset] = useState<Asset>(FIAT_DEFAULT);
  const [bought, setBought] = useState('');
  const [boughtAsset, setBoughtAsset] = useState<Asset>('USD');
  const [feeOn, setFeeOn] = useState(false);
  const [fee, setFee] = useState('');
  const [feeAsset, setFeeAsset] = useState<Asset>('USDT');
  const [costOn, setCostOn] = useState(false);
  const [cost, setCost] = useState('');
  const [costCurrency, setCostCurrency] = useState<Currency>('RUB');
  // Brokerage only: accrued interest (НКД) inside the fiat side of a bond deal; the security that paid an income.
  const [accrued, setAccrued] = useState('');
  const [refAsset, setRefAsset] = useState<Asset>('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);

  const editing = addOperation.edit;
  const editId = editing ? (editing.kind === 'transfer' ? editing.id : editing.op.id) : null;
  const account = list.find((a) => a.id === accountId);
  const target = list.find((a) => a.id === toId);
  const isCrypto = account?.kind === 'crypto';
  const isBrokerage = account?.kind === 'brokerage';

  // Reset the form each time the dialog opens.
  useEffect(() => {
    if (!addOperation.open) return;
    const first = addOperation.accountId && list.some((a) => a.id === addOperation.accountId) ? addOperation.accountId : list[0]?.id ?? '';
    const acc = list.find((a) => a.id === first);
    setTab('deposit');
    setAccountId(first);
    setToId(list.find((a) => a.id !== first)?.id ?? '');
    setDate(today);
    setAmount('');
    setBought('');
    setFee('');
    setFeeOn(false);
    setCostOn(false);
    setCost('');
    setCostCurrency('RUB');
    setAccrued('');
    setRefAsset('');
    setNote('');
    setError(null);
    setTouched(false);
    if (acc?.kind === 'crypto') {
      setAsset('USDT');
      setBoughtAsset('BTC');
    } else if (acc?.kind === 'brokerage') {
      setAsset('RUB');
      setBoughtAsset('');
    } else {
      setAsset('RUB');
      setBoughtAsset('USD');
    }
    const ed = addOperation.edit;
    if (ed) {
      // Change an existing operation: fill the form with its values.
      const show = (v: string | null | undefined) => (v ? v.replace('.', ',') : '');
      if (ed.kind === 'transfer') {
        const side = ed.from ?? ed.to!;
        setTab('transfer');
        setAccountId(ed.from?.account_id ?? side.counterparty ?? '');
        setToId(ed.to?.account_id ?? side.counterparty ?? '');
        setDate(side.date);
        setAmount(show(side.amount));
        setAsset(side.currency);
        setNote(ed.note);
      } else {
        const op = ed.op;
        setTab(op.type);
        setAccountId(op.account_id);
        setDate(op.date);
        setAmount(show(op.amount));
        setAsset(op.currency);
        if (op.bought_currency) {
          setBought(show(op.bought_amount));
          setBoughtAsset(op.bought_currency);
        }
        if (op.fee_currency) {
          setFeeOn(true);
          setFee(show(op.fee_amount));
          setFeeAsset(op.fee_currency);
        }
        if (op.cost_amount !== null && op.cost_currency) {
          setCostOn(true);
          setCost(show(op.cost_amount));
          setCostCurrency(op.cost_currency);
        }
        setAccrued(show(op.accrued_amount));
        setRefAsset(op.ref_asset ?? '');
        setNote(op.note);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [addOperation.open]);

  // Which assets are allowed now.
  const mode: AssetMode =
    tab === 'tax_refund'
      ? 'fiat'
      : tab === 'transfer'
        ? account?.kind === target?.kind
          ? modeForKind(account?.kind)
          : 'fiat'
        : modeForKind(account?.kind);
  const allowCrypto = mode !== 'fiat';
  const allowFee = (isCrypto || isBrokerage) && (tab === 'withdrawal' || tab === 'exchange');
  const showIncome = incomeAccounts.length > 0;
  // Purchase price: only for a deposit of a non-fiat asset from outside.
  const allowCost = tab === 'deposit' && !!asset && !isFiat(asset);
  // НКД: a brokerage deal of a security for fiat (one side fiat, the other not).
  const allowAccrued = isBrokerage && tab === 'exchange' && !!asset && !!boughtAsset && isFiat(asset) !== isFiat(boughtAsset);
  const fiatSide: Asset = isFiat(asset) ? asset : boughtAsset;
  // Which security paid the income: brokerage only.
  const allowRef = isBrokerage && tab === 'income';
  // Securities for «За какую бумагу»: known from imports plus every ISIN in the account's operations
  // (bonds entered by hand are not in /api/securities).
  const accountOps = useApi(addOperation.open && allowRef ? (s) => api.operations(accountId, s) : null, [addOperation.open, allowRef, accountId]);
  const refOptions = useMemo(() => {
    const isins = new Set(securities.keys());
    for (const o of accountOps.data ?? []) for (const a of [o.currency, o.bought_currency]) if (a && isSecurity(a)) isins.add(a);
    if (refAsset) isins.add(refAsset);
    return [...isins]
      .map((isin) => ({ isin, name: securities.get(isin)?.name ?? null }))
      .sort((a, b) => (a.name ?? `я${a.isin}`).localeCompare(b.name ?? `я${b.isin}`, 'ru'));
  }, [securities, accountOps.data, refAsset]);

  // Income: only crypto and brokerage accounts.
  useEffect(() => {
    if (tab === 'income' && !incomeAccounts.some((a) => a.id === accountId) && incomeAccounts[0]) setAccountId(incomeAccounts[0].id);
  }, [tab, accountId, incomeAccounts]);

  // Drop assets that the new mode does not allow. Runs only when the mode changes,
  // so a partly typed ISIN is not reset while the user types.
  useEffect(() => {
    if (!assetAllowed(mode, asset)) setAsset(FIAT_DEFAULT);
    if (!assetAllowed(mode, boughtAsset)) setBoughtAsset(mode === 'security' ? '' : mode === 'crypto' ? 'BTC' : 'USD');
    if (!assetAllowed(mode, feeAsset)) setFeeAsset(FIAT_DEFAULT);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  // Keep the two exchange assets different (fiat-only pills).
  useEffect(() => {
    if (mode === 'fiat' && boughtAsset === asset) setBoughtAsset(asset === 'USD' ? 'RUB' : 'USD');
  }, [mode, asset, boughtAsset]);

  // Keep transfer source and target different.
  useEffect(() => {
    if (tab === 'transfer' && toId === accountId) setToId(list.find((a) => a.id !== accountId)?.id ?? '');
  }, [tab, accountId, toId, list]);

  useEffect(() => {
    if (!allowFee) setFeeOn(false);
  }, [allowFee]);

  const amountN = normalizeAmount(amount);
  const boughtN = normalizeAmount(bought);
  const feeN = normalizeAmount(fee);
  const costN = normalizeAmount(cost);
  const accruedN = normalizeAmount(accrued);

  const assetCheck = useAssetCheck(asset, addOperation.open && allowCrypto, mode);
  const boughtCheck = useAssetCheck(boughtAsset, addOperation.open && allowCrypto && tab === 'exchange', mode);
  const feeCheck = useAssetCheck(feeAsset, addOperation.open && feeOn, mode);

  const rate = useMemo(
    () => (tab === 'exchange' && amountN && boughtN ? impliedRate(amountN, asset, boughtN, boughtAsset) : null),
    [tab, amountN, boughtN, asset, boughtAsset],
  );

  const transferImpossible = tab === 'transfer' && list.length < 2;

  const checkError = (a: Asset, c: CheckState): string | null => {
    if (c.status === 'invalid') return `«${a}» — не ISIN. ISIN: 12 символов, 2 буквы в начале и контрольная цифра в конце.`;
    if (c.status === 'bad') return mode === 'security' ? `Нет цены для бумаги «${a}». Проверьте ISIN.` : `Нет цены для «${a}». Проверьте символ монеты.`;
    return null;
  };

  const validate = (): string | null => {
    if (!accountId) return 'Выберите счёт';
    if (!date) return 'Укажите дату';
    if (date > today) return 'Дата не может быть в будущем';
    if (!asset) return 'Укажите актив';
    if (!amountN) return tab === 'exchange' ? 'Укажите сумму, которую отдали' : 'Укажите сумму больше нуля';
    const assetErr = checkError(asset, assetCheck);
    if (assetErr) return assetErr;
    if (tab === 'exchange') {
      if (!boughtAsset) return mode === 'security' ? 'Укажите, что купили: ISIN бумаги или валюту' : 'Укажите, какой актив получили';
      if (!boughtN) return 'Укажите сумму, которую получили';
      if (asset === boughtAsset) return 'Активы обмена должны отличаться';
      const boughtErr = checkError(boughtAsset, boughtCheck);
      if (boughtErr) return boughtErr;
    }
    if (tab === 'transfer' && (!toId || toId === accountId)) return 'Выберите разные счета';
    if (feeOn) {
      if (!feeN) return 'Укажите сумму комиссии или уберите её';
      if (!feeAsset) return 'Укажите актив комиссии';
      const feeErr = checkError(feeAsset, feeCheck);
      if (feeErr) return feeErr;
    }
    if (allowCost && costOn && !costN) return 'Укажите цену покупки или уберите её';
    if (allowAccrued && accrued.trim()) {
      if (!accruedN) return 'Укажите НКД больше нуля или очистите поле';
      const fiatN = isFiat(asset) ? amountN : boughtN;
      if (fiatN && parseFloat(accruedN) > parseFloat(fiatN)) return 'НКД входит в сумму сделки и не может быть больше неё';
    }
    return null;
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setTouched(true);
    const v = validate();
    if (v) {
      setError(v);
      return;
    }
    const base = { date, amount: amountN!, currency: asset, ...(note.trim() ? { note: note.trim() } : {}) };
    const feePart = feeOn && feeN ? { fee_amount: feeN, fee_currency: feeAsset } : {};
    const costPart = allowCost && costOn && costN ? { cost_amount: costN, cost_currency: costCurrency } : {};
    const accruedPart = allowAccrued && accruedN ? { accrued_amount: accruedN } : {};
    let body: NewOperation;
    if (tab === 'transfer') body = { type: 'transfer', from_account: accountId, to_account: toId, ...base };
    else if (tab === 'exchange')
      body = { type: 'exchange', account_id: accountId, bought_amount: boughtN!, bought_currency: boughtAsset, ...base, ...feePart, ...accruedPart };
    else if (tab === 'income') body = { type: 'income', account_id: accountId, ...base, ...(allowRef && refAsset ? { ref_asset: refAsset } : {}) };
    else if (tab === 'withdrawal') body = { type: 'withdrawal', account_id: accountId, ...base, ...feePart };
    else if (tab === 'deposit') body = { type: 'deposit', account_id: accountId, ...base, ...costPart };
    else body = { type: tab, account_id: accountId, ...base };

    setBusy(true);
    setError(null);
    try {
      if (editId !== null) {
        await api.updateOperation(editId, body);
        toast.success(tab === 'transfer' ? 'Перевод изменён' : 'Операция изменена');
      } else {
        await api.createOperation(body);
        toast.success(tab === 'transfer' ? 'Перевод добавлен' : 'Операция добавлена');
      }
      bump();
      closeAddOperation();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const allTabs: { value: Tab; label: ReactNode }[] = [
    { value: 'deposit', label: <><ArrowDownLeft className="h-3.5 w-3.5" />Пополнение</> },
    { value: 'withdrawal', label: <><ArrowUpRight className="h-3.5 w-3.5" />Вывод</> },
    { value: 'exchange', label: <><RefreshCw className="h-3.5 w-3.5" />{isCrypto || isBrokerage ? 'Покупка/продажа' : 'Обмен'}</> },
    ...(showIncome ? [{ value: 'income' as Tab, label: <><Coins className="h-3.5 w-3.5" />Доход</> }] : []),
    { value: 'tax_refund', label: <><Landmark className="h-3.5 w-3.5" />Возврат налога</> },
    { value: 'expense', label: <><Receipt className="h-3.5 w-3.5" />Расход</> },
    { value: 'transfer', label: <><ArrowLeftRight className="h-3.5 w-3.5" />Перевод</> },
  ];
  // A transfer stays a transfer; a simple operation cannot become one.
  const tabs = allTabs.filter((t) => !editing || (editing.kind === 'transfer') === (t.value === 'transfer'));

  const dateField = (
    <div>
      <Label htmlFor="op-date">Дата</Label>
      <Input id="op-date" type="date" value={date} max={today} onChange={(e) => setDate(e.target.value)} />
    </div>
  );

  return (
    <Dialog open={addOperation.open} onClose={closeAddOperation} title={editing ? 'Изменить операцию' : 'Новая операция'} width={showIncome ? 'w-[860px]' : 'w-[760px]'}>
      <form onSubmit={submit} className="space-y-5" noValidate>
        <Segmented<Tab>
          ariaLabel="Тип операции"
          value={tab}
          onChange={(t) => {
            setTab(t);
            setError(null);
          }}
          options={tabs}
          fullWidth
          size={showIncome ? 'sm' : 'md'}
        />

        {transferImpossible ? (
          <div className="rounded-xl border border-dashed border-line-strong px-4 py-6 text-center text-[13px] text-muted">
            Для перевода нужно хотя бы два счёта. Создайте ещё один счёт.
          </div>
        ) : (
          <>
            {tab === 'transfer' ? (
              <div className="grid grid-cols-[1fr_auto_1fr] items-end gap-2">
                <AccountSelect id="op-from" label="Со счёта" value={accountId} onChange={setAccountId} accounts={list} />
                <div className="flex h-9 items-center px-1 text-subtle">
                  <ArrowLeftRight className="h-4 w-4" />
                </div>
                <AccountSelect id="op-to" label="На счёт" value={toId} onChange={setToId} accounts={list.filter((a) => a.id !== accountId)} />
              </div>
            ) : (
              <div className="grid grid-cols-[1fr_170px] gap-3">
                <AccountSelect
                  id="op-acc"
                  label="Счёт"
                  value={accountId}
                  onChange={setAccountId}
                  accounts={tab === 'income' ? incomeAccounts : list}
                />
                {dateField}
              </div>
            )}

            {tab === 'transfer' && <div className="w-[170px]">{dateField}</div>}

            {tab === 'exchange' ? (
              <div className="rounded-xl border border-line bg-surface-2/40 p-4">
                <AmountField
                  id="op-sold"
                  label={isCrypto || isBrokerage ? 'Отдал' : 'Продал'}
                  value={amount}
                  onChange={setAmount}
                  asset={asset}
                  onAsset={(a) => {
                    if (!allowCrypto && a === boughtAsset) setBoughtAsset(asset);
                    setAsset(a);
                  }}
                  mode={mode}
                  invalid={touched && !amountN}
                  check={allowCrypto ? assetCheck : undefined}
                />
                <div className="relative my-3 flex items-center justify-center">
                  <div className="absolute inset-x-0 top-1/2 h-px bg-line" />
                  <span className="relative flex h-7 w-7 items-center justify-center rounded-full border border-line bg-surface text-subtle">
                    <ArrowDown className="h-3.5 w-3.5" />
                  </span>
                </div>
                <AmountField
                  id="op-bought"
                  label={isCrypto || isBrokerage ? 'Получил' : 'Купил'}
                  value={bought}
                  onChange={setBought}
                  asset={boughtAsset}
                  onAsset={(a) => {
                    if (!allowCrypto && a === asset) setAsset(boughtAsset);
                    setBoughtAsset(a);
                  }}
                  mode={mode}
                  invalid={touched && !boughtN}
                  check={allowCrypto ? boughtCheck : undefined}
                />
                <div className="mt-3 flex h-5 items-center justify-between text-xs">
                  <span className="text-subtle">{isCrypto || isBrokerage ? 'Цена сделки' : 'Курс обмена'}</span>
                  <span className="num font-medium text-muted">{rate ?? '—'}</span>
                </div>
                {allowAccrued && (
                  <div className="mt-3 flex items-center justify-between gap-4 border-t border-line pt-3">
                    <label htmlFor="op-accrued" className="text-xs text-subtle">
                      <span className="text-[13px] font-medium text-muted">НКД</span> · необязательно. Накопленный купонный доход внутри суммы в{' '}
                      {assetSymbol(fiatSide)}: уплачен при покупке, получен при продаже
                    </label>
                    <div className="relative w-[180px] shrink-0">
                      <Input
                        id="op-accrued"
                        inputMode="decimal"
                        autoComplete="off"
                        placeholder="0,00"
                        value={accrued}
                        invalid={touched && !!accrued.trim() && !accruedN}
                        onChange={(e) => setAccrued(sanitizeAmountInput(e.target.value))}
                        className="num pr-9"
                      />
                      <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-sm text-subtle">{assetSymbol(fiatSide)}</span>
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <AmountField
                id="op-amount"
                label={
                  tab === 'deposit'
                    ? 'Сумма пополнения'
                    : tab === 'withdrawal'
                      ? 'Сумма вывода'
                      : tab === 'income'
                        ? 'Получено'
                        : tab === 'tax_refund'
                          ? 'Сумма возврата'
                          : tab === 'expense'
                            ? 'Сумма расхода'
                            : 'Сумма перевода'
                }
                value={amount}
                onChange={setAmount}
                asset={asset}
                onAsset={setAsset}
                mode={mode}
                invalid={touched && !amountN}
                check={allowCrypto ? assetCheck : undefined}
              />
            )}

            {allowRef && (
              <div>
                <Label htmlFor="op-ref" hint="необязательно">
                  За какую бумагу
                </Label>
                <Select id="op-ref" value={refAsset} onChange={(e) => setRefAsset(e.target.value)}>
                  <option value="">Не указана</option>
                  {refOptions.map((x) => (
                    <option key={x.isin} value={x.isin}>
                      {x.name ? `${x.name} · ${x.isin}` : x.isin}
                    </option>
                  ))}
                </Select>
              </div>
            )}
            {tab === 'income' && (
              <p className="-mt-2 text-xs text-subtle">
                {isBrokerage ? 'Купоны, дивиденды.' : 'Стейкинг, Earn, airdrop.'} Доход — это прибыль, а не пополнение: он не входит в чистый поток.
                {isBrokerage && ' С бумагой выплата попадёт в её прибыль на вкладке «Прибыль».'}
              </p>
            )}
            {tab === 'expense' && (
              <p className="-mt-2 text-xs text-subtle">
                Комиссия вне сделки, проценты по марже, налог. Расход — это убыток, а не вывод: он не входит в чистый поток.
              </p>
            )}
            {tab === 'exchange' && isBrokerage && (
              <p className="-mt-2 text-xs text-subtle">Покупка облигации: сумма в рублях вместе с НКД. Погашение — продажа бумаг за рубли.</p>
            )}
            {tab === 'tax_refund' && (
              <p className="-mt-2 text-xs text-subtle">Налоговый вычет, возврат НДФЛ. Это прибыль, а не пополнение: возврат не входит в чистый поток.</p>
            )}
            {tab === 'transfer' && !allowCrypto && list.some((a) => a.kind === 'crypto' || a.kind === 'brokerage') && (
              <p className="-mt-2 text-xs text-subtle">
                Монеты — только между криптосчетами, бумаги — только между брокерскими. Иначе — RUB, USD или EUR.
              </p>
            )}

            {allowCost &&
              (costOn ? (
                <div className="animate-fade-in rounded-xl border border-line p-4">
                  <div className="mb-1 flex items-center justify-between">
                    <span className="text-[13px] font-medium text-muted">Цена покупки</span>
                    <button
                      type="button"
                      onClick={() => {
                        setCostOn(false);
                        setCost('');
                      }}
                      className="focus-ring -mr-1 inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-subtle hover:bg-surface-2 hover:text-fg"
                    >
                      <X className="h-3.5 w-3.5" />
                      Убрать
                    </button>
                  </div>
                  <AmountField
                    id="op-cost"
                    label=""
                    value={cost}
                    onChange={setCost}
                    asset={costCurrency}
                    onAsset={(a) => isFiat(a) && setCostCurrency(a)}
                    mode="fiat"
                    invalid={touched && !costN}
                  />
                  <p className="mt-2 text-xs text-subtle">Сколько заплатили за всё количество, если актив куплен в другом месте.</p>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setCostOn(true)}
                  className="focus-ring -mt-1 inline-flex items-center gap-1.5 rounded-md text-[13px] font-medium text-accent hover:underline"
                  title="Без цены покупки она считается по рыночной цене на дату пополнения"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Указать цену покупки
                </button>
              ))}

            {allowFee &&
              (feeOn ? (
                <div className="animate-fade-in rounded-xl border border-line p-4">
                  <div className="mb-1 flex items-center justify-between">
                    <span className="text-[13px] font-medium text-muted">Комиссия</span>
                    <button
                      type="button"
                      onClick={() => {
                        setFeeOn(false);
                        setFee('');
                      }}
                      className="focus-ring -mr-1 inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-subtle hover:bg-surface-2 hover:text-fg"
                    >
                      <X className="h-3.5 w-3.5" />
                      Убрать
                    </button>
                  </div>
                  <AmountField
                    id="op-fee"
                    label=""
                    value={fee}
                    onChange={setFee}
                    asset={feeAsset}
                    onAsset={setFeeAsset}
                    mode={mode}
                    invalid={touched && !feeN}
                    check={feeCheck}
                  />
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    setFeeOn(true);
                    // Broker fees are in money; crypto fees are often in the bought coin.
                    if (isBrokerage) setFeeAsset([asset, boughtAsset].find(isFiat) ?? FIAT_DEFAULT);
                    else setFeeAsset(tab === 'exchange' ? boughtAsset || asset : asset);
                  }}
                  className={cn('focus-ring -mt-1 inline-flex items-center gap-1.5 rounded-md text-[13px] font-medium text-accent hover:underline')}
                >
                  <Plus className="h-3.5 w-3.5" />
                  Добавить комиссию
                </button>
              ))}

            <div>
              <Label htmlFor="op-note" hint="необязательно">
                Комментарий
              </Label>
              <Input
                id="op-note"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder={
                  tab === 'income'
                    ? isBrokerage
                      ? 'Например, купон'
                      : 'Например, стейкинг ETH'
                    : tab === 'tax_refund'
                      ? 'Например, вычет за ИИС'
                      : tab === 'expense'
                        ? 'Например, проценты по марже'
                        : 'Например, зарплата'
                }
                maxLength={200}
              />
            </div>
          </>
        )}

        <ErrorNote text={error} />

        <div className="-mx-6 -mb-4 flex justify-end gap-2 border-t border-line px-6 py-4">
          <Button type="button" variant="ghost" onClick={closeAddOperation}>
            Отмена
          </Button>
          <Button type="submit" variant="primary" loading={busy} disabled={transferImpossible || list.length === 0}>
            {editing ? 'Сохранить' : 'Добавить'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
