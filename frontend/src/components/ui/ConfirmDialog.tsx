import { useEffect, useState, type ReactNode } from 'react';
import { Button } from './Button';
import { Dialog } from './Dialog';
import { ErrorNote } from './ErrorNote';

interface Props {
  open: boolean;
  title: ReactNode;
  description?: ReactNode;
  confirmLabel?: string;
  onConfirm: () => Promise<void>;
  onClose: () => void;
  /** Extra content under the error, e.g. a link to fix the cause. */
  errorExtra?: (error: Error) => ReactNode;
}

/** Confirm a destructive action. Shows the API error inline and stays open. */
export function ConfirmDialog({ open, title, description, confirmLabel = 'Удалить', onConfirm, onClose, errorExtra }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);

  useEffect(() => {
    if (open) {
      setError(null);
      setBusy(false);
    }
  }, [open]);

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      await onConfirm();
      onClose();
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={title}
      width="w-[440px]"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Отмена
          </Button>
          <Button variant="danger" onClick={run} loading={busy} data-autofocus>
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {description && <div className="text-[13px] leading-5 text-muted">{description}</div>}
        <ErrorNote text={error?.message} />
        {error && errorExtra?.(error)}
      </div>
    </Dialog>
  );
}
