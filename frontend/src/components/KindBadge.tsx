import { Banknote, Bitcoin, BriefcaseBusiness, Landmark, type LucideIcon } from 'lucide-react';
import type { Kind } from '../api/types';
import { KIND_LABEL } from '../lib/format';
import { cn } from './ui/cn';

export const KIND_ICON: Record<Kind, LucideIcon> = {
  cash: Banknote,
  crypto: Bitcoin,
  deposit: Landmark,
  brokerage: BriefcaseBusiness,
};

export function KindBadge({ kind, className }: { kind: Kind; className?: string }) {
  const Icon = KIND_ICON[kind];
  return (
    <span
      className={cn(
        'inline-flex h-6 items-center gap-1.5 rounded-md border border-line bg-surface-2 px-2 text-xs font-medium text-muted',
        className,
      )}
    >
      <Icon className="h-3.5 w-3.5" strokeWidth={2} />
      {KIND_LABEL[kind]}
    </span>
  );
}

/** Square icon tile with the account's series colour as a small dot. */
export function AccountAvatar({ kind, color }: { kind: Kind; color?: string }) {
  const Icon = KIND_ICON[kind];
  return (
    <span className="relative inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-line bg-surface-2 text-muted">
      <Icon className="h-4 w-4" strokeWidth={1.8} />
      {color && (
        <span
          className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full ring-2 ring-surface"
          style={{ backgroundColor: color }}
        />
      )}
    </span>
  );
}
