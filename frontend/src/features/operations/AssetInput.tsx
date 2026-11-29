import { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown } from 'lucide-react';
import { api } from '../../api/client';
import { CURRENCIES, isFiat, type Asset, type Currency } from '../../api/types';
import { Segmented } from '../../components/ui/Segmented';
import { cn } from '../../components/ui/cn';
import { CURRENCY_NAME } from '../../lib/format';

export const COMMON_CRYPTO = ['BTC', 'ETH', 'USDT', 'USDC', 'SOL', 'TON', 'BNB', 'XRP', 'DOGE', 'TRX'];
const CRYPTO_NAME: Record<string, string> = {
  BTC: 'Bitcoin',
  ETH: 'Ethereum',
  USDT: 'Tether',
  USDC: 'USD Coin',
  SOL: 'Solana',
  TON: 'Toncoin',
  BNB: 'BNB',
  XRP: 'XRP',
  DOGE: 'Dogecoin',
  TRX: 'TRON',
};

export function cleanSymbol(s: string): string {
  return s.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 12);
}

// ---- Symbol check (debounced, cached) ----

export type CheckState =
  | { status: 'idle' }
  | { status: 'fiat' }
  | { status: 'checking' }
  | { status: 'ok'; priceUsd: string | null }
  | { status: 'bad' }
  | { status: 'error'; message: string };

const cache = new Map<string, { ok: boolean; priceUsd: string | null; at: number }>();

/** Validate a crypto symbol with /api/prices/check. Fiat needs no check. */
export function useAssetCheck(asset: Asset, enabled: boolean): CheckState {
  const [state, setState] = useState<CheckState>({ status: 'idle' });
  useEffect(() => {
    if (!enabled || !asset) return setState({ status: 'idle' });
    if (isFiat(asset)) return setState({ status: 'fiat' });
    const hit = cache.get(asset);
    if (hit && Date.now() - hit.at < 60_000) {
      return setState(hit.ok ? { status: 'ok', priceUsd: hit.priceUsd } : { status: 'bad' });
    }
    setState({ status: 'checking' });
    const ctrl = new AbortController();
    const t = window.setTimeout(() => {
      api
        .checkAsset(asset, ctrl.signal)
        .then((r) => {
          cache.set(asset, { ok: r.ok, priceUsd: r.price_usd, at: Date.now() });
          setState(r.ok ? { status: 'ok', priceUsd: r.price_usd } : { status: 'bad' });
        })
        .catch((e: Error) => {
          if (e.name === 'AbortError') return;
          setState({ status: 'error', message: e.message });
        });
    }, 400);
    return () => {
      window.clearTimeout(t);
      ctrl.abort();
    };
  }, [asset, enabled]);
  return state;
}

// ---- Picker ----

interface Props {
  id?: string;
  value: Asset;
  onChange: (a: Asset) => void;
  /** false: fiat only (RUB/USD/EUR pills). true: combobox with crypto. */
  allowCrypto: boolean;
  invalid?: boolean;
}

export function AssetPicker({ id, value, onChange, allowCrypto, invalid }: Props) {
  if (!allowCrypto) {
    return (
      <Segmented<Currency>
        ariaLabel="Валюта"
        value={isFiat(value) ? value : null}
        onChange={onChange}
        options={CURRENCIES.map((c) => ({ value: c, label: c }))}
      />
    );
  }
  return <AssetCombobox id={id} value={value} onChange={onChange} invalid={invalid} />;
}

function AssetCombobox({ id, value, onChange, invalid }: { id?: string; value: Asset; onChange: (a: Asset) => void; invalid?: boolean }) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);

  const options = useMemo(() => {
    const all: { asset: string; name: string; group: string }[] = [
      ...COMMON_CRYPTO.map((a) => ({ asset: a, name: CRYPTO_NAME[a] ?? '', group: 'Криптовалюта' })),
      ...CURRENCIES.map((c) => ({ asset: c, name: CURRENCY_NAME[c], group: 'Фиат' })),
    ];
    const q = value.trim();
    // Show the full list while the value is one of the options (user just opened it).
    if (!q || all.some((o) => o.asset === q)) return all;
    const f = all.filter((o) => o.asset.startsWith(q) || o.name.toUpperCase().includes(q));
    if (!f.some((o) => o.asset === q)) f.push({ asset: q, name: 'Другая монета', group: 'Свой символ' });
    return f;
  }, [value]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);

  useEffect(() => {
    const i = options.findIndex((o) => o.asset === value);
    setActive(i >= 0 ? i : 0);
  }, [options, value, open]);

  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-i="${active}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  const pick = (a: string) => {
    onChange(a);
    setOpen(false);
  };

  return (
    <div ref={box} className="relative w-[132px] shrink-0">
      <input
        id={id}
        role="combobox"
        aria-expanded={open}
        aria-autocomplete="list"
        autoComplete="off"
        spellCheck={false}
        value={value}
        placeholder="BTC"
        onFocus={(e) => {
          e.target.select();
          setOpen(true);
        }}
        onClick={() => setOpen(true)}
        onChange={(e) => {
          onChange(cleanSymbol(e.target.value));
          setOpen(true);
        }}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') {
            e.preventDefault();
            setOpen(true);
            setActive((i) => Math.min(options.length - 1, i + 1));
          } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            setActive((i) => Math.max(0, i - 1));
          } else if (e.key === 'Enter' && open) {
            e.preventDefault();
            if (options[active]) pick(options[active].asset);
          } else if (e.key === 'Escape' && open) {
            e.stopPropagation();
            e.nativeEvent.stopImmediatePropagation();
            setOpen(false);
          } else if (e.key === 'Tab') {
            setOpen(false);
          }
        }}
        className={cn(
          'num h-9 w-full rounded-lg border border-line bg-surface-2/60 pl-3 pr-8 text-sm font-semibold uppercase tracking-wide text-fg placeholder:font-normal placeholder:text-subtle transition-colors hover:border-line-strong focus:border-accent/70 focus:bg-surface-2 focus:outline-none focus:ring-2 focus:ring-accent/20',
          invalid && 'border-down/70',
        )}
      />
      <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-subtle" />
      {open && (
        <ul
          ref={list}
          role="listbox"
          className="absolute right-0 top-10 z-50 max-h-64 w-[220px] animate-pop-in overflow-auto rounded-xl border border-line bg-surface p-1 shadow-pop"
        >
          {options.map((o, i) => (
            <li key={o.asset}>
              {(i === 0 || options[i - 1].group !== o.group) && (
                <div className="px-2.5 pb-1 pt-2 text-[11px] font-medium uppercase tracking-wide text-subtle">{o.group}</div>
              )}
              <button
                type="button"
                data-i={i}
                role="option"
                aria-selected={o.asset === value}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => pick(o.asset)}
                onMouseEnter={() => setActive(i)}
                className={cn(
                  'flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-[13px]',
                  i === active ? 'bg-surface-2' : '',
                )}
              >
                <span className="w-12 font-semibold">{o.asset}</span>
                <span className="flex-1 truncate text-muted">{o.name}</span>
                {o.asset === value && <Check className="h-4 w-4 text-accent" strokeWidth={2.5} />}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
