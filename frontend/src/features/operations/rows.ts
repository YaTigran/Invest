import type { Account, Operation } from '../../api/types';

export type Row =
  | { kind: 'single'; op: Operation }
  | { kind: 'transfer'; id: number; date: string; from?: Operation; to?: Operation; note: string };

/**
 * Turn API operations into table rows. Both sides of one transfer
 * (same transfer_id) become one row. Assumption: the withdrawal side is
 * the source account and the deposit side is the target account.
 */
export function buildRows(ops: Operation[]): Row[] {
  const rows: Row[] = [];
  const transfers = new Map<number, Extract<Row, { kind: 'transfer' }>>();
  for (const op of ops) {
    if (op.transfer_id === null) {
      rows.push({ kind: 'single', op });
      continue;
    }
    let r = transfers.get(op.transfer_id);
    if (!r) {
      r = { kind: 'transfer', id: op.id, date: op.date, note: op.note, from: undefined, to: undefined };
      transfers.set(op.transfer_id, r);
      rows.push(r);
    }
    if (op.type === 'withdrawal') r.from = op;
    else r.to = op;
    if (!r.note && op.note) r.note = op.note;
  }
  return rows;
}

export function accountName(accounts: Account[] | undefined, id: string | null | undefined): string {
  if (!id) return '—';
  return accounts?.find((a) => a.id === id)?.name ?? 'Удалённый счёт';
}
