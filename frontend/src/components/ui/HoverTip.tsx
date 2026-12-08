import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { cn } from './cn';

const GAP = 6; // px between anchor and tip
const MARGIN = 8; // px min distance from viewport edges

type Side = 'top' | 'bottom';
type Align = 'center' | 'end' | 'start';

/**
 * Small tooltip on hover and keyboard focus. Content is plain React (no HTML strings).
 * The tip renders in a portal with fixed position, so `overflow: hidden` on parents
 * does not clip it. It flips to the other side when there is no room and stays
 * inside the viewport horizontally.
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
  /** Horizontal anchor of the tip relative to the trigger. */
  align?: Align;
  /** Preferred side; the tip flips if it does not fit. */
  side?: Side;
  focusable?: boolean;
}) {
  const id = useId();
  const anchorRef = useRef<HTMLSpanElement>(null);
  const tipRef = useRef<HTMLSpanElement>(null);
  const [hover, setHover] = useState(false);
  const [focus, setFocus] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number; side: Side } | null>(null);
  const open = hover || focus;

  useLayoutEffect(() => {
    if (!open) {
      setPos(null);
      return;
    }
    const update = () => {
      const anchor = anchorRef.current;
      const el = tipRef.current;
      if (!anchor || !el) return;
      const a = anchor.getBoundingClientRect();
      // offset* ignore CSS transforms (the enter animation), unlike getBoundingClientRect.
      const w = el.offsetWidth;
      const h = el.offsetHeight;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const fitsTop = a.top - GAP - h >= MARGIN;
      const fitsBottom = a.bottom + GAP + h <= vh - MARGIN;
      let s: Side = side;
      if (s === 'top' && !fitsTop && fitsBottom) s = 'bottom';
      else if (s === 'bottom' && !fitsBottom && fitsTop) s = 'top';
      const top = s === 'top' ? a.top - GAP - h : a.bottom + GAP;
      let left = align === 'center' ? a.left + a.width / 2 - w / 2 : align === 'end' ? a.right - w : a.left;
      left = Math.max(MARGIN, Math.min(left, vw - MARGIN - w));
      setPos({ top, left, side: s });
    };
    update();
    window.addEventListener('scroll', update, true);
    window.addEventListener('resize', update);
    return () => {
      window.removeEventListener('scroll', update, true);
      window.removeEventListener('resize', update);
    };
  }, [open, side, align]);

  return (
    <span
      ref={anchorRef}
      tabIndex={focusable ? 0 : undefined}
      aria-describedby={open ? id : undefined}
      className={cn('focus-ring group/tip relative inline-flex rounded-md', className)}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onFocus={() => setFocus(true)}
      onBlur={() => setFocus(false)}
    >
      {children}
      {open &&
        createPortal(
          <span
            ref={tipRef}
            id={id}
            role="tooltip"
            style={{ top: pos?.top ?? 0, left: pos?.left ?? 0 }}
            className={cn(
              'pointer-events-none fixed z-[60] whitespace-nowrap rounded-lg border border-line bg-surface px-3 py-2 text-left text-xs font-normal text-muted shadow-pop transition-[opacity,transform] duration-150',
              pos ? 'translate-y-0 opacity-100' : cn('opacity-0', side === 'top' ? 'translate-y-1' : '-translate-y-1'),
            )}
          >
            {tip}
          </span>,
          document.body,
        )}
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
