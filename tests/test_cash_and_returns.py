from datetime import date
from decimal import Decimal as D

import pytest

from invest import CashAccount, Currency, Money, Portfolio, StaticRateProvider, calculate_return
from invest.fx import convert, parse_cbr_dynamic_xml

RUB, USD, EUR = Currency.RUB, Currency.USD, Currency.EUR

D0 = date(2024, 1, 1)
D1 = date(2024, 1, 11)
D2 = date(2024, 1, 21)

RATES = StaticRateProvider(
    {
        USD: {D0: "90", D1: "95", D2: "100"},
        EUR: {D0: "100", D1: "100", D2: "110"},
    }
)


def m(amount, cur):
    return Money(D(str(amount)), cur)


# --- Money / FX -------------------------------------------------------------


def test_money_currency_mismatch():
    with pytest.raises(ValueError):
        m(1, USD) + m(1, RUB)


def test_convert_cross_rate_through_rub():
    # 100 EUR * 110 / 100 = 110 USD on D2
    assert convert(m(100, EUR), USD, D2, RATES) == m(110, USD)


def test_static_provider_uses_last_known_rate():
    assert RATES.rate(USD, date(2024, 1, 15)) == D(95)
    with pytest.raises(LookupError):
        RATES.rate(USD, date(2023, 12, 31))


def test_parse_cbr_dynamic_xml_handles_nominal_and_comma():
    xml = (
        '<?xml version="1.0" encoding="windows-1251"?><ValCurs ID="R01235">'
        '<Record Date="10.01.2024" Id="R01235"><Nominal>1</Nominal><Value>90,4040</Value></Record>'
        '<Record Date="11.01.2024" Id="R01235"><Nominal>10</Nominal><Value>893,939</Value></Record>'
        "</ValCurs>"
    ).encode("cp1251")
    rates = parse_cbr_dynamic_xml(xml)
    assert rates[date(2024, 1, 10)] == D("90.4040")
    assert rates[date(2024, 1, 11)] == D("89.3939")


def test_cbr_provider_uses_previous_year_for_holidays():
    from invest.fx import CbrRateProvider

    data = {
        2023: {date(2023, 12, 30): D("89.6883")},
        2024: {date(2024, 1, 10): D("90.404")},
    }
    p = CbrRateProvider()
    p._cache._fetch = lambda cur, year: data[year]
    assert p.rate(USD, date(2024, 1, 5)) == D("89.6883")
    assert p.rate(USD, date(2024, 1, 10)) == D("90.404")
    assert p.rate(USD, date(2024, 1, 14)) == D("90.404")
    assert p.rate(RUB, date(2024, 1, 14)) == 1


# --- Cash account -----------------------------------------------------------


def test_cash_balances_and_exchange():
    acc = CashAccount("cash")
    acc.deposit(D0, m(1000, USD))
    acc.exchange(D1, sold=m(100, USD), bought=m(9000, RUB))
    assert acc.balances(D0) == {USD: D(1000)}
    assert acc.balances(D1) == {USD: D(900), RUB: D(9000)}


def test_cash_rejects_negative_balance():
    acc = CashAccount("cash").deposit(D0, m(100, USD))
    with pytest.raises(ValueError):
        acc.withdraw(D1, m(101, USD))
    # Operation was not added.
    assert acc.balances(D2) == {USD: D(100)}


def test_cash_rejects_withdrawal_before_deposit():
    acc = CashAccount("cash").deposit(D1, m(100, USD))
    with pytest.raises(ValueError):
        acc.withdraw(D0, m(50, USD))


def test_exchange_flows_are_not_external():
    acc = CashAccount("cash").deposit(D0, m(1000, USD))
    acc.exchange(D1, sold=m(100, USD), bought=m(9500, RUB))
    assert acc.flows(D0, D2) == []


# --- Returns ----------------------------------------------------------------


def test_usd_cash_return_in_each_currency():
    acc = CashAccount("cash").deposit(D0, m(1000, USD))

    in_usd = calculate_return(acc, D0, D2, USD, RATES)
    assert in_usd.profit == m(0, USD)
    assert in_usd.rate == 0

    # RUB: 1000 * (100 - 90) = 10000, 10000 / 90000
    in_rub = calculate_return(acc, D0, D2, RUB, RATES)
    assert in_rub.profit == m(10000, RUB)
    assert in_rub.rate == D(10000) / D(90000)

    # EUR: start 900 EUR, end 1000*100/110 = 909.09 EUR
    in_eur = calculate_return(acc, D0, D2, EUR, RATES)
    assert in_eur.start_value == m(900, EUR)
    assert in_eur.profit.amount == pytest.approx(D(100000) / D(110) - D(900))


