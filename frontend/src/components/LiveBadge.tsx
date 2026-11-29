import { cn } from './ui/cn';
import { timeAgo } from '../lib/format';
import { useNow } from '../lib/useApi';

export function LiveDot({ className, paused }: { className?: string; paused?: boolean }) {
  return (
    <span className={cn('relative inline-flex h-2 w-2', className)} aria-hidden>
      {!paused && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-up opacity-40 [animation-duration:2s]" />}
      <span className={cn('relative inline-flex h-2 w-2 rounded-full', paused ? 'bg-subtle' : 'bg-up')} />
    </span>
  );
}

/** "● Live · обновлено 12 сек назад". `at` is an ISO date-time or ms timestamp. */
export function LiveBadge({ at, refreshing }: { at: string | number | undefined; refreshing?: boolean }) {
  const now = useNow(5000);
  const t = typeof at === 'string' ? Date.parse(at) : at;
  const age = t && Number.isFinite(t) ? Math.max(0, (now - t) / 1000) : undefined;
  const stale = age !== undefined && age > 180;
  return (
    <span className="inline-flex items-center gap-2 text-xs text-subtle" title="Цены обновляются раз в минуту, пока страница открыта">
      <LiveDot paused={stale} />
      <span className="font-medium text-muted">Live</span>
      {age !== undefined && <span className="num">· обновлено {refreshing ? 'сейчас' : timeAgo(age)}</span>}
    </span>
  );
}
