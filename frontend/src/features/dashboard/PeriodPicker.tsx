import { useEffect, useRef, useState } from 'react';
import { CalendarRange } from 'lucide-react';
import { Button } from '../../components/ui/Button';
import { Input, Label } from '../../components/ui/Field';
import { Segmented } from '../../components/ui/Segmented';
import { cn } from '../../components/ui/cn';
import { dateShort } from '../../lib/dates';
import { PRESETS, type Period, type Preset } from './period';

interface Props {
  period: Period;
  onChange: (p: Period) => void;
  range: { start: string; end: string };
  today: string;
  min: string | null;
}

export function PeriodPicker({ period, onChange, range, today, min }: Props) {
  const [open, setOpen] = useState(false);
  const [start, setStart] = useState(range.start);
  const [end, setEnd] = useState(range.end);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open) {
      setStart(range.start);
      setEnd(range.end);
    }
  }, [open, range.start, range.end]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const invalid = !start || !end || start > end;
  const custom = period.kind === 'custom';

  return (
    <div className="flex items-center gap-3">
      <Segmented<Preset>
        ariaLabel="Период"
        value={period.kind === 'preset' ? period.preset : null}
        onChange={(preset) => onChange({ kind: 'preset', preset })}
        options={PRESETS}
      />
      <div ref={box} className="relative">
        <button
          onClick={() => setOpen((o) => !o)}
          className={cn(
            'focus-ring flex h-8 items-center gap-2 rounded-lg border px-3 text-[13px] font-medium transition-colors',
            custom ? 'border-accent/50 bg-accent/10 text-fg' : 'border-line text-muted hover:bg-surface-2 hover:text-fg',
          )}
          aria-expanded={open}
        >
          <CalendarRange className="h-4 w-4" />
          <span className="num">
            {dateShort(range.start)} — {dateShort(range.end)}
          </span>
        </button>
        {open && (
          <div className="absolute right-0 top-10 z-30 w-[300px] animate-pop-in rounded-xl border border-line bg-surface p-4 shadow-pop">
            <p className="mb-3 text-[13px] font-medium">Свой период</p>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <Label htmlFor="p-start">С</Label>
                <Input id="p-start" type="date" value={start} min={min ?? undefined} max={today} onChange={(e) => setStart(e.target.value)} />
              </div>
              <div>
                <Label htmlFor="p-end">По</Label>
                <Input id="p-end" type="date" value={end} min={min ?? undefined} max={today} onChange={(e) => setEnd(e.target.value)} />
              </div>
            </div>
            {start && end && start > end && <p className="mt-2 text-xs text-down">Начало позже конца периода</p>}
            <div className="mt-4 flex justify-end gap-2 border-t border-line pt-3">
              <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>
                Отмена
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={invalid}
                onClick={() => {
                  onChange({ kind: 'custom', start, end });
                  setOpen(false);
                }}
              >
                Применить
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
