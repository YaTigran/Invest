"""Crypto sub-account: an exchange account or a wallet with coins and fiat."""

from __future__ import annotations

from invest.accounts.base import SubAccountKind
from invest.accounts.ledger import LedgerAccount


class CryptoAccount(LedgerAccount):
    """Coins and fiat. Allows buy/sell (Exchange), fees and income (staking, Earn).

    The value of coins comes from the RateProvider: it must know crypto prices
    (see `invest.prices.MarketRates`).
    """

    kind = SubAccountKind.CRYPTO
    fiat_only = False
    allow_income = True
    allow_fees = True