def test_deposit_is_not_profit():
    acc = CashAccount("cash").deposit(D0, m(1000, USD))
    acc.deposit(D1, m(500, USD))

    res = calculate_return(acc, D0, D2, RUB, RATES)
    # end 1500*100 = 150000; start 90000; flow 500*95 = 47500
    assert res.net_flows == m(47500, RUB)
    assert res.profit == m(150000 - 90000 - 47500, RUB)
    # Flow on Jan 11 works 11 days (Jan 11..21) of 20: weight 11/20
    assert res.rate == D(12500) / (D(90000) + D(47500) * D(11) / D(20))


def test_exchange_at_worse_rate_is_a_loss():
    acc = CashAccount("cash").deposit(D0, m(9000, RUB))
    # CBR rate on D1 is 95, we buy at 100.
    acc.exchange(D1, sold=m(9000, RUB), bought=m(90, USD))
    res = calculate_return(acc, D0, D1, RUB, RATES)
    assert res.profit == m(90 * 95 - 9000, RUB)


def test_return_from_zero_start():
    acc = CashAccount("cash").deposit(D1, m(1000, USD))
    res = calculate_return(acc, D0, D2, RUB, RATES)
    assert res.start_value == m(0, RUB)
    assert res.profit == m(1000 * (100 - 95), RUB)
    # Empty at start: the period for % starts on the first deposit, so its weight is 1
    assert res.rate == D(5000) / D(95000)


def test_empty_months_do_not_inflate_return():
    """Regression: money came late in a long period; % must be about the money, not the empty months."""
    rates = StaticRateProvider({USD: {date(2024, 1, 1): "90", date(2024, 11, 1): "100", date(2024, 12, 31): "98"}})
    acc = CashAccount("cash").deposit(date(2024, 11, 1), m(1000, USD))
    res = calculate_return(acc, date(2023, 12, 31), date(2024, 12, 31), RUB, rates)
    assert res.profit == m(-2000, RUB)
    assert res.rate == D(-2000) / D(100000)  # -2 %, not -12 %


def test_one_day_period_with_deposit_has_rate():
    # Deposit 9000 RUB and buy 90 USD at 100 on Jan 11 (CBR 95): loss 450 RUB on the same day
    acc = CashAccount("cash").deposit(D1, m(9000, RUB))
    acc.exchange(D1, sold=m(9000, RUB), bought=m(90, USD))
    res = calculate_return(acc, date(2024, 1, 10), D1, RUB, RATES)
    assert res.profit == m(90 * 95 - 9000, RUB)
    assert res.rate == D(-450) / D(9000)


def test_return_none_when_no_capital():
    acc = CashAccount("cash")
    res = calculate_return(acc, D0, D2, RUB, RATES)
    assert res.rate is None


# --- Portfolio --------------------------------------------------------------


def test_portfolio_value_and_internal_transfers():
    a = CashAccount("home", "Cash at home").deposit(D0, m(1000, USD))
    b = CashAccount("safe", "Safe box")
    p = Portfolio("main", [a, b])

    a.withdraw(D1, m(400, USD), destination="safe")
    b.deposit(D1, m(400, USD), source="home")

    # For sub-accounts transfer is a flow.
    assert len(a.flows(D0, D2)) == 1
    assert len(b.flows(D0, D2)) == 1
    # For the portfolio transfer is internal.
    assert p.flows(D0, D2) == []

    assert p.value(D2, RUB, RATES) == m(100000, RUB)
    res = p.calculate_return(D0, D2, RUB, RATES)
    assert res.profit == m(10000, RUB)

    by_sub = p.returns_by_sub_account(D0, D2, RUB, RATES)
    # home: 600*100 - 90000 - (-400*95) = 8000; safe: 400*100 - 400*95 = 2000
    assert by_sub["home"].profit == m(8000, RUB)
    assert by_sub["safe"].profit == m(2000, RUB)
    assert by_sub["home"].profit + by_sub["safe"].profit == res.profit


def test_portfolio_duplicate_id():
    p = Portfolio("main", [CashAccount("x")])
    with pytest.raises(ValueError):
        p.add(CashAccount("x"))


def test_tax_refund_is_profit_not_flow():
    acc = CashAccount("cash").deposit(D0, m(100000, RUB))
    acc.tax_refund(D1, m(13000, RUB), note="Вычет за ИИС")

    assert acc.balances(D2) == {RUB: D(113000)}
    assert acc.flows(D0, D2) == []  # not a deposit
    res = calculate_return(acc, D0, D2, RUB, RATES)
    assert res.net_flows == m(0, RUB)
    assert res.profit == m(13000, RUB)


def test_tax_refund_only_in_fiat():
    from invest.accounts import CryptoAccount

    with pytest.raises(ValueError, match="Tax refund must be in fiat"):
        CryptoAccount("x").tax_refund(D0, m(1, "BTC"))
    CryptoAccount("y").tax_refund(D0, m(1000, RUB))  # fiat on a crypto account is fine
