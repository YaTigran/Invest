"""Profit by asset over the whole time of holding: open and closed positions.

The result of an asset is computed from money that went in and out for it, each amount
converted to the report currency at the rate of its own date:

    result = proceeds + payments + value + accrued_received - invested - accrued_paid - fees

- invested: clean money paid for buys, and deposits of the
  asset from outside the portfolio (at their purchase price, else at the market value);
- proceeds: clean money received from sells and redemptions,
  and withdrawals of the asset out of the portfolio (at the market value);
- payments: coupons and dividends (income with `asset` set);
- accrued interest: paid and received on deals, tracked separately from invested/proceeds;
- fees: fees of the deals in fiat;
- value: the market value of what is held now (bonds: with the current accrued interest).

Net payments = payments - accrued interest paid + accrued interest received. Example:
a bond bought with 5 RUB of accrued interest pays a coupon of 7 RUB: the net payment is 2 RUB.
The price result is the rest: result - net payments.

Tax refunds are one more row, `TAX_REFUND`: payments only (no invested money, no value).
Expenses that are not a part of a deal (margin interest, money given away, other fees) are
the row `OTHER_EXPENSES`: `expenses` only, the result is minus them. They are not payments
and not a price result.

Transfers between sub-accounts of the portfolio do not change the result. An exchange of two
non-fiat assets (crypto for crypto) counts as a sell of one and a buy of the other at the
market value of the sold asset. Income paid in the asset itself (staking) is already in the
value, so it is not a payment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Iterable

from invest.accounts import Deposit, Exchange, Expense, Income, Operation, TaxRefund, Withdrawal
from invest.fx import RateProvider, convert
from invest.money import Asset, Currency, Money, is_fiat


# Key of the row with tax refunds (ИИС deduction and others). It is not an asset, but the
# profit report shows it as one more row: it is money that the investments brought.
TAX_REFUND = "TAX_REFUND"
# Key of the row with expenses outside deals (Expense operations).
OTHER_EXPENSES = "OTHER_EXPENSES"


@dataclass
class AssetProfit:
    asset: Asset
    quantity: Decimal = Decimal(0)  # held on the date, over all accounts
    first_date: date | None = None  # first acquisition
    last_date: date | None = None  # last operation with the asset
    invested: Decimal = Decimal(0)
    proceeds: Decimal = Decimal(0)
    payments: Decimal = Decimal(0)
    accrued_paid: Decimal = Decimal(0)
    accrued_received: Decimal = Decimal(0)
    fees: Decimal = Decimal(0)
    expenses: Decimal = Decimal(0)  # only the OTHER_EXPENSES row
    value: Decimal = Decimal(0)
    accounts: set[str] = field(default_factory=set)

    @property
    def is_open(self) -> bool:
        return self.quantity != 0

    @property
    def payments_net(self) -> Decimal:
        return self.payments - self.accrued_paid + self.accrued_received

    @property
    def result(self) -> Decimal:
        return (
            self.proceeds
            + self.payments
            + self.value
            + self.accrued_received
            - self.invested
            - self.accrued_paid
            - self.fees
            - self.expenses
        )

    @property
    def price_result(self) -> Decimal:
        # Expenses outside deals are their own part of the result, not a price change.
        return self.result - self.payments_net + self.expenses

    @property
    def rate(self) -> Decimal | None:
        """result / (invested + fees); None if nothing was invested."""
        base = self.invested + self.fees
        return self.result / base if base > 0 else None


def asset_profits(
    operations: Iterable[tuple[str, Operation]],
    holdings: dict[Asset, Decimal],
    currency: Currency,
    rates: RateProvider,
    on: date,
) -> list[AssetProfit]:
    """Profit of every non-fiat asset that was ever in the portfolio, up to the end of day `on`.

    `operations` are (account id, operation) of the whole portfolio in time order.
    `holdings` are the quantities held on `on`, over all accounts.
    """
    result: dict[Asset, AssetProfit] = {}

    def p(asset: Asset, account: str, day: date, acquired: bool = False) -> AssetProfit:
        item = result.setdefault(asset, AssetProfit(asset))
        item.accounts.add(account)
        if acquired and item.first_date is None:
            item.first_date = day
        item.last_date = day
        return item

    def conv(m: Money, day: date) -> Decimal:
        return convert(m, currency, day, rates).amount

    for account, op in operations:
        if op.date > on:
            continue
        if isinstance(op, Exchange):
            sold, bought = op.sold, op.bought
            if is_fiat(sold.currency) and is_fiat(bought.currency):
                continue
            if is_fiat(sold.currency):  # buy
                item = p(bought.currency, account, op.date, acquired=True)
                consideration = sold - op.accrued if op.accrued is not None else sold
                item.invested += conv(consideration, op.date)
                if op.accrued is not None:
                    item.accrued_paid += conv(op.accrued, op.date)
            elif is_fiat(bought.currency):  # sell or redemption
                item = p(sold.currency, account, op.date)
                consideration = bought - op.accrued if op.accrued is not None else bought
                item.proceeds += conv(consideration, op.date)
                if op.accrued is not None:
                    item.accrued_received += conv(op.accrued, op.date)
            else:  # crypto for crypto: at the market value of the sold asset
                worth = conv(sold, op.date)
                p(sold.currency, account, op.date).proceeds += worth
                item = p(bought.currency, account, op.date, acquired=True)
                item.invested += worth
            if op.fee is not None and is_fiat(op.fee.currency):
                item.fees += conv(op.fee, op.date)
        elif isinstance(op, Deposit) and not is_fiat(op.amount.currency):
            item = p(op.amount.currency, account, op.date, acquired=True)
            if op.source is None:  # from outside; a transfer between own accounts changes nothing
                item.invested += conv(op.cost if op.cost is not None else op.amount, op.date)
        elif isinstance(op, Withdrawal) and not is_fiat(op.amount.currency):
            item = p(op.amount.currency, account, op.date)
            if op.destination is None:
                item.proceeds += conv(op.amount, op.date)
            if op.fee is not None and is_fiat(op.fee.currency):
                item.fees += conv(op.fee, op.date)
        elif isinstance(op, Income) and op.asset is not None and is_fiat(op.amount.currency):
            item = p(op.asset, account, op.date)
            item.payments += conv(op.amount, op.date)
        elif isinstance(op, TaxRefund):
            item = p(TAX_REFUND, account, op.date, acquired=True)
            item.payments += conv(op.amount, op.date)
        elif isinstance(op, Expense):
            item = p(OTHER_EXPENSES, account, op.date, acquired=True)
            item.expenses += conv(op.amount, op.date)

    for asset, quantity in holdings.items():
        if is_fiat(asset) or quantity == 0:
            continue
        item = result.setdefault(asset, AssetProfit(asset))
        item.quantity = quantity
        item.value = conv(Money(quantity, asset), on)
    return sorted(result.values(), key=lambda x: (not x.is_open, -x.result))
