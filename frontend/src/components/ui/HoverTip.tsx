import type { ReactNode } from 'react';
import { cn } from './cn';

/**
 * Small tooltip on hover and keyboard focus. Content is plain React (no HTML strings).
 * `align` sets the horizontal anchor so tips near the table edge stay inside the card.
 */
export function HoverTip({
  children,
  tip,
  className,
  align = 'center',
  side = 'top',
  focusable = true,
}: {
  children: ReactNode;
  tip: ReactNode;
  className?: string;
  align?: 'center' | 'end' | 'start';
  /** Where the tip opens; use 'bottom' near the top edge (e.g. in the header). */
  side?: 'top' | 'bottom';
  focusable?: boolean;
}) {
  return (
    <span tabIndex={focusable ? 0 : undefined} className={cn('focus-ring group/tip relative inline-flex rounded-md', className)}>
      {children}
      <span
        role="tooltip"
        className={cn(
          'pointer-events-none absolute z-30 whitespace-nowrap rounded-lg border border-line bg-surface px-3 py-2 text-left text-xs font-normal text-muted opacity-0 shadow-pop transition-all duration-150 group-hover/tip:translate-y-0 group-hover/tip:opacity-100 group-focus/tip:translate-y-0 group-focus/tip:opacity-100',
          side === 'top' ? 'bottom-full mb-1.5 translate-y-1' : 'top-full mt-1.5 -translate-y-1',
          align === 'center' && 'left-1/2 -translate-x-1/2',
          align === 'end' && 'right-0',
          align === 'start' && 'left-0',
        )}
      >
        {tip}
      </span>
    </span>
  );
}

/** Two-column rows inside a tooltip: label (muted) and value (strong). */
export function TipRows({ rows }: { rows: [ReactNode, ReactNode][] }) {
  return (
    <span className="grid grid-cols-[auto_auto] gap-x-4 gap-y-1">
      {rows.map(([l, v], i) => (
        <span key={i} className="contents">
          <span>{l}</span>
          <span className="num text-right font-medium text-fg">{v}</span>
        </span>
      ))}
    </span>
  );
}
