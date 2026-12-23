"""SQLite storage for sub-accounts and operations.

The database stores raw operations. Domain objects (CashAccount, Portfolio) are
built from them on each read. All validation (for example, no negative balance)
is done by the domain objects before a change is saved.
"""

from __future__ import annotations

import functools
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterator

from invest.accounts import (
    BrokerageAccount,
    CashAccount,
    CryptoAccount,
    Deposit,
    Exchange,
    Expense,
    Income,
    LedgerAccount,
    Operation,
    SubAccount,
    SubAccountKind,
    TaxRefund,
    Withdrawal,
)
from invest.money import Asset, Money, normalize_asset
from invest.portfolio import Portfolio

SCHEMA_VERSION = 6

OPERATIONS_TABLE = """
CREATE TABLE operations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      TEXT NOT NULL REFERENCES accounts(id),
    type            TEXT NOT NULL CHECK (type IN ('deposit', 'withdrawal', 'exchange', 'income', 'tax_refund', 'expense')),
    date            TEXT NOT NULL,
    amount          TEXT NOT NULL,
    currency        TEXT NOT NULL,
    bought_amount   TEXT,
    bought_currency TEXT,
    fee_amount      TEXT,
    fee_currency    TEXT,
    counterparty    TEXT REFERENCES accounts(id),
    transfer_id     INTEGER,
    note            TEXT NOT NULL DEFAULT '',
    cost_amount     TEXT,
    cost_currency   TEXT,
    external_id     TEXT,
    accrued_amount  TEXT,
    accrued_currency TEXT,
    ref_asset       TEXT
);
"""

# Indexes of the operations table (created again with the table on migration).
OPERATIONS_INDEXES = """
CREATE INDEX operations_account ON operations(account_id, date, id);
CREATE UNIQUE INDEX operations_external ON operations(external_id) WHERE external_id IS NOT NULL;
"""

# Names of securities (ISIN -> name), filled by imports. Not needed for the calculation.
SECURITIES_TABLE = """
CREATE TABLE IF NOT EXISTS securities (
    isin TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'other',
    coupon_formula_fallback TEXT
);
"""

SCHEMA = """
CREATE TABLE accounts (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    kind       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
""" + OPERATIONS_TABLE + OPERATIONS_INDEXES + SECURITIES_TABLE

ACCOUNT_CLASSES: dict[SubAccountKind, type[LedgerAccount]] = {
    SubAccountKind.CASH: CashAccount,
    SubAccountKind.CRYPTO: CryptoAccount,
    SubAccountKind.BROKERAGE: BrokerageAccount,
}
SUPPORTED_KINDS = set(ACCOUNT_CLASSES)


class StorageError(ValueError):
    """Business error: the change is not allowed."""


