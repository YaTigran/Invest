"""Portfolio: a set of sub-accounts."""

from __future__ import annotations

from datetime import date
from typing import Iterable

from invest.accounts.base import CashFlow, SubAccount
from invest.fx import RateProvider
from invest.money import Currency, Money
from invest.returns import ReturnResult, calculate_return


class Portfolio:
    def __init__(self, name: str, sub_accounts: Iterable[SubAccount] = ()):
        self.name = name
        self._subs: dict[str, SubAccount] = {}
        for s in sub_accounts:
            self.add(s)

    def add(self, sub: SubAccount) -> SubAccount:
        if sub.id in self._subs:
            raise ValueError(f"Sub-account {sub.id!r} already exists")
        self._subs[sub.id] = sub
        return sub

    def __getitem__(self, sub_id: str) -> SubAccount:
        return self._subs[sub_id]

    @property
    def sub_accounts(self) -> list[SubAccount]:
        return list(self._subs.values())

    def holdings(self, on: date) -> list[Money]:
        return [m for s in self._subs.values() for m in s.holdings(on)]

    def value(self, on: date, currency: Currency, rates: RateProvider) -> Money:
        total = Money.zero(currency)
        for s in self._subs.values():
            total += s.value(on, currency, rates)
        return total

    def flows(self, start: date, end: date) -> list[CashFlow]:
        """External flows of the portfolio.

        Transfers between sub-accounts of this portfolio are internal: they do not
        change the portfolio value, so they are not included.
        """
        return [
            f
            for s in self._subs.values()
            for f in s.flows(start, end)
            if f.counterparty not in self._subs
        ]

    def calculate_return(self, start: date, end: date, currency: Currency, rates: RateProvider) -> ReturnResult:
        return calculate_return(self, start, end, currency, rates)

    def returns_by_sub_account(
        self, start: date, end: date, currency: Currency, rates: RateProvider
    ) -> dict[str, ReturnResult]:
        return {sid: calculate_return(s, start, end, currency, rates) for sid, s in self._subs.items()}
