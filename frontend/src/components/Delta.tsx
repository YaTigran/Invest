import { ArrowDownRight, ArrowUpRight } from 'lucide-react';
import { sign } from '../lib/format';
import { cn } from './ui/cn';

/** Signed value in green/red with an arrow icon (colour is never the only cue). */
export function Delta({ value, text, className, icon = true }: { value: string | null; text: string; className?: string; icon?: boolean }) {
  const s = sign(value);
  const Icon = s > 0 ? ArrowUpRight : ArrowDownRight;
  return (
    <span className={cn('inline-flex items-center gap-0.5 num', s > 0 ? 'text-up' : s < 0 ? 'text-down' : 'text-muted', className)}>
      {icon && s !== 0 && <Icon className="h-3.5 w-3.5 shrink-0" strokeWidth={2.25} />}
      {text}
    </span>
  );
}