class NotFound(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class AccountRow:
    id: str
    name: str
    kind: SubAccountKind


@dataclass(frozen=True, slots=True)
class OperationRow:
    id: int
    account_id: str
    type: str
    date: date
    amount: Decimal
    currency: Asset
    bought_amount: Decimal | None
    bought_currency: Asset | None
    fee_amount: Decimal | None
    fee_currency: Asset | None
    counterparty: str | None
    transfer_id: int | None
    note: str
    cost_amount: Decimal | None = None
    cost_currency: Asset | None = None
    external_id: str | None = None
    accrued_amount: Decimal | None = None
    accrued_currency: Asset | None = None
    ref_asset: Asset | None = None


@dataclass(frozen=True, slots=True)
class SecurityRow:
    isin: str
    name: str
    kind: str
    coupon_formula_fallback: str | None = None


@dataclass(frozen=True, slots=True)
class ImportStats:
    added: int    # new operations saved
    skipped: int  # operations with an external id that is already in the database
    enriched: int = 0  # already saved operations that got accrued interest or a source security


def _locked(method):
    """Run the method under the storage lock: one connection is shared by threads."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class Storage:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        # One connection; FastAPI sync endpoints run in a thread pool, so allow
        # use from other threads. Writes are short and serialised by SQLite.
        self._lock = threading.RLock()
        # Grows after each committed write. Caches built from operations compare it.
        self.revision = 0
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._migrate()
        self._conn.execute("PRAGMA foreign_keys = ON")

    def _migrate(self) -> None:
        """Create the schema or bring an old database to SCHEMA_VERSION."""
        c = self._conn
        version = c.execute("PRAGMA user_version").fetchone()[0]
        has_tables = c.execute("SELECT 1 FROM sqlite_master WHERE name = 'operations'").fetchone()
        if not has_tables:
            c.executescript(f"BEGIN; {SCHEMA} PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;")
            return
        if version >= SCHEMA_VERSION:
            return
        if self.path != ":memory:":
            # Keep a copy of the old database before the change.
            backup = Path(f"{self.path}.bak-v{version}")
            if not backup.exists():
                c.execute("VACUUM INTO ?", (str(backup),))
        if version == 4:
            # v4 -> v5: accrued interest of a deal and the source security of an income. New columns only.
            c.executescript(
                "BEGIN;"
                "ALTER TABLE operations ADD COLUMN accrued_amount TEXT;"
                "ALTER TABLE operations ADD COLUMN accrued_currency TEXT;"
                "ALTER TABLE operations ADD COLUMN ref_asset TEXT;"
                "ALTER TABLE securities ADD COLUMN coupon_formula_fallback TEXT;"
                f"PRAGMA user_version = {SCHEMA_VERSION};"
                "COMMIT;"
            )
        elif version == 5:
            c.executescript(
                "BEGIN;"
                "ALTER TABLE securities ADD COLUMN coupon_formula_fallback TEXT;"
                f"PRAGMA user_version = {SCHEMA_VERSION};"
                "COMMIT;"
            )
        elif version < 4:
            # v1 -> v2: income type and fee columns. v2 -> v3: tax_refund type.
            # v3 -> v4: expense type, deposit cost, external id, securities table. v4 -> v5: see above.
            # SQLite cannot change a CHECK, so the table is created again and the rows are copied.
            cols = "id, account_id, type, date, amount, currency, bought_amount, bought_currency, counterparty, transfer_id, note"
            if version >= 2:
                cols += ", fee_amount, fee_currency"
            c.execute("PRAGMA foreign_keys = OFF")
            c.executescript(
                "BEGIN;"
                "ALTER TABLE operations RENAME TO operations_old;"
                + OPERATIONS_TABLE
                + f"INSERT INTO operations ({cols}) SELECT {cols} FROM operations_old;"
                "DROP TABLE operations_old;"
                "DROP INDEX IF EXISTS operations_account;"
                + OPERATIONS_INDEXES
                + SECURITIES_TABLE
                + f"PRAGMA user_version = {SCHEMA_VERSION};"
                "COMMIT;"
            )

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")
            self.revision += 1

    # --- accounts -----------------------------------------------------------

    @_locked
    def list_accounts(self) -> list[AccountRow]:
        rows = self._conn.execute("SELECT id, name, kind FROM accounts ORDER BY created_at, rowid")
        return [AccountRow(r["id"], r["name"], SubAccountKind(r["kind"])) for r in rows]

    @_locked
    def get_account(self, account_id: str) -> AccountRow:
        r = self._conn.execute("SELECT id, name, kind FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if r is None:
            raise NotFound(f"Счёт {account_id!r} не найден")
        return AccountRow(r["id"], r["name"], SubAccountKind(r["kind"]))

    @_locked
    def create_account(self, name: str, kind: SubAccountKind | str) -> AccountRow:
        kind = SubAccountKind(kind)
        name = name.strip()
        if not name:
            raise StorageError("Название счёта не может быть пустым")
        if kind not in SUPPORTED_KINDS:
            raise StorageError(f"Тип счёта {kind} пока не поддерживается")
        account_id = f"{kind}-{uuid.uuid4().hex[:8]}"
        with self._tx() as c:
            c.execute("INSERT INTO accounts (id, name, kind) VALUES (?, ?, ?)", (account_id, name, kind.value))
        return AccountRow(account_id, name, kind)

    @_locked
    def rename_account(self, account_id: str, name: str) -> AccountRow:
        name = name.strip()
        if not name:
            raise StorageError("Название счёта не может быть пустым")
        with self._tx() as c:
            cur = c.execute("UPDATE accounts SET name = ? WHERE id = ?", (name, account_id))
            if cur.rowcount == 0:
                raise NotFound(f"Счёт {account_id!r} не найден")
        return self.get_account(account_id)

    @_locked
    def delete_account(self, account_id: str) -> None:
        with self._tx() as c:
            self.get_account(account_id)
            used = c.execute(
                "SELECT 1 FROM operations WHERE account_id = ? OR counterparty = ? LIMIT 1",
                (account_id, account_id),
            ).fetchone()
            if used:
                raise StorageError("У счёта есть операции. Сначала удалите их.")
            c.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    # --- operations ---------------------------------------------------------

    @_locked
    def list_operations(self, account_id: str | None = None) -> list[OperationRow]:
        sql = "SELECT * FROM operations"
        args: tuple = ()
        if account_id is not None:
            sql += " WHERE account_id = ?"
            args = (account_id,)
        sql += " ORDER BY date DESC, id DESC"
        return [_op_row(r) for r in self._conn.execute(sql, args)]

    @_locked
    def add_deposit(self, account_id: str, on: date, amount: Money, note: str = "") -> list[OperationRow]:
        return self.add_operation(account_id, Deposit(on, amount, None, note))

    @_locked
    def add_withdrawal(
        self, account_id: str, on: date, amount: Money, note: str = "", fee: Money | None = None
    ) -> list[OperationRow]:
        return self.add_operation(account_id, Withdrawal(on, amount, None, note, fee))

    @_locked
    def add_exchange(
        self, account_id: str, on: date, sold: Money, bought: Money, note: str = "", fee: Money | None = None
    ) -> list[OperationRow]:
        return self.add_operation(account_id, Exchange(on, sold, bought, note, fee))

    @_locked
    def add_income(self, account_id: str, on: date, amount: Money, note: str = "") -> list[OperationRow]:
        return self.add_operation(account_id, Income(on, amount, note))

    @_locked
    def add_tax_refund(self, account_id: str, on: date, amount: Money, note: str = "") -> list[OperationRow]:
        return self.add_operation(account_id, TaxRefund(on, amount, note))

    @_locked
    def add_expense(self, account_id: str, on: date, amount: Money, note: str = "") -> list[OperationRow]:
        return self.add_operation(account_id, Expense(on, amount, note))

    @_locked
    def import_operations(self, account_id: str, items: list[tuple[str, Operation]]) -> ImportStats:
        """Save imported operations `(external_id, operation)` in the given order.

        Operations whose external id is already in the database are skipped, so the
        same report (or an overlapping one) can be imported again. All new operations
        are saved in one transaction; the whole account history is checked once.
        """
        ids = [ext for ext, _ in items]
        if len(set(ids)) != len(ids):
            raise StorageError("В импорте повторяются идентификаторы операций")
        with self._tx() as c:
            self.get_account(account_id)
            known = {
                r["external_id"]: r["account_id"]
                for r in c.execute("SELECT external_id, account_id FROM operations WHERE external_id IS NOT NULL")
            }
            other = {known[e] for e in ids if e in known and known[e] != account_id}
            if other:
                raise StorageError(f"Эти операции уже загружены в другой счёт: {', '.join(sorted(other))}")
            new = [(ext, op) for ext, op in items if ext not in known]
            for ext, op in new:
                if getattr(op, "source", None) or getattr(op, "destination", None):
                    raise StorageError("Импорт не поддерживает переводы между счетами")
                op_id = self._insert(c, account_id, op)
                c.execute("UPDATE operations SET external_id = ? WHERE id = ?", (ext, op_id))
            # Already imported operations: fill only the empty extra fields (accrued interest,
            # source security). Amounts and dates are not changed, also if the user edited them.
            enriched = 0
            for ext, op in items:
                if ext not in known:
                    continue
                accrued = getattr(op, "accrued", None)
                ref = getattr(op, "asset", None)
                if accrued is not None:
                    enriched += c.execute(
                        "UPDATE operations SET accrued_amount = ?, accrued_currency = ?"
                        " WHERE external_id = ? AND type = 'exchange' AND accrued_amount IS NULL",
                        (str(accrued.amount), str(accrued.currency), ext),
                    ).rowcount
                if ref is not None:
                    enriched += c.execute(
                        "UPDATE operations SET ref_asset = ? WHERE external_id = ? AND type = 'income' AND ref_asset IS NULL",
                        (ref, ext),
                    ).rowcount
            if new or enriched:
                self._check_accounts({account_id})
        return ImportStats(added=len(new), skipped=len(items) - len(new), enriched=enriched)

    # --- securities ---------------------------------------------------------

    @_locked
    def save_securities(self, securities: list[SecurityRow]) -> None:
        """Add or update names of securities."""
        with self._tx() as c:
            c.executemany(
                "INSERT INTO securities (isin, name, kind, coupon_formula_fallback) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(isin) DO UPDATE SET name = excluded.name, kind = excluded.kind,"
                " coupon_formula_fallback = COALESCE(excluded.coupon_formula_fallback, securities.coupon_formula_fallback)",
                [(sec.isin, sec.name, sec.kind, sec.coupon_formula_fallback) for sec in securities],
            )

    @_locked
    def list_securities(self) -> list[SecurityRow]:
        rows = self._conn.execute("SELECT isin, name, kind, coupon_formula_fallback FROM securities ORDER BY name")
        return [SecurityRow(r["isin"], r["name"], r["kind"], r["coupon_formula_fallback"]) for r in rows]

    @_locked
    def set_security_formula(self, isin: str, formula: str | None) -> None:
        with self._tx() as c:
            cur = c.execute("UPDATE securities SET coupon_formula_fallback = ? WHERE isin = ?", (formula, isin))
            if cur.rowcount == 0:
                raise NotFound(f"Бумага {isin!r} не найдена")

    @_locked
    def add_operation(self, account_id: str, op: Operation) -> list[OperationRow]:
        """Check one operation against the account history and save it."""
        if getattr(op, "source", None) or getattr(op, "destination", None):
            raise StorageError("Для переводов между счетами используйте add_transfer")
        with self._tx() as c:
            self._check_new(account_id, op)
            op_id = self._insert(c, account_id, op)
        return [self._get_op(op_id)]

    @_locked
    def add_transfer(self, from_id: str, to_id: str, on: date, amount: Money, note: str = "") -> list[OperationRow]:
        if from_id == to_id:
            raise StorageError("Нельзя перевести на тот же счёт")
        with self._tx() as c:
            self._check_new(from_id, Withdrawal(on, amount, to_id, note))
            self._check_new(to_id, Deposit(on, amount, from_id, note))
            out_id = self._insert(c, from_id, Withdrawal(on, amount, to_id, note))
            in_id = self._insert(c, to_id, Deposit(on, amount, from_id, note))
            c.execute("UPDATE operations SET transfer_id = ? WHERE id IN (?, ?)", (out_id, out_id, in_id))
        return [self._get_op(out_id), self._get_op(in_id)]

    @_locked
    def update_operation(self, op_id: int, account_id: str, op: Operation) -> list[OperationRow]:
        """Replace a simple operation (not a transfer). The id stays, so the order
        of operations inside a day does not change."""
        with self._tx() as c:
            old = self._get_op(op_id)
            if old.transfer_id is not None:
                raise StorageError("Это перевод между счетами: измените его как перевод")
            if getattr(op, "source", None) or getattr(op, "destination", None):
                raise StorageError("Операцию нельзя превратить в перевод: удалите её и создайте перевод")
            self.get_account(account_id)
            self._update(c, op_id, account_id, op)
            self._check_accounts({old.account_id, account_id})
        return [self._get_op(op_id)]

    @_locked
    def update_transfer(
        self, op_id: int, from_id: str, to_id: str, on: date, amount: Money, note: str = ""
    ) -> list[OperationRow]:
        """Replace both sides of a transfer. `op_id` is the id of either side."""
        if from_id == to_id:
            raise StorageError("Нельзя перевести на тот же счёт")
        with self._tx() as c:
            old = self._get_op(op_id)
            if old.transfer_id is None:
                raise StorageError("Это не перевод: перевод можно создать только новой операцией")
            sides = {r.type: r for r in (self._get_op(i) for i in self._transfer_ids(old.transfer_id))}
            out, inc = sides["withdrawal"], sides["deposit"]
            self.get_account(from_id)
            self.get_account(to_id)
            self._update(c, out.id, from_id, Withdrawal(on, amount, to_id, note))
            self._update(c, inc.id, to_id, Deposit(on, amount, from_id, note))
            self._check_accounts({out.account_id, inc.account_id, from_id, to_id})
        return [self._get_op(out.id), self._get_op(inc.id)]

    def _transfer_ids(self, transfer_id: int) -> list[int]:
        return [r["id"] for r in self._conn.execute("SELECT id FROM operations WHERE transfer_id = ?", (transfer_id,))]

    def _check_accounts(self, account_ids: set[str]) -> None:
        """Check the whole history of the accounts; raise StorageError (and roll back) if it breaks."""
        for account_id in account_ids:
            acc = self.get_account(account_id)
            try:
                self._build_account(acc)
            except StorageError:
                raise
            except ValueError as e:
                raise StorageError(_humanize(e, acc.kind)) from e

    @_locked
    def delete_operation(self, op_id: int) -> None:
        with self._tx() as c:
            op = self._get_op(op_id)
            if op.transfer_id is not None:
                ids = [r["id"] for r in c.execute("SELECT id FROM operations WHERE transfer_id = ?", (op.transfer_id,))]
            else:
                ids = [op_id]
            affected = {
                r["account_id"]
                for r in c.execute(f"SELECT account_id FROM operations WHERE id IN ({','.join('?' * len(ids))})", ids)
            }
            c.executemany("DELETE FROM operations WHERE id = ?", [(i,) for i in ids])
            # Check that the remaining history is still valid (no negative balance).
            for account_id in affected:
                try:
                    self._build_account(self.get_account(account_id))
                except ValueError as e:
                    raise StorageError(f"Нельзя удалить: баланс станет отрицательным ({e})") from e

    # --- domain -------------------------------------------------------------

    @_locked
    def load_portfolio(self, name: str = "Портфель") -> Portfolio:
        return Portfolio(name, [self._build_account(a) for a in self.list_accounts()])

    @_locked
    def ordered_operations(self) -> list[tuple[str, Operation]]:
        """All operations of the portfolio in time order: (account_id, operation).

        Inside one day the order is the order of input. For a transfer the
        withdrawal is saved first, so it comes before the deposit.
        """
        rows = self._conn.execute("SELECT * FROM operations ORDER BY date, id").fetchall()
        return [(r["account_id"], _to_domain(_op_row(r))) for r in rows]

    @_locked
    def first_operation_date(self) -> date | None:
        r = self._conn.execute("SELECT MIN(date) AS d FROM operations").fetchone()
        return date.fromisoformat(r["d"]) if r["d"] else None

    def _build_account(self, acc: AccountRow, extra=()) -> SubAccount:
        cls = ACCOUNT_CLASSES.get(acc.kind)
        if cls is None:
            raise StorageError(f"Тип счёта {acc.kind} пока не поддерживается")
        rows = self._conn.execute(
            "SELECT * FROM operations WHERE account_id = ? ORDER BY date, id", (acc.id,)
        ).fetchall()
        account = cls(acc.id, acc.name)
        # Add all operations at once: the domain checks balances on the whole history.
        account.add(*[_to_domain(_op_row(r)) for r in rows], *extra)
        return account

    def _check_new(self, account_id: str, op: Operation) -> None:
        acc = self.get_account(account_id)
        try:
            self._build_account(acc, extra=[op])
        except StorageError:
            raise
        except ValueError as e:
            raise StorageError(_humanize(e, acc.kind)) from e

    _COLUMNS = (
        "account_id", "type", "date", "amount", "currency", "bought_amount", "bought_currency",
        "fee_amount", "fee_currency", "counterparty", "note", "cost_amount", "cost_currency",
        "accrued_amount", "accrued_currency", "ref_asset",
    )

    @staticmethod
    def _row_values(account_id: str, op: Operation) -> tuple:
        """Column values (in `_COLUMNS` order) for a domain operation."""
        if isinstance(op, Exchange):
            type_, main, bought, counterparty = "exchange", op.sold, op.bought, None
        elif isinstance(op, Deposit):
            type_, main, bought, counterparty = "deposit", op.amount, None, op.source
        elif isinstance(op, Withdrawal):
            type_, main, bought, counterparty = "withdrawal", op.amount, None, op.destination
        elif isinstance(op, Income):
            type_, main, bought, counterparty = "income", op.amount, None, None
        elif isinstance(op, TaxRefund):
            type_, main, bought, counterparty = "tax_refund", op.amount, None, None
        elif isinstance(op, Expense):
            type_, main, bought, counterparty = "expense", op.amount, None, None
        else:  # pragma: no cover
            raise TypeError(f"Unknown operation {op!r}")
        fee = getattr(op, "fee", None)
        cost = getattr(op, "cost", None)
        accrued = getattr(op, "accrued", None)
        ref = getattr(op, "asset", None) if isinstance(op, Income) else None
        return (
            account_id,
            type_,
            op.date.isoformat(),
            str(main.amount),
            str(main.currency),
            str(bought.amount) if bought else None,
            str(bought.currency) if bought else None,
            str(fee.amount) if fee else None,
            str(fee.currency) if fee else None,
            counterparty,
            op.note or "",
            str(cost.amount) if cost else None,
            str(cost.currency) if cost else None,
            str(accrued.amount) if accrued else None,
            str(accrued.currency) if accrued else None,
            ref,
        )

    @classmethod
    def _insert(cls, c: sqlite3.Connection, account_id: str, op: Operation) -> int:
        cols = ", ".join(cls._COLUMNS)
        marks = ", ".join("?" * len(cls._COLUMNS))
        cur = c.execute(f"INSERT INTO operations ({cols}) VALUES ({marks})", cls._row_values(account_id, op))
        return cur.lastrowid

    @classmethod
    def _update(cls, c: sqlite3.Connection, op_id: int, account_id: str, op: Operation) -> None:
        sets = ", ".join(f"{col} = ?" for col in cls._COLUMNS)
        c.execute(f"UPDATE operations SET {sets} WHERE id = ?", (*cls._row_values(account_id, op), op_id))

    def _get_op(self, op_id: int) -> OperationRow:
        r = self._conn.execute("SELECT * FROM operations WHERE id = ?", (op_id,)).fetchone()
        if r is None:
            raise NotFound(f"Операция {op_id} не найдена")
        return _op_row(r)


def _op_row(r: sqlite3.Row) -> OperationRow:
    def dec(k):
        return Decimal(r[k]) if r[k] is not None else None

    def asset(k):
        return normalize_asset(r[k]) if r[k] else None

    return OperationRow(
        id=r["id"],
        account_id=r["account_id"],
        type=r["type"],
        date=date.fromisoformat(r["date"]),
        amount=Decimal(r["amount"]),
        currency=normalize_asset(r["currency"]),
        bought_amount=dec("bought_amount"),
        bought_currency=asset("bought_currency"),
        fee_amount=dec("fee_amount"),
        fee_currency=asset("fee_currency"),
        counterparty=r["counterparty"],
        transfer_id=r["transfer_id"],
        note=r["note"],
        cost_amount=dec("cost_amount"),
        cost_currency=asset("cost_currency"),
        external_id=r["external_id"],
        accrued_amount=dec("accrued_amount"),
        accrued_currency=asset("accrued_currency"),
        ref_asset=r["ref_asset"],
    )


def _to_domain(op: OperationRow) -> Operation:
    amount = Money(op.amount, op.currency)
    fee = Money(op.fee_amount, op.fee_currency) if op.fee_amount is not None else None
    if op.type == "deposit":
        cost = Money(op.cost_amount, op.cost_currency) if op.cost_amount is not None else None
        return Deposit(op.date, amount, op.counterparty, op.note, cost)
    if op.type == "withdrawal":
        return Withdrawal(op.date, amount, op.counterparty, op.note, fee)
    if op.type == "income":
        return Income(op.date, amount, op.note, op.ref_asset)
    if op.type == "tax_refund":
        return TaxRefund(op.date, amount, op.note)
    if op.type == "expense":
        return Expense(op.date, amount, op.note)
    accrued = Money(op.accrued_amount, op.accrued_currency) if op.accrued_amount is not None else None
    return Exchange(op.date, amount, Money(op.bought_amount, op.bought_currency), op.note, fee, accrued)


_KIND_NAMES = {
    SubAccountKind.CASH: "наличного счёта",
    SubAccountKind.CRYPTO: "криптосчёта",
    SubAccountKind.BROKERAGE: "брокерского счёта",
}


def _humanize(e: ValueError, kind: SubAccountKind | None = None) -> str:
    text = str(e)
    where = _KIND_NAMES.get(kind, "этого счёта")
    if text.startswith("Negative"):
        cur = text.split()[1]
        return f"Недостаточно средств: баланс {cur} станет отрицательным"
    if text.startswith("Amounts must be positive"):
        return "Сумма должна быть больше нуля"
    if text.startswith("Exchange needs two different currencies"):
        return "Для обмена нужны две разные валюты"
    if text.startswith("Only fiat is allowed"):
        return f"Для {where} доступны только RUB, USD и EUR"
    if text.startswith("Income is not allowed"):
        return f"Доход недоступен для {where}"
    if text.startswith("Tax refund must be in fiat"):
        return "Возврат налога можно записать только в RUB, USD или EUR"
    if text.startswith("Fees are not allowed"):
        return f"Комиссия недоступна для {where}"
    if text.startswith("Securities are not allowed"):
        return f"Ценные бумаги (ISIN) недоступны для {where}"
    if text.startswith("Crypto is not allowed"):
        return f"Криптовалюта недоступна для {where}. Ценную бумагу укажите кодом ISIN"
    if text.startswith("Deposit cost must be fiat"):
        return "Цена покупки должна быть в RUB, USD или EUR"
    if text.startswith("Accrued interest needs"):
        return "НКД указывается только в сделке с ценной бумагой за RUB, USD или EUR"
    if text.startswith("Accrued interest must be"):
        return "НКД — это часть суммы сделки в деньгах: не больше этой суммы и в той же валюте"
    if text.startswith("Income source must be a security"):
        return "Источник дохода — это ценная бумага (ISIN)"
    return text
