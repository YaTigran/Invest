import { addMonths, maxISO, startOfYear } from '../../lib/dates';

export type Preset = '1m' | '3m' | '6m' | 'ytd' | '1y' | 'all';
export type Period = { kind: 'preset'; preset: Preset } | { kind: 'custom'; start: string; end: string };

export const PRESETS: { value: Preset; label: string }[] = [
  { value: '1m', label: '1М' },
  { value: '3m', label: '3М' },
  { value: '6m', label: '6М' },
  { value: 'ytd', label: 'С начала года' },
  { value: '1y', label: '1Г' },
  { value: 'all', label: 'Всё' },
];

/**
 * Resolve a period to dates. Preset starts are clamped to the first
 * operation date, so a young portfolio does not show months of zeros.
 */
export function resolvePeriod(p: Period, today: string, firstOp: string | null): { start: string; end: string } {
  if (p.kind === 'custom') return { start: p.start, end: p.end };
  const end = today;
  let start: string;
  switch (p.preset) {
    case '1m':
      start = addMonths(end, -1);
      break;
    case '3m':
      start = addMonths(end, -3);
      break;
    case '6m':
      start = addMonths(end, -6);
      break;
    case 'ytd':
      start = startOfYear(end);
      break;
    case '1y':
      start = addMonths(end, -12);
      break;
    case 'all':
      start = firstOp ?? end;
      break;
  }
  if (firstOp && firstOp <= end) start = maxISO(start, firstOp);
  if (start > end) start = end;
  return { start, end };
}
