"""Brokerage sub-account: securities (bonds, shares, funds) and fiat."""

from __future__ import annotations

from invest.accounts.base import SubAccountKind
from invest.accounts.ledger import LedgerAccount


class BrokerageAccount(LedgerAccount):
    """Securities and fiat at a broker.

    - A security is an asset with its ISIN as the code (see `invest.money.is_security`).
      Its value comes from the RateProvider: RUB for 1 piece, with accrued interest
      for bonds (see `invest.securities`).
    - Buy / sell = Exchange (RUB -> N pieces); the accrued interest paid is a part of the price.
    - Coupons and dividends = Income. Redemption of a bond = Exchange (N pieces -> RUB).
    - Broker fees for deals = `fee`; other fees and margin interest = Expense.
    - A fiat balance can go below zero: this is margin (a debt to the broker).
    """

    kind = SubAccountKind.BROKERAGE
    fiat_only = False
    allow_income = True
    allow_fees = True
    allow_crypto = False
    allow_securities = True
    allow_negative_fiat = True
