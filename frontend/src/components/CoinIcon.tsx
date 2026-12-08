import { ChartCandlestick, FileText, ChartPie, ScrollText, type LucideIcon } from 'lucide-react';
import { isFiat, isSecurity, type SecurityKind } from '../api/types';
import { CURRENCY_SYMBOL } from '../lib/format';
import { cn } from './ui/cn';

const SECURITY_ICON: Record<SecurityKind, LucideIcon> = {
  bond: ScrollText,
  fund: ChartPie,
  share: ChartCandlestick,
  other: FileText,
};

const SECURITY_KIND_LABEL: Record<SecurityKind, string> = {
  bond: 'Облигация',
  fund: 'Фонд',
  share: 'Акция',
  other: 'Ценная бумага',
};

/** "Облигация", "Фонд", ... ("Ценная бумага" if the kind is not known). */
export function securityKindLabel(kind: SecurityKind | undefined): string {
  return SECURITY_KIND_LABEL[kind ?? 'other'];
}

const base =
  'inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-line bg-gradient-to-b from-surface-3 to-surface-2 font-semibold tracking-tight text-muted';

/**
 * Neutral monogram for an asset (no brand colours: series colours belong to accounts).
 * A security (ISIN) gets a neutral icon by its kind, if known.
 */
export function CoinIcon({ asset, kind, className }: { asset: string; kind?: SecurityKind; className?: string }) {
  if (isSecurity(asset)) {
    const Icon = SECURITY_ICON[kind ?? 'other'];
    return (
      <span className={cn(base, className)}>
        <Icon className="h-3.5 w-3.5" strokeWidth={2} />
      </span>
    );
  }
  const fiat = isFiat(asset);
  const text = fiat ? CURRENCY_SYMBOL[asset] : asset.length <= 4 ? asset : asset.slice(0, 3);
  return (
    <span
      className={cn(
        base,
        fiat ? 'text-[13px]' : text.length >= 4 ? 'text-[8px]' : text.length === 3 ? 'text-[9px]' : 'text-[10px]',
        className,
      )}
    >
      {text}
    </span>
  );
}
