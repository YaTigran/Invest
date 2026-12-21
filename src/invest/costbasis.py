"""Purchase price of positions, FIFO by transactions.

Each acquisition makes a lot: quantity, acquisition date and cost. Rules for the cost
(each value converted at the rate of the deal date):
- deposit from outside the portfolio: market rate (CBR; crypto: price × CBR USD;
  securities: market price); if the deposit has `cost` (bought elsewhere), that cost;
- exchange / buy: the market value of what was given, plus the fee;
- income (staking, Earn) and tax refund: market price on the date.

Sell, withdrawal, fee and expense take quantity from the oldest lots first (FIFO).
A transfer between sub-accounts of the portfolio moves the taken lots with their
dates and costs; in the target account they take their place by acquisition date.

The average purchase price of a position = cost of the remaining lots / their quantity.

Costs are kept in all report currencies at once (RUB, USD, EUR): a cost in USD is
not a cost in RUB divided by today's rate, it is the cost at the deal date.
"""

from __future__ import annotations

import bisect
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Iterable

from invest.accounts import Deposit, Exchange, Expense, Income, Operation, TaxRefund, Withdrawal
from invest.fx import RateProvider, convert
from invest.money import Asset, Currency, Money

REPORT_CURRENCIES = tuple(Currency)

Cost = dict[Currency, Decimal]


def _zero() -> Cost:
    return {c: Decimal(0) for c in REPORT_CURRENCIES}


def _add(a: Cost, b: Cost) -> Cost:
    return {c: a[c] + b[c] for c in REPORT_CURRENCIES}


def _scale(a: Cost, k: Decimal) -> Cost:
    return {c: v * k for c, v in a.items()}


@dataclass
class Lot:
    """One acquisition: quantity that is still held and what was paid for it."""

    acquired: date
    quantity: Decimal
    cost: Cost


@dataclass
class Position:
    """Lots of one asset, oldest first."""

    lots: list[Lot] = field(default_factory=list)

    @property
    def quantity(self) -> Decimal:
        return sum((lot.quantity for lot in self.lots), Decimal(0))

    @property
    def cost(self) -> Cost:
        total = _zero()
        for lot in self.lots:
            total = _add(total, lot.cost)
        return total

    def avg_price(self, currency: Currency) -> Decimal | None:
        q = self.quantity
        if q <= 0:
            return None
        return self.cost[currency] / q

    def add(self, lot: Lot) -> None:
        # Keep FIFO order by acquisition date; lots of the same date keep the input order.
        i = bisect.bisect_right([x.acquired for x in self.lots], lot.acquired)
        self.lots.insert(i, lot)

    def take(self, quantity: Decimal) -> list[Lot]:
        """Take `quantity` from the oldest lots. Returns the taken parts."""
        taken: list[Lot] = []
        left = quantity
        while left > 0 and self.lots:
            lot = self.lots[0]
            if lot.quantity <= left:
                taken.append(self.lots.pop(0))
                left -= lot.quantity
            else:
                share = left / lot.quantity
                part = Lot(lot.acquired, left, _scale(lot.cost, share))
                lot.quantity -= left
                lot.cost = {c: v - part.cost[c] for c, v in lot.cost.items()}
                taken.append(part)
                left = Decimal(0)
        return taken


