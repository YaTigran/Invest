import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from 'react';
import { CheckCircle2, AlertTriangle, X } from 'lucide-react';
import { cn } from './cn';

type Kind = 'success' | 'error';
interface Item {
  id: number;
  kind: Kind;
  text: string;
}

interface ToastApi {
  success: (text: string) => void;
  error: (text: string) => void;
}

const Ctx = createContext<ToastApi | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Item[]>([]);
  const nextId = useRef(1);

  const remove = useCallback((id: number) => setItems((xs) => xs.filter((x) => x.id !== id)), []);
  const push = useCallback(
    (kind: Kind, text: string) => {
      setItems((xs) => {
        // Do not stack the same error many times (e.g. backend is down).
        if (xs.some((x) => x.text === text)) return xs;
        const id = nextId.current++;
        window.setTimeout(() => remove(id), kind === 'error' ? 6000 : 3500);
        return [...xs.slice(-3), { id, kind, text }];
      });
    },
    [remove],
  );

  const api = useMemo<ToastApi>(
    () => ({ success: (t) => push('success', t), error: (t) => push('error', t) }),
    [push],
  );

  return (
    <Ctx.Provider value={api}>
      {children}
      <div className="pointer-events-none fixed bottom-5 right-5 z-[100] flex w-[360px] flex-col gap-2" aria-live="polite">
        {items.map((t) => (
          <div
            key={t.id}
            role={t.kind === 'error' ? 'alert' : 'status'}
            className="pointer-events-auto flex animate-slide-in items-start gap-3 rounded-xl border border-line bg-surface/95 px-4 py-3 shadow-pop backdrop-blur"
          >
            {t.kind === 'success' ? (
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-up" />
            ) : (
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-down" />
            )}
            <p className={cn('flex-1 text-[13px] leading-5 text-fg')}>{t.text}</p>
            <button
              onClick={() => remove(t.id)}
              className="focus-ring -mr-1 rounded p-0.5 text-subtle hover:text-fg"
              aria-label="Закрыть"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>
    </Ctx.Provider>
  );
}

export function useToast(): ToastApi {
  const v = useContext(Ctx);
  if (!v) throw new Error('useToast outside ToastProvider');
  return v;
}
