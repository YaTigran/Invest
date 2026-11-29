import { AlertCircle } from 'lucide-react';

/** Inline error text from the API (`detail`). */
export function ErrorNote({ text }: { text: string | null | undefined }) {
  if (!text) return null;
  return (
    <div role="alert" className="flex animate-fade-in items-start gap-2.5 rounded-lg border border-down/30 bg-down/[0.08] px-3 py-2.5 text-[13px] leading-5 text-fg">
      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-down" />
      <span>{text}</span>
    </div>
  );
}
