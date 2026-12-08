"""Common interface for all sub-accounts."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from invest.fx import RateProvider, convert
from invest.money import Currency, Money


class SubAccountKind(StrEnum):
    CASH = "cash"
    CRYPTO = "crypto"
    DEPOSIT = "deposit"
    BROKERAGE = "brokerage"


@dataclass(frozen=True, slots=True)
class CashFlow:
    """Money that comes into (amount > 0) or goes out of (amount < 0) a sub-account.

    `counterparty` is the id of another sub-account for transfers inside
    the portfolio. `None` means the money comes from or goes outside the portfolio.
    """

    date: date
    amount: Money
    counterparty: str | None = None


class SubAccount(ABC):
    """A part of the portfolio: cash, crypto, deposits, brokerage account.

    Conventions:
    - the value on date D is the value at the end of day D (after all operations of D);
    - external flows are deposits and withdrawals. They are not profit and
      the return calculation removes them. Income (interest, dividends,
      coupons, tax refunds) and expenses (fees, taxes) are not flows: they change the value.
    """

    kind: SubAccountKind

    def __init__(self, id: str, name: str | None = None):
        self.id = id
        self.name = name or id

    @abstractmethod
    def holdings(self, on: date) -> list[Money]:
        """Value of the sub-account on date `on`, split by currency (end of day)."""

    @abstractmethod
    def flows(self, start: date, end: date) -> list[CashFlow]:
        """Deposits and withdrawals with dates in the interval (start, end]."""

    def value(self, on: date, currency: Currency, rates: RateProvider) -> Money:
        """Value of the sub-account in `currency` at the rates of date `on`."""
        total = Money.zero(currency)
        for m in self.holdings(on):
            total += convert(m, currency, on, rates)
        return total

    def __repr__(self) -> str:
        return f"{type(self).__name__}(id={self.id!r}, name={self.name!r})"