class CostBasis:
    """Feed operations of the whole portfolio in time order with `apply`."""

    def __init__(self, rates: RateProvider):
        self._rates = rates
        self.positions: dict[tuple[str, Asset], Position] = defaultdict(Position)
        # Lots that left an account by an internal transfer and wait for the other side.
        self._in_transit: dict[tuple[str, str, date, Asset, Decimal], list[list[Lot]]] = defaultdict(list)

    # --- public ---

    def apply(self, account_id: str, op: Operation) -> None:
        if isinstance(op, Deposit):
            carried = None
            if op.source is not None:
                key = (op.source, account_id, op.date, op.amount.currency, op.amount.amount)
                if self._in_transit[key]:
                    carried = self._in_transit[key].pop(0)
            pos = self.positions[(account_id, op.amount.currency)]
            if carried is not None:
                for lot in carried:
                    pos.add(lot)
            else:
                cost = self._market(op.cost if op.cost is not None else op.amount, op.date)
                pos.add(Lot(op.date, op.amount.amount, cost))
        elif isinstance(op, Withdrawal):
            taken = self._take(account_id, op.amount)
            if op.destination is not None:
                key = (account_id, op.destination, op.date, op.amount.currency, op.amount.amount)
                self._in_transit[key].append(taken)
            if op.fee is not None:
                self._take(account_id, op.fee)
        elif isinstance(op, Exchange):
            # The broker's cash side includes accrued interest, but the bond's
            # purchase price/cost basis is the clean consideration. Accrued is
            # reported separately in P&L.
            consideration = op.sold
            if op.accrued is not None and op.accrued.currency == consideration.currency:
                consideration = consideration - op.accrued
            paid = self._market(consideration, op.date)
            self._take(account_id, op.sold)
            bought = op.bought
            if op.fee is not None:
                if op.fee.currency == bought.currency:
                    # Fee taken from the bought asset: less quantity for the same money.
                    bought = bought - op.fee
                else:
                    paid = _add(paid, self._market(op.fee, op.date))
                    self._take(account_id, op.fee)
            if bought.amount > 0:
                self.positions[(account_id, bought.currency)].add(Lot(op.date, bought.amount, paid))
        elif isinstance(op, Expense):
            self._take(account_id, op.amount)
        elif isinstance(op, (Income, TaxRefund)):
            self.positions[(account_id, op.amount.currency)].add(
                Lot(op.date, op.amount.amount, self._market(op.amount, op.date))
            )
        else:  # pragma: no cover
            raise TypeError(f"Unknown operation {op!r}")

    def position(self, account_id: str, asset: Asset) -> Position:
        return self.positions.get((account_id, asset)) or Position()

    def total(self, asset: Asset, account_ids: Iterable[str] | None = None) -> Position:
        """All lots of `asset` over accounts (all accounts if `account_ids` is None)."""
        ids = set(account_ids) if account_ids is not None else None
        result = Position()
        for (acc, a), pos in self.positions.items():
            if a == asset and (ids is None or acc in ids):
                for lot in pos.lots:
                    result.add(lot)
        return result

    # --- internals ---

    def _market(self, m: Money, on: date) -> Cost:
        return {c: convert(m, c, on, self._rates).amount for c in REPORT_CURRENCIES}

    def _take(self, account_id: str, m: Money) -> list[Lot]:
        return self.positions[(account_id, m.currency)].take(m.amount)


def build_cost_basis(
    operations: Iterable[tuple[str, Operation]], on: date, rates: RateProvider
) -> CostBasis:
    """Cost basis at the end of day `on`. `operations` must be in time order
    (for one transfer, the withdrawal before the deposit)."""
    operations = list(operations)
    prefetch = getattr(rates, "prefetch", None)
    if prefetch is not None:
        requests: set[tuple[Asset, date]] = set()
        for _, op in operations:
            if op.date > on:
                continue
            if isinstance(op, Deposit):
                monies = [op.cost if op.cost is not None else op.amount]
            elif isinstance(op, Exchange):
                monies = [op.sold] + ([op.fee] if op.fee is not None else [])
            elif isinstance(op, (Income, TaxRefund)):
                monies = [op.amount]
            else:
                monies = []
            for money in monies:
                requests.add((money.currency, op.date))
                requests.update((currency, op.date) for currency in REPORT_CURRENCIES)
        prefetch(list(requests))

    cb = CostBasis(rates)
    for account_id, op in operations:
        if op.date > on:
            continue
        cb.apply(account_id, op)
    return cb
