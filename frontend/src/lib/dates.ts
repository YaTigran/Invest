// Dates are "YYYY-MM-DD" strings. Parse them as local dates (not UTC).

export function parseISO(s: string): Date {
  const [y, m, d] = s.split('-').map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

export function toISO(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function todayISO(): string {
  return toISO(new Date());
}

/** Add months; clamp the day to the end of the target month. */
export function addMonths(s: string, months: number): string {
  const d = parseISO(s);
  const day = d.getDate();
  const target = new Date(d.getFullYear(), d.getMonth() + months, 1);
  const last = new Date(target.getFullYear(), target.getMonth() + 1, 0).getDate();
  target.setDate(Math.min(day, last));
  return toISO(target);
}

export function startOfYear(s: string): string {
  return `${s.slice(0, 4)}-01-01`;
}

export function maxISO(a: string, b: string): string {
  return a > b ? a : b;
}

const fullFmt = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
const shortFmt = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', year: 'numeric' });
const dmFmt = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short' });
const myFmt = new Intl.DateTimeFormat('ru-RU', { month: 'short', year: '2-digit' });

const clean = (s: string) => s.replace(' г.', '').replace('.', '');

/** "29 ноября 2026". */
export function dateLong(s: string): string {
  return fullFmt.format(parseISO(s)).replace(' г.', '');
}
/** "29 нояб. 2026". */
export function dateShort(s: string): string {
  return shortFmt.format(parseISO(s)).replace(' г.', '');
}
/** Axis label; depends on the span of the chart. */
export function dateAxis(s: string, spanDays: number): string {
  const d = parseISO(s);
  return spanDays > 400 ? clean(myFmt.format(d)) : clean(dmFmt.format(d));
}

export function daysBetween(a: string, b: string): number {
  return Math.round((parseISO(b).getTime() - parseISO(a).getTime()) / 86_400_000);
}
