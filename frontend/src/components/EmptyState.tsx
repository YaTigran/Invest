import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';

export function EmptyState({
  icon: Icon,
  title,
  text,
  action,
  compact,
}: {
  icon: LucideIcon;
  title: string;
  text: ReactNode;
  action?: ReactNode;
  compact?: boolean;
}) {
  return (
    <div className={compact ? 'flex flex-col items-center px-6 py-14 text-center' : 'flex flex-col items-center px-6 py-20 text-center'}>
      <div className="relative mb-5">
        <div className="absolute inset-0 -m-4 rounded-full bg-accent/10 blur-2xl" />
        <div className="relative flex h-14 w-14 items-center justify-center rounded-2xl border border-line bg-gradient-to-b from-surface-2 to-surface shadow-card">
          <Icon className="h-6 w-6 text-accent" strokeWidth={1.75} />
        </div>
      </div>
      <h3 className="text-base font-semibold tracking-tight">{title}</h3>
      <p className="mt-1.5 max-w-sm text-[13px] leading-5 text-muted">{text}</p>
      {action && <div className="mt-6 flex gap-2">{action}</div>}
    </div>
  );
}
