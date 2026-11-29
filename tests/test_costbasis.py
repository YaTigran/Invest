from datetime import date
from decimal import Decimal as D

from invest import Currency, Money, StaticRateProvider
from invest.accounts import Deposit, Exchange, Income, Withdrawal
from invest.costbasis import build_cost_basis
from invest.prices import MarketRates, StaticCryptoPrices

RUB, USD, EUR = Currency.RUB, Currency.USD, Currency.EUR
D1, D2, D3 = date(2024, 1, 1), date(2024, 1, 2), date(2024, 1, 3)
RATES = MarketRates(
    StaticRateProvider({USD: {D1: "90", D2: "95", D3: "100"}, EUR: {D1: "100", D2: "100", D3: "110"}}),
    StaticCryptoPrices({"BTC": {D1: "40000", D2: "50000"}}),
)


def m(a, c):
    return Money(D(str(a)), c)


def test_deposit_uses_cbr_rate_and_buy_uses_deal_price():
    ops = [
        ("a", Deposit(D1, m(1000, USD))),  # 90 RUB
        ("a", Deposit(D2, m(100000, RUB))),
        ("a", Exchange(D2, sold=m(100000, RUB), bought=m(1000, USD))),  # 100 RUB, CBR is 95
    ]
    lot = build_cost_basis(ops, D3, RATES).position("a", USD)
    assert lot.quantity == 2000
    assert lot.avg_price(RUB) == D(95)  # (90000 + 100000) / 2000
    # In EUR each part at its own date: 1000*90/100 + 100000/100
    assert lot.cost[EUR] == D(900) + D(1000)


def test_sell_and_withdrawal_take_oldest_lots_first():
    ops = [
        ("a", Deposit(D1, m(1000, USD))),  # lot 1: 90
        ("a", Deposit(D2, m(1000, USD))),  # lot 2: 95
        ("a", Exchange(D3, sold=m(500, USD), bought=m(50000, RUB))),
        ("a", Withdrawal(D3, m(700, USD))),  # 500 from lot 1, 200 from lot 2
    ]
    pos = build_cost_basis(ops, D3, RATES).position("a", USD)
    assert pos.quantity == 800
    assert [(lot.acquired, lot.quantity) for lot in pos.lots] == [(D2, 800)]
    assert pos.avg_price(RUB) == D(95)


def test_partial_take_splits_cost():
    ops = [
        ("a", Deposit(D1, m(1000, USD))),  # 90
        ("a", Deposit(D2, m(1000, USD))),  # 95
        ("a", Withdrawal(D3, m(500, USD))),
    ]
    pos = build_cost_basis(ops, D3, RATES).position("a", USD)
    # left: 500 @ 90 + 1000 @ 95
    assert pos.cost[RUB] == D(45000) + D(95000)
    assert pos.avg_price(RUB) == (D(45000) + D(95000)) / D(1500)


def test_transfer_moves_lots_with_dates():
    ops = [
        ("a", Deposit(D1, m(1000, USD))),  # 90
        ("b", Deposit(D2, m(100, USD))),  # 95, newer than the lot from "a"
        ("a", Withdrawal(D3, m(400, USD), destination="b")),  # CBR 100 on D3, but the lot moves
        ("b", Deposit(D3, m(400, USD), source="a")),
        ("b", Withdrawal(D3, m(400, USD))),  # FIFO in "b": the moved D1 lot is older
    ]
    cb = build_cost_basis(ops, D3, RATES)
    b = cb.position("b", USD)
    assert [(lot.acquired, lot.quantity) for lot in b.lots] == [(D2, 100)]
    assert b.avg_price(RUB) == D(95)
    assert cb.position("a", USD).avg_price(RUB) == D(90)
    total = cb.total(USD)
    assert total.quantity == 700  # 600 in "a" + 100 in "b"
    assert total.avg_price(RUB) == (D(600 * 90) + D(100 * 95)) / D(700)


def test_fees_and_income():
    ops = [
        ("x", Deposit(D1, m(1000, "USDT"))),
        # fee in another asset (USDT) goes into the cost of BTC
        ("x", Exchange(D1, sold=m(400, "USDT"), bought=m("0.01", "BTC"), fee=m(1, "USDT"))),
        ("x", Income(D2, m("0.01", "BTC"))),  # at 50000
    ]
    cb = build_cost_basis(ops, D2, RATES)
    btc = cb.position("x", "BTC")
    assert btc.quantity == D("0.02")
    assert btc.cost[USD] == D(401) + D(500)
    assert cb.position("x", "USDT").quantity == D(599)


def test_ops_after_date_are_ignored():
    ops = [("a", Deposit(D1, m(1, USD))), ("a", Deposit(D3, m(1, USD)))]
    assert build_cost_basis(ops, D2, RATES).position("a", USD).quantity == 1
