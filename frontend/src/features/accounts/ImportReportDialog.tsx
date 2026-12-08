import { useEffect, useRef, useState } from 'react';
import { CheckCircle2, FileUp, TriangleAlert } from 'lucide-react';
import { api } from '../../api/client';
import type { Account, ImportResult } from '../../api/types';
import { Button } from '../../components/ui/Button';
import { Dialog } from '../../components/ui/Dialog';
import { ErrorNote } from '../../components/ui/ErrorNote';
import { useToast } from '../../components/ui/Toast';
import { useApp } from '../../lib/app';
import { dateShort } from '../../lib/dates';
import { amount as fmtAmount, assetName, assetSymbol, plural } from '../../lib/format';
import { useSecurities } from '../../lib/securities';

/** Upload a broker report (Alfa-Investments XML) into a brokerage account and show the result. */
export function ImportReportDialog({ account, onClose }: { account: Account | null; onClose: () => void }) {
  const { bump } = useApp();
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [file, setFile] = useState<string | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);

  useEffect(() => {
    if (account) {
      setBusy(false);
      setError(null);
      setFile(null);
      setResult(null);
    }
  }, [account]);

  const upload = async (f: File) => {
    if (!account) return;
    setBusy(true);
    setError(null);
    setResult(null);
    setFile(f.name);
    try {
      const r = await api.importAlfa(account.id, f);
      setResult(r);
      if (r.added > 0) {
        toast.success(`Добавлено ${r.added} ${plural(r.added, 'операция', 'операции', 'операций')}`);
        bump();
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={!!account}
      onClose={onClose}
      title="Загрузить отчёт брокера"
      description={account ? `Счёт «${account.name}». Отчёт Альфа-Инвестиций в формате XML.` : undefined}
      width="w-[560px]"
    >
      <div className="space-y-4">
        <input
          ref={input}
          type="file"
          accept=".xml,application/xml,text/xml"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = ''; // the same file can be chosen again
            if (f) void upload(f);
          }}
        />
        <div className="flex items-center gap-3">
          <Button variant={result ? 'secondary' : 'primary'} loading={busy} onClick={() => input.current?.click()} data-autofocus>
            <FileUp className="h-4 w-4" />
            {result ? 'Загрузить ещё файл' : 'Выбрать файл XML'}
          </Button>
          {file && <span className="min-w-0 truncate text-[13px] text-muted">{file}</span>}
        </div>
        <p className="text-xs text-subtle">Повторная загрузка того же или более нового отчёта добавит только новые операции.</p>

        <ErrorNote text={error} />
        {result && <ImportSummary r={result} />}

        <div className="-mx-6 -mb-4 flex justify-end gap-2 border-t border-line px-6 py-4">
          <Button type="button" variant="ghost" onClick={onClose}>
            Закрыть
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function ImportSummary({ r }: { r: ImportResult }) {
  const securities = useSecurities();
  return (
    <div className="animate-fade-in space-y-3">
      <div className="rounded-xl border border-line bg-surface-2/40 p-4">
        <div className="flex items-center gap-2 text-[13px] font-medium">
          <CheckCircle2 className="h-4 w-4 text-up" />
          Отчёт прочитан
        </div>
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 text-[13px]">
          <dt className="text-muted">Добавлено операций</dt>
          <dd className="num font-medium">{r.added}</dd>
          <dt className="text-muted">Уже были загружены</dt>
          <dd className="num font-medium">{r.skipped}</dd>
          <dt className="text-muted">Бумаг в отчёте</dt>
          <dd className="num font-medium">{r.securities}</dd>
          <dt className="text-muted">Период отчёта</dt>
          <dd className="num font-medium">{r.period ? `${dateShort(r.period[0])} — ${dateShort(r.period[1])}` : '—'}</dd>
        </dl>
      </div>

      {r.mismatches.length > 0 && (
        <div role="alert" className="rounded-xl border border-down/30 bg-down/[0.08] p-4">
          <div className="flex items-start gap-2 text-[13px]">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-down" />
            <div>
              <div className="font-medium">Остатки на счёте не совпадают с отчётом</div>
              <div className="mt-0.5 text-xs text-muted">
                Проверьте операции счёта: возможно, часть операций не загружена или записана вручную.
              </div>
            </div>
          </div>
          <table className="mt-3 w-full text-[13px]">
            <thead className="text-xs text-muted">
              <tr>
                <th className="py-1 text-left font-medium">Актив</th>
                <th className="py-1 text-right font-medium">По отчёту</th>
                <th className="py-1 text-right font-medium">На счёте</th>
              </tr>
            </thead>
            <tbody>
              {r.mismatches.map((m) => (
                <tr key={m.asset} className="border-t border-down/20">
                  <td className="max-w-[220px] truncate py-1.5 pr-3" title={m.asset}>
                    {assetName(m.asset, securities.get(m.asset)?.name)}
                  </td>
                  <td className="num py-1.5 text-right">
                    {fmtAmount(m.expected)} {assetSymbol(m.asset)}
                  </td>
                  <td className="num py-1.5 text-right font-medium text-down">
                    {fmtAmount(m.actual)} {assetSymbol(m.asset)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {r.warnings.length > 0 && (
        <div className="rounded-xl border border-warn/30 bg-warn/[0.07] p-4">
          <div className="flex items-center gap-2 text-[13px] font-medium">
            <TriangleAlert className="h-4 w-4 text-warn" />
            {r.warnings.length} {plural(r.warnings.length, 'строка не распознана', 'строки не распознаны', 'строк не распознано')}
          </div>
          <ul className="mt-2 max-h-40 list-disc space-y-1 overflow-auto pl-6 text-xs text-muted">
            {r.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
