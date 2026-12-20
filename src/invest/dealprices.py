"""Fallback prices of securities from the portfolio's own deals.

Some securities have no free market data (for example, a bond that trades only on
SPB Exchange). For them the value of 1 piece is the price of the last own deal on or
before the date: buy, sell, redemption, or a deposit with a purchase price.
This is an estimate: it does not follow the market between deals.
"""

from __future__ import annotations

import bisect
import threading
from datetime import date
from decimal import Decimal
from typing import Callable, Iterable

from invest.accounts import Deposit, Exchange, Operation
from invest.fx import RateProvider
from invest.money import Currency, Money, is_fiat, is_security
from invest.securities import SecurityInfo, SecurityPriceProvider, UnknownSecurity


def deal_prices(operations: Iterable[tuple[str, Operation]], fx: RateProvider) -> dict[str, list[tuple[date, Decimal]]]:
    """RUB for 1 piece by ISIN from deals, in date order (several deals a day: the last one)."""
    by_isin: dict[str, dict[date, Decimal]] = {}

    def add(isin: str, on: date, money: Money, quantity: Decimal) -> None:
        rub = money.amount * fx.rate(Currency(money.currency), on)
        by_isin.setdefault(isin, {})[on] = rub / quantity

    def clean(money: Money, accrued: Money | None) -> Money:
        if accrued is not None and accrued.currency == money.currency:
            return money - accrued
        return money

    for _, op in operations:
        if isinstance(op, Exchange):
            # The fee is not a part of the price.
            if is_security(op.bought.currency) and is_fiat(op.sold.currency):
                add(op.bought.currency, op.date, clean(op.sold, op.accrued), op.bought.amount)
            elif is_security(op.sold.currency) and is_fiat(op.bought.currency):
                add(op.sold.currency, op.date, clean(op.bought, op.accrued), op.sold.amount)
        elif isinstance(op, Deposit) and op.cost is not None and is_security(op.amount.currency):
            add(op.amount.currency, op.date, op.cost, op.amount.amount)
    return {isin: sorted(days.items()) for isin, days in by_isin.items()}


class DealPriceFallback:
    """Security prices from `primary` (MOEX); for securities it does not know
    (`UnknownSecurity`), the price of the last own deal.

    `operations` gives all operations of the portfolio; `revision` changes when
    they change, so the deal table is built again only then.
    """

    def __init__(
        self,
        primary: SecurityPriceProvider,
        operations: Callable[[], Iterable[tuple[str, Operation]]],
        revision: Callable[[], int],
        fx: RateProvider,
    ):
        self.primary = primary
        self._operations = operations
        self._revision = revision
        self._fx = fx
        self._table: dict[str, list[tuple[date, Decimal]]] | None = None
        self._table_rev: int | None = None
        self._lock = threading.Lock()

    def price_rub(self, isin: str, on: date) -> Decimal:
        try:
            return self.primary.price_rub(isin, on)
        except UnknownSecurity:
            deals = self._deals().get(isin)
            if not deals:
                raise
            i = bisect.bisect_right([d for d, _ in deals], on) - 1
            if i < 0:
                raise LookupError(f"Нет цены {isin} на {on:%d.%m.%Y}: бумаги нет на Московской бирже, своих сделок до этой даты нет") from None
            return deals[i][1]

    def info(self, isin: str) -> SecurityInfo | None:
        return self.primary.info(isin)

    def uses_deal_price(self, isin: str) -> bool:
        """True if the security is valued by own deals (not by market data)."""
        return self.primary.info(isin) is None and isin in self._deals()

    def _deals(self) -> dict[str, list[tuple[date, Decimal]]]:
        rev = self._revision()
        with self._lock:
            if self._table is None or self._table_rev != rev:
                self._table = deal_prices(self._operations(), self._fx)
                self._table_rev = rev
            return self._table
