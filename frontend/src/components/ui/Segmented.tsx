import type { ReactNode } from 'react';
import { cn } from './cn';

interface Option<T extends string> {
  value: T;
  label: ReactNode;
  disabled?: boolean;
  title?: string;
}

interface Props<T extends string> {
  value: T | null;
  options: Option<T>[];
  onChange: (v: T) => void;
  size?: 'sm' | 'md';
  className?: string;
  ariaLabel?: string;
  fullWidth?: boolean;
}

/** Pill group with one selected option. */
export function Segmented<T extends string>({ value, options, onChange, size = 'sm', className, ariaLabel, fullWidth }: Props<T>) {
  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      className={cn(fullWidth ? 'flex w-full' : 'inline-flex', 'items-center gap-0.5 rounded-lg border border-line bg-surface-2/60 p-0.5', className)}
    >
      {options.map((o) => {
        const active = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={active}
            disabled={o.disabled}
            title={o.title}
            onClick={() => onChange(o.value)}
            className={cn(
              'focus-ring inline-flex items-center justify-center gap-1.5 rounded-md font-medium transition-all duration-150',
              fullWidth && 'flex-auto whitespace-nowrap px-2.5',
              size === 'sm' ? 'h-7 px-2.5 text-[13px]' : 'h-8 px-3.5 text-sm',
              active
                ? 'bg-surface text-fg shadow-sm ring-1 ring-line-strong dark:bg-surface-3'
                : 'text-muted hover:text-fg disabled:hover:text-muted',
              o.disabled && 'cursor-not-allowed opacity-50',
            )}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}
