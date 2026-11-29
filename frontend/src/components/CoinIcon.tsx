import { isFiat } from '../api/types';
import { CURRENCY_SYMBOL } from '../lib/format';
import { cn } from './ui/cn';

/** Neutral monogram for an asset (no brand colours: series colours belong to accounts). */
export function CoinIcon({ asset, className }: { asset: string; className?: string }) {
  const fiat = isFiat(asset);
  const text = fiat ? CURRENCY_SYMBOL[asset] : asset.length <= 4 ? asset : asset.slice(0, 3);
  return (
    <span
      className={cn(
        'inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-line bg-gradient-to-b from-surface-3 to-surface-2 font-semibold tracking-tight text-muted',
        fiat ? 'text-[13px]' : text.length >= 4 ? 'text-[8px]' : text.length === 3 ? 'text-[9px]' : 'text-[10px]',
        className,
      )}
    >
      {text}
    </span>
  );
}
