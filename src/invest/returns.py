"""Return calculation in a selected currency."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Protocol

from invest.accounts.base import CashFlow
from invest.fx import RateProvider, convert
from invest.money import Currency, Money


class Valuable(Protocol):
    """Something with a value and external flows: a sub-account or the portfolio."""

    def value(self, on: date, currency: Currency, rates: RateProvider) -> Money: ...

    def flows(self, start: date, end: date) -> list[CashFlow]: ...


@dataclass(frozen=True, slots=True)
class ReturnResult:
    currency: Currency
    start: date
    end: date
    start_value: Money
    end_value: Money
    net_flows: Money
    """Deposits minus withdrawals, each converted at the rate of its date."""
    profit: Money
    """end_value - start_value - net_flows."""
    rate: Decimal | None
    """Modified Dietz return for the period (0.05 = 5%). None if the base is not positive."""

    def __str__(self) -> str:
        pct = "n/a" if self.rate is None else f"{self.rate * 100:.2f}%"
        return (
            f"{self.start}..{self.end} [{self.currency}] "
            f"start={self.start_value} end={self.end_value} "
            f"flows={self.net_flows} profit={self.profit} return={pct}"
        )


def calculate_return(
    source: Valuable,
    start: date,
    end: date,
    currency: Currency,
    rates: RateProvider,
) -> ReturnResult:
    """Return of `source` from the end of day `start` to the end of day `end`.

    Values and flows are converted to `currency` through RUB at CBR rates:
    values at the rate of their date, each flow at the rate of its date.
    So the result includes the effect of exchange rate changes.

    Percentage: money-weighted, "amount × time" (Modified Dietz):
        R = (V1 - V0 - F) / (V0 + sum(w_i * F_i)),  w_i = (end - d_i + 1) / T
    where T = days from `start` to `end` and d_i is the flow date. The money of a flow
    works on its own day too: a flow on the first day has weight 1, a flow on `end`
    has weight 1/T.

    If the source is empty at `start` (V0 = 0), the period for the percentage starts
    on the first flow: months when there was no money do not make the base smaller.
    `ReturnResult.start` keeps the requested start.
    """
    if end <= start:
        raise ValueError("end must be after start")

    v0 = source.value(start, currency, rates)
    v1 = source.value(end, currency, rates)
    flows = source.flows(start, end)

    weight_start = start
    if v0.amount == 0 and flows:
        weight_start = min(f.date for f in flows) - timedelta(days=1)

    total_days = Decimal((end - weight_start).days)
    net = Money.zero(currency)
    weighted = Decimal(0)
    for f in flows:
        amount = convert(f.amount, currency, f.date, rates).amount
        net += Money(amount, currency)
        weighted += amount * Decimal((end - f.date).days + 1) / total_days

    profit = v1 - v0 - net
    base = v0.amount + weighted
    rate = profit.amount / base if base > 0 else None

    return ReturnResult(currency, start, end, v0, v1, net, profit, rate)
