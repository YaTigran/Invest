"""Currencies, assets and money amounts.

An asset is a fiat currency (RUB, USD, EUR), a crypto symbol (BTC, ETH, ...)
or a security, identified by its ISIN (RU000A10D533).
`Money` holds an amount of any asset. Report currencies are only fiat (`Currency`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class Currency(StrEnum):
    RUB = "RUB"
    USD = "USD"
    EUR = "EUR"


Asset = str
"""Asset code in upper case. A `Currency` value is also an `Asset` (StrEnum is a str)."""

_ASSET_RE = re.compile(r"^[A-Z0-9]{2,15}$")


def normalize_asset(code: str) -> Asset:
    """Upper-case asset code. Fiat codes become `Currency`. Raises ValueError for bad codes."""
    code = str(code).strip().upper()
    if not _ASSET_RE.match(code):
        raise ValueError(f"Bad asset code: {code!r}")
    return Currency(code) if code in Currency.__members__ else code


def is_fiat(asset: Asset) -> bool:
    return asset in Currency.__members__


_ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")


def is_security(asset: Asset) -> bool:
    """True if `asset` is an ISIN (a security: bond, share, fund) with a valid check digit.

    Securities use the ISIN as the asset code. The check digit makes a clash with
    a crypto symbol of 12 characters practically impossible.
    """
    code = str(asset)
    if not _ISIN_RE.match(code):
        return False
    # ISO 6166: letters -> numbers (A=10 ... Z=35), then the Luhn check over all digits.
    digits = "".join(str(int(ch, 36)) for ch in code[:-1])
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (10 - total % 10) % 10 == int(code[-1])


@dataclass(frozen=True, slots=True)
class Money:
    """Amount of one asset. Arithmetic works only for the same asset.

    The field is called `currency` for history; it can hold any asset (for example, "BTC").
    """

    amount: Decimal
    currency: Asset

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal):
            # Convert via str so that floats like 0.1 do not bring binary noise.
            object.__setattr__(self, "amount", Decimal(str(self.amount)))
        object.__setattr__(self, "currency", normalize_asset(self.currency))

    @classmethod
    def zero(cls, currency: Asset) -> Money:
        return cls(Decimal(0), currency)

    def _check(self, other: Money) -> None:
        if self.currency != other.currency:
            raise ValueError(f"Currency mismatch: {self.currency} vs {other.currency}")

    def __add__(self, other: Money) -> Money:
        self._check(other)
        return Money(self.amount + other.amount, self.currency)

    def __sub__(self, other: Money) -> Money:
        self._check(other)
        return Money(self.amount - other.amount, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.amount, self.currency)

    def __mul__(self, k: Decimal | int) -> Money:
        return Money(self.amount * Decimal(k), self.currency)

    def __str__(self) -> str:
        if is_fiat(self.currency):
            return f"{self.amount:,.2f} {self.currency}"
        return f"{self.amount.normalize():f} {self.currency}"
