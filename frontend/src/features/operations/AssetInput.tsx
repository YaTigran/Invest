import { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown } from 'lucide-react';
import { api } from '../../api/client';
import { CURRENCIES, isFiat, isSecurity, type Asset, type Currency } from '../../api/types';
import { Segmented } from '../../components/ui/Segmented';
import { cn } from '../../components/ui/cn';
import { CURRENCY_NAME } from '../../lib/format';
import { useSecurities } from '../../lib/securities';

/**
 * Which assets an amount field takes:
 *   fiat:     RUB / USD / EUR only (pills);
 *   crypto:   fiat and crypto symbols (crypto account);
 *   security: fiat and securities by ISIN (brokerage account).
 */
export type AssetMode = 'fiat' | 'crypto' | 'security';

/** Is the asset allowed in the mode? A partly typed ISIN is not allowed. */
export function assetAllowed(mode: AssetMode, a: Asset): boolean {
  if (isFiat(a)) return true;
  if (mode === 'fiat') return false;
  return mode === 'security' ? isSecurity(a) : !isSecurity(a);
}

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
  /** Crypto: price in USD. Security: name and price in RUB for 1 piece. */
  | { status: 'ok'; priceUsd: string | null; priceRub?: string | null; name?: string | null }
  | { status: 'bad' }
  /** Security mode: the text is not a valid ISIN (no request is made). */
  | { status: 'invalid' }
  | { status: 'error'; message: string };

type Hit = { ok: boolean; priceUsd: string | null; priceRub?: string | null; name?: string | null; at: number };
const cache = new Map<string, Hit>();

function fromHit(h: Hit): CheckState {
  return h.ok ? { status: 'ok', priceUsd: h.priceUsd, priceRub: h.priceRub, name: h.name } : { status: 'bad' };
}

/**
 * Validate an asset: a crypto symbol with /api/prices/check, a security (ISIN)
 * with /api/securities/check. Fiat needs no check.
 */
export function useAssetCheck(asset: Asset, enabled: boolean, mode: AssetMode = 'crypto'): CheckState {
  const [state, setState] = useState<CheckState>({ status: 'idle' });
  useEffect(() => {
    if (!enabled || !asset || mode === 'fiat') return setState({ status: 'idle' });
    if (isFiat(asset)) return setState({ status: 'fiat' });
    const security = isSecurity(asset);
    if (mode === 'security' && !security) return setState({ status: 'invalid' });
    const key = `${security ? 's' : 'c'}:${asset}`;
    const hit = cache.get(key);
    if (hit && Date.now() - hit.at < 60_000) return setState(fromHit(hit));
    setState({ status: 'checking' });
    const ctrl = new AbortController();
    const t = window.setTimeout(() => {
      const request: Promise<Hit> = security
        ? api.checkSecurity(asset, ctrl.signal).then((r) => ({ ok: r.ok, priceUsd: null, priceRub: r.price, name: r.name, at: Date.now() }))
        : api.checkAsset(asset, ctrl.signal).then((r) => ({ ok: r.ok, priceUsd: r.price_usd, at: Date.now() }));
      request
        .then((h) => {
          cache.set(key, h);
          setState(fromHit(h));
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
  }, [asset, enabled, mode]);
  return state;
}

// ---- Picker ----

interface Props {
  id?: string;
  value: Asset;
  onChange: (a: Asset) => void;
  /** fiat: RUB/USD/EUR pills. crypto / security: combobox. */
  mode: AssetMode;
  invalid?: boolean;
}

export function AssetPicker({ id, value, onChange, mode, invalid }: Props) {
  if (mode === 'fiat') {
    return (
      <Segmented<Currency>
        ariaLabel="Валюта"
        value={isFiat(value) ? value : null}
        onChange={onChange}
        options={CURRENCIES.map((c) => ({ value: c, label: c }))}
      />
    );
  }
  return <AssetCombobox id={id} value={value} onChange={onChange} invalid={invalid} security={mode === 'security'} />;
}

type Option = { asset: string; name: string; group: string };

function AssetCombobox({
  id,
  value,
  onChange,
  invalid,
  security,
}: {
  id?: string;
  value: Asset;
  onChange: (a: Asset) => void;
  invalid?: boolean;
  security: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const known = useSecurities();

  const options = useMemo(() => {
    const fiat = CURRENCIES.map((c) => ({ asset: c, name: CURRENCY_NAME[c], group: 'Фиат' }));
    const all: Option[] = security
      ? [...[...known.values()].map((s) => ({ asset: s.isin, name: s.name, group: 'Ценные бумаги' })), ...fiat]
      : [...COMMON_CRYPTO.map((a) => ({ asset: a, name: CRYPTO_NAME[a] ?? '', group: 'Криптовалюта' })), ...fiat];
    const q = value.trim();
    // Show the full list while the value is one of the options (user just opened it).
    if (!q || all.some((o) => o.asset === q)) return all;
    const f = all.filter((o) => o.asset.startsWith(q) || o.name.toUpperCase().includes(q));
    if (!f.some((o) => o.asset === q))
      f.push(security ? { asset: q, name: 'Другая бумага', group: 'ISIN' } : { asset: q, name: 'Другая монета', group: 'Свой символ' });
    return f;
  }, [value, security, known]);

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
    <div ref={box} className={cn('relative shrink-0', security ? 'w-[176px]' : 'w-[132px]')}>
      <input
        id={id}
        role="combobox"
        aria-expanded={open}
        aria-autocomplete="list"
        autoComplete="off"
        spellCheck={false}
        value={value}
        placeholder={security ? 'ISIN' : 'BTC'}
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
          className={cn(
            'absolute right-0 top-10 z-50 max-h-64 animate-pop-in overflow-auto rounded-xl border border-line bg-surface p-1 shadow-pop',
            security ? 'w-[340px]' : 'w-[220px]',
          )}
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
                <span className={cn('font-semibold', security ? 'num w-[104px] shrink-0 text-xs' : 'w-12')}>{o.asset}</span>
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
