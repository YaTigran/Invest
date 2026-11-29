"""Cash sub-account: banknotes in fiat currencies."""

from __future__ import annotations

from invest.accounts.base import SubAccountKind
from invest.accounts.ledger import Deposit, Exchange, LedgerAccount, Withdrawal

CashOperation = Deposit | Withdrawal | Exchange


class CashAccount(LedgerAccount):
    kind = SubAccountKind.CASH
    fiat_only = True
    allow_income = False
    allow_fees = False
