"""Demo: cash sub-accounts with real CBR rates.

Run: .venv/bin/python examples/cash_demo.py
"""

from datetime import date

from invest import CashAccount, CbrRateProvider, Currency, Money, Portfolio
from invest.marketdata import MarketDataStore

rates = CbrRateProvider(store=MarketDataStore("data/market.db"))

home = CashAccount("home", "Cash at home")
home.deposit(date(2024, 1, 10), Money("5000", Currency.USD), note="Savings")
home.deposit(date(2024, 1, 10), Money("300000", Currency.RUB))
home.exchange(date(2024, 6, 3), sold=Money("1000", Currency.USD), bought=Money("89000", Currency.RUB))

safe = CashAccount("safe", "Safe box")
safe.deposit(date(2024, 2, 1), Money("3000", Currency.EUR))
home.withdraw(date(2024, 9, 2), Money("100000", Currency.RUB), destination="safe")
safe.deposit(date(2024, 9, 2), Money("100000", Currency.RUB), source="home")

portfolio = Portfolio("My portfolio", [home, safe])

start, end = date(2024, 1, 10), date(2024, 12, 31)
for cur in Currency:
    print(f"=== {cur} ===")
    for sid, r in portfolio.returns_by_sub_account(start, end, cur, rates).items():
        print(f"  {sid:6} {r}")
    print(f"  {'TOTAL':6} {portfolio.calculate_return(start, end, cur, rates)}")
