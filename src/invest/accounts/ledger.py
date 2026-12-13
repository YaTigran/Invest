"""Sub-accounts whose value is a set of asset balances built from operations.

Cash and crypto accounts work this way: the balance of each asset is the sum of
operations. Value = sum of balances at the rates (or prices) of the date.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from invest.accounts.base import CashFlow, SubAccount
from invest.money import Asset, Money, is_fiat, is_security


@dataclass(frozen=True, slots=True)
class Deposit:
    """Asset comes into the account.

    `source` is the id of the sub-account the asset comes from. `None` means
    it comes from outside the portfolio (for example, salary). This is a flow.

    `cost` is what was paid for the whole `amount` in fiat (for example, securities
    bought at another broker and moved here). It changes only the purchase price
    (cost basis); without it the cost is the market value on the deposit date.
    """

    date: date
    amount: Money
    source: str | None = None
    note: str = ""
    cost: Money | None = None


@dataclass(frozen=True, slots=True)
class Withdrawal:
    """Asset goes out of the account. This is a flow.

    `destination` is the id of the sub-account that gets the asset. `None` means
    it goes outside the portfolio (for example, spending).
    `fee` (for example, a network fee) is an expense: it is not a part of the flow.
    """

    date: date
    amount: Money
    destination: str | None = None
    note: str = ""
    fee: Money | None = None


@dataclass(frozen=True, slots=True)
class Exchange:
    """Exchange inside the account: `sold` goes out, `bought` comes in (buy/sell crypto too).

    This is not a flow. The difference between the deal price and the market price
    becomes profit or loss. `fee` is an expense.

    `accrued` is the accrued interest of a bond (НКД) inside the fiat side of the deal:
    paid on a buy (a part of `sold`), received on a sell (a part of `bought`). It does not
    change balances; the profit report uses it to show net coupons.
    """

    date: date
    sold: Money
    bought: Money
    note: str = ""
    fee: Money | None = None
    accrued: Money | None = None


@dataclass(frozen=True, slots=True)
class Income:
    """Income inside the account: staking, Earn, interest, airdrop, coupons, dividends.
    Not a flow: it is profit.

    `asset` is the security (ISIN) that paid it (a coupon or a dividend), if known.
    It does not change balances; the profit report uses it.
    """

    date: date
    amount: Money
    note: str = ""
    asset: str | None = None


@dataclass(frozen=True, slots=True)
class TaxRefund:
    """Tax refund (for example, a tax deduction). Fiat only, any account kind.

    Not a flow: it is profit, the same as income.
    """

    date: date
    amount: Money
    note: str = ""


@dataclass(frozen=True, slots=True)
class Expense:
    """Asset goes out as an expense: a broker fee that is not a part of a deal,
    margin interest, a tax. Not a flow: it is a loss.
    """

    date: date
    amount: Money
    note: str = ""


Operation = Deposit | Withdrawal | Exchange | Income | TaxRefund | Expense


class LedgerAccount(SubAccount):
    """Base for accounts made of asset balances. Subclasses set the rules."""

    fiat_only: bool = False
    allow_income: bool = True
    allow_fees: bool = True
    allow_crypto: bool = True
    allow_securities: bool = False
    # Margin: a fiat balance can go below zero (a debt to the broker).
    allow_negative_fiat: bool = False

    def __init__(self, id: str, name: str | None = None):
        super().__init__(id, name)
        self._operations: list[Operation] = []

    @property
    def operations(self) -> list[Operation]:
        # Stable sort: operations of one day keep the order in which they were added.
        return sorted(self._operations, key=lambda op: op.date)

    def add(self, *operations: Operation):
        """Add operations. Raises ValueError if a rule breaks or a balance becomes negative."""
        for op in operations:
            self._validate_operation(op)
        candidate = self._operations + list(operations)
        _check_balances(sorted(candidate, key=lambda op: op.date), self.allow_negative_fiat)
        self._operations = candidate
        return self

    def deposit(self, on: date, amount: Money, source: str | None = None, note: str = "", cost: Money | None = None):
        return self.add(Deposit(on, amount, source, note, cost))

    def withdraw(self, on: date, amount: Money, destination: str | None = None, note: str = "", fee: Money | None = None):
        return self.add(Withdrawal(on, amount, destination, note, fee))

    def exchange(
        self, on: date, sold: Money, bought: Money, note: str = "", fee: Money | None = None, accrued: Money | None = None
    ):
        return self.add(Exchange(on, sold, bought, note, fee, accrued))

    def income(self, on: date, amount: Money, note: str = "", asset: str | None = None):
        return self.add(Income(on, amount, note, asset))

    def tax_refund(self, on: date, amount: Money, note: str = ""):
        return self.add(TaxRefund(on, amount, note))

    def expense(self, on: date, amount: Money, note: str = ""):
        return self.add(Expense(on, amount, note))

    def balances(self, on: date) -> dict[Asset, Decimal]:
        """Balance by asset at the end of day `on`. Zero balances are not included."""
        result: dict[Asset, Decimal] = defaultdict(Decimal)
        for op in self.operations:
            if op.date > on:
                break
            for m in _deltas(op):
                result[m.currency] += m.amount
        return {c: a for c, a in result.items() if a != 0}

    def holdings(self, on: date) -> list[Money]:
        return [Money(a, c) for c, a in self.balances(on).items()]

    def flows(self, start: date, end: date) -> list[CashFlow]:
        result = []
        for op in self.operations:
            if not (start < op.date <= end):
                continue
            if isinstance(op, Deposit):
                result.append(CashFlow(op.date, op.amount, op.source))
            elif isinstance(op, Withdrawal):
                result.append(CashFlow(op.date, -op.amount, op.destination))
        return result

    def assets(self) -> set[Asset]:
        """All assets that were ever in the account."""
        return {m.currency for op in self._operations for m in _deltas(op)}

    def _validate_operation(self, op: Operation) -> None:
        amounts = _amounts(op)
        if any(m.amount <= 0 for m in amounts):
            raise ValueError(f"Amounts must be positive: {op}")
        if isinstance(op, Exchange) and op.sold.currency == op.bought.currency:
            raise ValueError(f"Exchange needs two different currencies: {op}")
        if isinstance(op, Income) and not self.allow_income:
            raise ValueError(f"Income is not allowed for {self.kind}: {op}")
        if isinstance(op, TaxRefund) and not is_fiat(op.amount.currency):
            raise ValueError(f"Tax refund must be in fiat: {op.amount.currency}")
        if getattr(op, "fee", None) is not None and not self.allow_fees:
            raise ValueError(f"Fees are not allowed for {self.kind}: {op}")
        if isinstance(op, Exchange) and op.accrued is not None:
            security, fiat = (op.bought, op.sold) if is_security(op.bought.currency) else (op.sold, op.bought)
            if not is_security(security.currency) or not is_fiat(fiat.currency):
                raise ValueError(f"Accrued interest needs a deal of a security for fiat: {op}")
            if op.accrued.currency != fiat.currency or not (0 < op.accrued.amount <= fiat.amount):
                raise ValueError(f"Accrued interest must be a part of the fiat side: {op}")
        if isinstance(op, Income) and op.asset is not None and not is_security(op.asset):
            raise ValueError(f"Income source must be a security (ISIN): {op.asset}")
        if isinstance(op, Deposit) and op.cost is not None:
            if not is_fiat(op.cost.currency) or op.cost.amount < 0:
                raise ValueError(f"Deposit cost must be fiat and not negative: {op.cost}")
        if self.fiat_only:
            for m in amounts:
                if not is_fiat(m.currency):
                    raise ValueError(f"Only fiat is allowed for {self.kind}: {m.currency}")
        for m in amounts:
            if is_fiat(m.currency):
                continue
            if is_security(m.currency):
                if not self.allow_securities:
                    raise ValueError(f"Securities are not allowed for {self.kind}: {m.currency}")
            elif not self.allow_crypto:
                raise ValueError(f"Crypto is not allowed for {self.kind}: {m.currency}")


def _amounts(op: Operation) -> list[Money]:
    if isinstance(op, Exchange):
        result = [op.sold, op.bought]
    else:
        result = [op.amount]
    fee = getattr(op, "fee", None)
    if fee is not None:
        result.append(fee)
    return result


def _deltas(op: Operation) -> list[Money]:
    """Balance changes of an operation. The fee goes out after the main part."""
    if isinstance(op, (Deposit, Income, TaxRefund)):
        return [op.amount]
    if isinstance(op, Expense):
        return [-op.amount]
    if isinstance(op, Withdrawal):
        result = [-op.amount]
    else:
        result = [-op.sold, op.bought]
    if op.fee is not None:
        result.append(-op.fee)
    return result


def _check_balances(ops: list[Operation], allow_negative_fiat: bool = False) -> None:
    balance: dict[Asset, Decimal] = defaultdict(Decimal)
    for op in ops:
        # Check after the whole operation: in "sell X, pay fee in X" the order inside does not matter.
        for m in _deltas(op):
            balance[m.currency] += m.amount
        for m in _deltas(op):
            if allow_negative_fiat and is_fiat(m.currency):
                continue
            if balance[m.currency] < 0:
                raise ValueError(f"Negative {m.currency} balance after {op}")
