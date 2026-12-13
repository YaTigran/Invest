"""Parser of the Alfa-Investments broker report.

Unit tests use a small synthetic report with made-up numbers.
The reconciliation test runs on a real report in data/ and is skipped without it.
"""

import unicodedata
from collections import defaultdict
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from invest.accounts import BrokerageAccount, Deposit, Exchange, Expense, Income, Withdrawal
from invest.importers import parse_alfa_report
from invest.importers.alfa import REPO_NOTE
from invest.money import Money, is_security

ACC = "1000001-000"


def isin(body: str) -> str:
    """Made-up ISIN with a valid check digit (ISO 6166)."""
    for digit in "0123456789":
        if is_security(body + digit):
            return body + digit
    raise AssertionError(body)


BOND = isin("RU000ATST01")
BOND2 = isin("RU000ARDM01")
FUND = isin("RU000AFND01")
ETF = isin("IE00TSTETF1")
BOND_NAME = "Тест БО-01"
BOND2_NAME = "Погашаемый БО-02"
FUND_NAME = "БПИФ Пробный"
ETF_NAME = "TEST ETF"


# --- Builder of a synthetic report --------------------------------------------


def attr(value) -> str:
    return '"' + escape(str(value), {'"': "&quot;", "\r": "&#xD;", "\n": "&#xA;"}) + '"'


def tag(name: str, **attrs) -> str:
    return f"<{name} " + " ".join(f"{k}={attr(v)}" for k, v in attrs.items()) + "/>"


def position(active_type, name, forward, isin_code=""):
    return tag(
        "Details", active_type=active_type, active_name=name, real_rest=forward,
        forward_rest=forward, place="НРД", acc_code=ACC, ISIN1=isin_code,
    )


def trade(no, when, settle, isin_code, name, qty, summ, nkd=None, fee="0.00", comment=None, repo_no="", n=""):
    """A deal row. `n` is the suffix of attribute names (Details2 uses "1"/"2"/"3")."""
    a = {
        f"trade_no{n and '1'}": no,
        f"db_time{n and '2'}": f"{when}\r\n {when}",
        f"save_settlement_date{n and '3'}": f"{settle}/\r\n{settle}" if not n else settle,
        f"acc_code{n and '2'}": ACC,
        f"place_name{n and '2'}": "МБ ФР",
        f"isin_reg{n and '1'}": isin_code,
        f"p_name{n and '2'}": name,
        f"qty{n and '2'}": qty,
        f"Price{n and '2'}": "100",
        f"summ_trade{n and '2'}": summ,
        f"curr_calc{n and '2'}": "RUB",
        f"bank_tax{n and '2'}": fee,
        f"repo_no{n and '1'}": repo_no,
    }
    if nkd is not None:
        a[f"summ_nkd{n and '2'}"] = nkd
    if comment:
        a[f"comment{n and '2'}"] = comment
    return tag("Details2" if n else "Details", **a)


def money(day, time, oper_type, comment, **volumes):
    """A money row of Trades2: one `rn` element."""
    vols = "".join(
        f"<p_code>{tag('p_code', p_code=c, volume=volumes.get(c, ''))}</p_code>" for c in ("RUB", "USD", "EUR")
    )
    return (
        f"<settlement_date settlement_date={attr(day + 'T00:00:00')}><rn_Collection>"
        f"<rn last_update={attr(day + 'T' + time)}><oper_type oper_type={attr(oper_type)}>"
        f"<comment comment={attr(comment)}><money_volume_begin1_Collection><money_volume_begin1>"
        f"<p_code_Collection>{vols}</p_code_Collection></money_volume_begin1></money_volume_begin1_Collection>"
        f"</comment></oper_type></rn></rn_Collection></settlement_date>"
    )


def move(day, time, isin_code, name, qty, comment, place="НРД"):
    return tag(
        "Details", settlement_date=day + "T00:00:00", settlement_time=time, place_name=place,
        oper_type="Перевод", p_name=f"{name}\r\n{isin_code}", comment_new=comment, qty=qty, acc_code=ACC,
    )


def report(positions=(), trades=(), pending=(), cash=(), moves=()) -> bytes:
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<Report xmlns="MyBroker" Name="MyBroker">'
        '<Positions><Report Name="1_Positions"><Tablix1><active_type_Collection><active_type>'
        f"<Details_Collection>{''.join(positions)}</Details_Collection>"
        "</active_type></active_type_Collection></Tablix1></Report></Positions>"
        '<Trades><Report Name="2_Trades">'
        f"<Tablix2><Details_Collection>{''.join(trades)}</Details_Collection></Tablix2>"
        f"<Tablix3><Details2_Collection>{''.join(pending)}</Details2_Collection></Tablix3>"
        "</Report></Trades>"
        '<Trades2><Report Name="3_BrokerMoneyMove"><Tablix1>'
        f"<settlement_date_Collection>{''.join(cash)}</settlement_date_Collection>"
        "</Tablix1></Report></Trades2>"
        '<Trades3><Report Name="4_Transfers"><Tablix1>'
        f"<Details_Collection>{''.join(moves)}</Details_Collection>"
        "</Tablix1></Report></Trades3>"
        "</Report>"
    )
    return b"\xef\xbb\xbf" + xml.encode("utf-8")


FROM_BANK = 'из АО "Альфа-Банк"'
OTHER_BROKER = "Перевод ИИС (денежных средств) из Банка Тест на брокерский счет"
OWNER_SAME = "Без смены прав собственности"

TRADES = [
    # Buy 50 BOND: 50000 price part + 500 accrued interest, fee 35. Money rows use the second number.
    trade("111\r\n222", "11.01.2024 10:00:00", "12.01.2024", BOND, BOND_NAME, "50", "50500.00", nkd="500.00", fee="35.00"),
    # Two identical small buys on the same day: identical accrued interest rows.
    trade("333", "11.01.2024 11:00:00", "12.01.2024", BOND, BOND_NAME, "1", "1010.00", nkd="10.00", fee="0.70"),
    trade("334", "11.01.2024 11:00:01", "12.01.2024", BOND, BOND_NAME, "1", "1010.00", nkd="10.00", fee="0.70"),
    trade("444", "15.01.2024 10:00:00", "16.01.2024", BOND2, BOND2_NAME, "20", "20100.00", nkd="100.00", fee="14.00"),
    # Sell 10 BOND.
    trade("555", "01.02.2024 10:00:00", "02.02.2024", BOND, BOND_NAME, "-10", "10300.00", nkd="100.00", fee="7.00"),
    # Closed repo pairs: cost 0.50 and 0.30.
    trade("R1", "05.03.2024 18:00:00", "05.03.2024", FUND, FUND_NAME, "-10", "300.00", comment="репо ч.1", repo_no="R2"),
    trade("R2", "05.03.2024 18:00:00", "06.03.2024", FUND, FUND_NAME, "10", "300.50", comment="репо ч.2", repo_no="R1"),
    trade("R3", "05.03.2024 18:00:01", "05.03.2024", BOND, BOND_NAME, "-1", "995.00", comment="репо ч.1", repo_no="R4"),
    trade("R4", "05.03.2024 18:00:01", "06.03.2024", BOND, BOND_NAME, "1", "995.30", comment="репо ч.2", repo_no="R3"),
    # Open repo: the second part settles after the end of the report.
    trade("R5", "30.04.2024 18:00:00", "30.04.2024", FUND, FUND_NAME, "-10", "30.00", comment="репо ч.1", repo_no="R6"),
]
PENDING = [
    trade("R6", "30.04.2024 18:00:00", "02.05.2024", FUND, FUND_NAME, "10", "30.00", comment="репо ч.2", repo_no="R5", n="x"),
]
CASH = [
    money("2024-01-10", "12:00:00", "Перевод", FROM_BANK, RUB="100000.0000000000"),
    money("2024-01-10", "07:00:00", "Перевод", OTHER_BROKER, RUB="1.5000000000"),
    money("2024-01-10", "07:10:00", "Перевод", OTHER_BROKER, USD="0.5000000000"),
    money("2024-01-12", "01:00:00", "Расчеты по сделке 222", f"c {BOND_NAME}", RUB="-50000.0000000000"),
    money("2024-01-12", "01:00:00", "НКД по сделке", f"c {BOND_NAME}", RUB="-500.0000000000"),
    money("2024-01-12", "01:00:00", "Комиссия по сделке 222", f"по сделке с {BOND_NAME}", RUB="-35.0000000000"),
    money("2024-01-12", "01:00:01", "Расчеты по сделке 333", f"c {BOND_NAME}", RUB="-1000.00"),
    money("2024-01-12", "01:00:01", "НКД по сделке", f"c {BOND_NAME}", RUB="-10.00"),
    money("2024-01-12", "01:00:01", "Комиссия по сделке 333", f"по сделке с {BOND_NAME}", RUB="-0.70"),
    money("2024-01-12", "01:00:02", "Расчеты по сделке 334", f"c {BOND_NAME}", RUB="-1000.00"),
    money("2024-01-12", "01:00:02", "НКД по сделке", f"c {BOND_NAME}", RUB="-10.00"),
    money("2024-01-12", "01:00:02", "Комиссия по сделке 334", f"по сделке с {BOND_NAME}", RUB="-0.70"),
    money("2024-01-16", "01:00:00", "Расчеты по сделке 444", f"c {BOND2_NAME}", RUB="-20000.00"),
    money("2024-01-16", "01:00:00", "НКД по сделке", f"c {BOND2_NAME}", RUB="-100.00"),
    money("2024-01-16", "01:00:00", "Комиссия по сделке 444", f"по сделке с {BOND2_NAME}", RUB="-14.00"),
    money("2024-02-02", "01:00:00", "Расчеты по сделке 555", f"c {BOND_NAME}", RUB="10200.00"),
    money("2024-02-02", "01:00:00", "НКД по сделке", f"c {BOND_NAME}", RUB="100.00"),
    money("2024-02-02", "01:00:00", "Комиссия по сделке 555", f"по сделке с {BOND_NAME}", RUB="-7.00"),
    money("2024-03-01", "15:00:00", "Перевод",
          'погашение купона 4B02-01-12345-A-001P (облигации ПАО "Тест") д.ф.28.02.24', RUB="1234.56"),
    money("2024-03-05", "18:10:00", "Расчеты по сделке R1", f"репо ч.1 c {FUND_NAME}", RUB="300.00"),
    money("2024-03-05", "18:10:01", "Расчеты по сделке R3", f"репо ч.1 c {BOND_NAME}", RUB="990.00"),
    money("2024-03-05", "18:10:01", "НКД по сделке", f"репо ч.1 c {BOND_NAME}", RUB="5.00"),
    money("2024-03-06", "01:00:00", "Расчеты по сделке R2", f"репо ч.2 c {FUND_NAME}", RUB="-300.50"),
    money("2024-03-06", "01:00:01", "Расчеты по сделке R4", f"репо ч.2 c {BOND_NAME}", RUB="-990.20"),
    money("2024-03-06", "01:00:01", "НКД по сделке", f"репо ч.2 c {BOND_NAME}", RUB="-5.10"),
    money("2024-04-01", "16:00:00", "Перевод",
          'полное погашение номинала 4B02-02-99999-A-001P (облигации ПАО "Погашаемый") д.ф.29.03.24',
          RUB="20000.00"),
    money("2024-04-10", "10:00:00", "Перевод", 'в АО "Альфа-Банк"', RUB="-1000.00"),
    money("2024-04-15", "10:00:00", "НДФЛ", "Удержание НДФЛ за 2023 год", RUB="-130.00"),
    # Two identical deposits on one day.
    money("2024-04-20", "10:00:00", "Перевод", FROM_BANK, RUB="500.00"),
    money("2024-04-20", "11:00:00", "Перевод", FROM_BANK, RUB="500.00"),
    money("2024-04-30", "18:10:00", "Расчеты по сделке R5", f"репо ч.1 c {FUND_NAME}", RUB="30.00"),
]
MOVES = [
    move("2024-01-10", "23:00:00", FUND, FUND_NAME, "10", OWNER_SAME),
    move("2024-01-10", "23:59:00", ETF, ETF_NAME, "5", OWNER_SAME, place="КЦ МФБ"),
    # A move between storage places: nets to zero.
    move("2024-01-20", "19:00:00", ETF, ETF_NAME, "-5", OWNER_SAME, place="КЦ МФБ"),
    move("2024-01-20", "19:00:00", ETF, ETF_NAME, "5", OWNER_SAME),
    move("2024-04-01", "06:00:00", BOND2, BOND2_NAME, "-20", "Аннулирование выпуска TESTBO02."),
]
POSITIONS = [
    position("Валюта", "RUB", "58727.8600000000"),
    position("Валюта", "USD", "0.5000000000"),
    position("Валюта", "EUR", "0.0000000000"),
    position("Облигации", BOND_NAME, "42.0000000000", BOND),
    position("Прочее", FUND_NAME, "10.0000000000", FUND),
    position("Прочее", ETF_NAME, "5.0000000000", ETF),
]
FUND_COST = Money(D("1500"), "RUB")


def sample(**kw) -> bytes:
    args = dict(positions=POSITIONS, trades=TRADES, pending=PENDING, cash=CASH, moves=MOVES)
    args.update(kw)
    return report(**args)


def replay(result) -> BrokerageAccount:
    acc = BrokerageAccount("alfa", "Альфа")
    acc.add(*[item.op for item in result.operations])
    return acc


def by_id(result) -> dict:
    return {item.external_id: item.op for item in result.operations}


def m(amount, asset):
    return Money(D(str(amount)), asset)


# --- Unit tests --------------------------------------------------------------


def test_sample_reconciles_with_positions():
    r = parse_alfa_report(sample(), {FUND: FUND_COST})
    assert r.warnings == []
    assert r.account == ACC
    assert r.period == (date(2024, 1, 10), date(2024, 4, 30))
    assert r.expected == {"RUB": D("58727.86"), "USD": D("0.5"), BOND: D(42), FUND: D(10), ETF: D(5)}
    acc = replay(r)
    assert acc.balances(date(2030, 1, 1)) == r.expected
    ids = [item.external_id for item in r.operations]
    assert len(ids) == len(set(ids))


def test_operations_are_ordered_by_date_then_time():
    r = parse_alfa_report(sample())
    keys = [item.op.date for item in r.operations]
    assert keys == sorted(keys)
    first_day = [item.op for item in r.operations if item.op.date == date(2024, 1, 10)]
    # Money rows at 07:00, 07:10, 12:00, then the securities at 23:00 and 23:59.
    assert [op.amount.currency for op in first_day] == ["RUB", "USD", "RUB", FUND, ETF]


def test_buy_includes_accrued_interest_and_fee():
    ops = by_id(parse_alfa_report(sample()))
    assert ops[f"alfa:{ACC}:trade:111"] == Exchange(
        date(2024, 1, 12), sold=m("50500", "RUB"), bought=m(50, BOND), note=f"Покупка: {BOND_NAME}",
        fee=m(35, "RUB"), accrued=m(500, "RUB"),
    )
    for no in ("333", "334"):
        op = ops[f"alfa:{ACC}:trade:{no}"]
        assert (op.sold, op.bought, op.fee, op.accrued) == (m(1010, "RUB"), m(1, BOND), m("0.7", "RUB"), m(10, "RUB"))


def test_sell_receives_price_and_accrued_interest():
    op = by_id(parse_alfa_report(sample()))[f"alfa:{ACC}:trade:555"]
    assert op == Exchange(
        date(2024, 2, 2), sold=m(10, BOND), bought=m(10300, "RUB"), note=f"Продажа: {BOND_NAME}",
        fee=m(7, "RUB"), accrued=m(100, "RUB"),
    )


def test_cash_rows_are_truth_when_deal_table_differs():
    trades = list(TRADES)
    trades[0] = trade("111\r\n222", "11.01.2024 10:00:00", "12.01.2024", BOND, BOND_NAME, "50", "50000.00",
                      nkd="500.00", fee="35.00")
    r = parse_alfa_report(sample(trades=trades))
    assert by_id(r)[f"alfa:{ACC}:trade:111"].sold == m(50500, "RUB")
    assert any("не равна денежным строкам" in w for w in r.warnings)


def test_repo_gives_only_expense_of_closed_pairs():
    r = parse_alfa_report(sample())
    ops = [item.op for item in r.operations]
    repo = [op for op in ops if isinstance(op, Expense) and op.note.startswith(REPO_NOTE)]
    assert sorted(op.amount.amount for op in repo) == [D("0.30"), D("0.50")]
    assert {op.date for op in repo} == {date(2024, 3, 6)}
    # No deal operations for repo legs and nothing for the open pair.
    assert all(FUND not in (op.sold.currency, op.bought.currency) for op in ops if isinstance(op, Exchange))
    assert not any(":repo:R5" in item.external_id for item in r.operations)


def test_open_repo_with_a_cost_gives_expense_on_its_settlement_date():
    pending = [trade("R6", "30.04.2024 18:00:00", "02.05.2024", FUND, FUND_NAME, "10", "30.10",
                     comment="репо ч.2", repo_no="R5", n="x")]
    r = parse_alfa_report(sample(pending=pending))
    op = by_id(r)[f"alfa:{ACC}:repo:R5"]
    assert op == Expense(date(2024, 5, 2), m("0.10", "RUB"), note=f"{REPO_NOTE}: {FUND_NAME}")
    assert any("после конца отчёта" in w for w in r.warnings)


def test_coupon_redemption_tax_withdrawal():
    ops = [item.op for item in parse_alfa_report(sample()).operations]
    coupon = next(op for op in ops if isinstance(op, Income))
    assert coupon.amount == m("1234.56", "RUB")
    assert coupon.note == 'Купон: 4B02-01-12345-A-001P (облигации ПАО "Тест")'
    redemption = next(op for op in ops if isinstance(op, Exchange) and op.note.startswith("Погашение"))
    assert (redemption.date, redemption.sold, redemption.bought) == (date(2024, 4, 1), m(20, BOND2), m(20000, "RUB"))
    tax = next(op for op in ops if isinstance(op, Expense) and op.note.startswith("Налог"))
    assert tax.amount == m(130, "RUB")
    withdrawal = next(op for op in ops if isinstance(op, Withdrawal))
    assert withdrawal.amount == m(1000, "RUB")


def test_redemption_without_name_match_is_ambiguous():
    cash = CASH + [money("2024-04-01", "16:00:01", "Перевод",
                         'полное погашение номинала 4B02-03-11111-A-001P (облигации ПАО "Другой") д.ф.29.03.24',
                         RUB="5000.00")]
    r = parse_alfa_report(sample(cash=cash))
    # The right row matches by issuer name; the other one is reported.
    assert any(isinstance(item.op, Exchange) and item.op.bought == m(20000, "RUB") for item in r.operations)
    assert any("Другой" in w and "без списания бумаг" in w for w in r.warnings)


def test_securities_transfer_in_and_internal_move():
    r = parse_alfa_report(sample(), {FUND: FUND_COST})
    deposits = [item.op for item in r.operations if isinstance(item.op, Deposit) and item.op.amount.currency in (FUND, ETF)]
    assert [(d.date, d.amount, d.cost) for d in deposits] == [
        (date(2024, 1, 10), m(10, FUND), FUND_COST),
        (date(2024, 1, 10), m(5, ETF), None),
    ]
    # The move between storage places on 20.01 gives nothing.
    assert not [item for item in r.operations if item.op.date == date(2024, 1, 20)]


def test_money_deposits_by_currency():
    ops = [item.op for item in parse_alfa_report(sample()).operations]
    totals = defaultdict(D)
    for op in ops:
        if isinstance(op, Deposit) and op.amount.currency in ("RUB", "USD", "EUR"):
            totals[op.amount.currency] += op.amount.amount
    assert totals == {"RUB": D("101001.5"), "USD": D("0.5")}


def test_identical_cash_rows_get_different_ids():
    r = parse_alfa_report(sample())
    ids = [item.external_id for item in r.operations if item.op.date == date(2024, 4, 20)]
    assert len(ids) == 2 and ids[0] != ids[1]
    assert ids[0].endswith(":0") and ids[1].endswith(":1")


def test_ids_are_stable_across_overlapping_exports():
    full = parse_alfa_report(sample())
    late = parse_alfa_report(sample(
        trades=[t for t in TRADES if "2024" in t and ("02.2024" in t or "03.2024" in t or "04.2024" in t)],
        cash=[c for c in CASH if 'settlement_date="2024-01' not in c],
        moves=MOVES[2:],
    ))
    full_ops = by_id(full)
    late_ops = by_id(late)
    assert late_ops
    for ext, op in late_ops.items():
        assert full_ops[ext] == op


def test_securities_list_and_kinds():
    r = parse_alfa_report(sample())
    kinds = {s.isin: (s.name, s.kind) for s in r.securities}
    assert kinds[BOND] == (BOND_NAME, "bond")
    assert kinds[FUND] == (FUND_NAME, "fund")
    assert kinds[ETF] == (ETF_NAME, "fund")
    assert kinds[BOND2] == (BOND2_NAME, "bond")


def test_unknown_rows_give_warnings():
    data = report(
        positions=[position("Валюта", "RUB", "0")],
        cash=[
            money("2024-01-10", "10:00:00", "Что-то новое", "непонятно", RUB="-1.00"),
            money("2024-01-10", "10:00:01", "Расчеты по сделке 999", "c Неизвестно", RUB="-1.00"),
            money("2024-01-10", "10:00:02", "НКД по сделке", "c Неизвестно", RUB="-1.00"),
        ],
        moves=[move("2024-01-10", "10:00:00", BOND, BOND_NAME, "3", "Конвертация")],
    )
    r = parse_alfa_report(data)
    assert r.operations == []
    assert len(r.warnings) == 4


def test_partial_amortization_is_income_with_warning():
    data = report(cash=[money("2024-01-10", "10:00:00", "Перевод", "частичное погашение номинала 4B02 (ПАО Тест)",
                              RUB="100.00")])
    r = parse_alfa_report(data)
    assert [type(item.op) for item in r.operations] == [Income]
    assert r.operations[0].op.asset is None
    # One warning for the amortization, one for the security that is not found.
    assert len(r.warnings) == 2


def test_accrued_only_for_deals_with_accrued_interest():
    r = parse_alfa_report(sample())
    deals = {item.external_id: item.op for item in r.operations if isinstance(item.op, Exchange)}
    assert deals[f"alfa:{ACC}:trade:444"].accrued == m(100, "RUB")
    redemption = next(op for op in deals.values() if op.note.startswith("Погашение"))
    assert redemption.accrued is None
    # A deal without accrued interest.
    data = report(
        trades=[trade("777", "10.01.2024 10:00:00", "11.01.2024", ETF, ETF_NAME, "2", "200.00")],
        cash=[money("2024-01-11", "01:00:00", "Расчеты по сделке 777", f"c {ETF_NAME}", RUB="-200.00")],
    )
    (item,) = parse_alfa_report(data).operations
    assert item.op.accrued is None


COUPON_REGNO = "4B02-01-12345-A-001P"


def test_coupon_asset_by_issuer_name():
    r = parse_alfa_report(sample())
    coupon = next(item.op for item in r.operations if isinstance(item.op, Income))
    assert coupon.asset == BOND
    assert COUPON_REGNO in coupon.note
    assert r.coupon_regnumbers == {COUPON_REGNO, "4B02-02-99999-A-001P"}


def test_coupon_asset_by_regnumbers_wins():
    r = parse_alfa_report(sample(), regnumbers={COUPON_REGNO: BOND2})
    coupon = next(item.op for item in r.operations if isinstance(item.op, Income))
    assert coupon.asset == BOND2


BOND3 = isin("RU000ATST02")
BOND3_NAME = "Тест БО-02"


def two_bonds_of_one_issuer() -> bytes:
    trades = TRADES + [
        trade("888", "10.01.2024 10:00:00", "11.01.2024", BOND3, BOND3_NAME, "3", "3000.00", nkd="30.00"),
    ]
    cash = CASH + [
        money("2024-01-11", "01:00:00", "Расчеты по сделке 888", f"c {BOND3_NAME}", RUB="-2970.00"),
        money("2024-01-11", "01:00:00", "НКД по сделке", f"c {BOND3_NAME}", RUB="-30.00"),
    ]
    return sample(trades=trades, cash=cash)


def test_coupon_with_ambiguous_issuer_needs_regnumbers():
    r = parse_alfa_report(two_bonds_of_one_issuer())
    coupon = next(item.op for item in r.operations if isinstance(item.op, Income))
    assert coupon.asset is None
    assert len(r.warnings) == 1 and "несколько бумаг" in r.warnings[0] and COUPON_REGNO in r.warnings[0]

    r = parse_alfa_report(two_bonds_of_one_issuer(), regnumbers={COUPON_REGNO: BOND3})
    assert next(item.op for item in r.operations if isinstance(item.op, Income)).asset == BOND3
    assert r.warnings == []


def test_coupon_skips_securities_known_as_other_issues():
    r = parse_alfa_report(two_bonds_of_one_issuer(), regnumbers={"4B02-02-55555-A-001P": BOND3})
    assert next(item.op for item in r.operations if isinstance(item.op, Income)).asset == BOND
    assert r.warnings == []


REC = isin("RU000AREC01")
REC_NAME = "Рекорд БО-01"
OFZ = isin("SU12345RMFS")
OFZ_NAME = "ОФЗ 12345"


def coupon_row(day, record=None, regno="4B02-05-77777-A-001P", issuer='ПАО "Рекорд"'):
    tail = f" д.ф.{record}" if record else ""
    return money(day, "15:00:00", "Перевод", f"погашение купона {regno} (облигации {issuer}){tail}", RUB="50.00")


def record_report(*coupons, sell=True) -> bytes:
    """Buy REC settled on 10.05.2024, sell all settled on 20.05.2024."""
    trades = [trade("901", "09.05.2024 10:00:00", "10.05.2024", REC, REC_NAME, "5", "5000.00")]
    cash = [money("2024-05-10", "01:00:00", "Расчеты по сделке 901", f"c {REC_NAME}", RUB="-5000.00")]
    if sell:
        trades.append(trade("902", "19.05.2024 10:00:00", "20.05.2024", REC, REC_NAME, "-5", "5100.00"))
        cash.append(money("2024-05-20", "01:00:00", "Расчеты по сделке 902", f"c {REC_NAME}", RUB="5100.00"))
    return report(trades=trades, cash=cash + list(coupons))


def coupon_asset(data: bytes):
    r = parse_alfa_report(data)
    return next(item.op for item in r.operations if isinstance(item.op, Income)).asset, r.warnings


def test_coupon_uses_holdings_at_record_date():
    # Held at the record date, sold before the payment: the coupon is still found.
    assert coupon_asset(record_report(coupon_row("2024-05-22", "17.05.24"))) == (REC, [])
    # Bought after the record date: not a candidate.
    asset, warnings = coupon_asset(record_report(coupon_row("2024-05-13", "08.05.24")))
    assert asset is None and "нет подходящих бумаг" in warnings[0]


def test_coupon_without_record_date_uses_payment_date():
    assert coupon_asset(record_report(coupon_row("2024-05-15")))[0] == REC
    # Sold before the payment.
    asset, warnings = coupon_asset(record_report(coupon_row("2024-05-22")))
    assert asset is None and len(warnings) == 1


def test_ofz_coupon_by_registration_number():
    data = report(
        trades=[trade("903", "09.05.2024 10:00:00", "10.05.2024", OFZ, OFZ_NAME, "5", "5000.00")],
        cash=[
            money("2024-05-10", "01:00:00", "Расчеты по сделке 903", f"c {OFZ_NAME}", RUB="-5000.00"),
            coupon_row("2024-05-22", "21.05.24", regno="12345RMFS", issuer="Минфин России"),
        ],
    )
    assert coupon_asset(data) == (OFZ, [])


# --- Reconciliation on the real report ------------------------------------------

DATA = Path(__file__).resolve().parent.parent / "data"
# macOS may keep file names decomposed (NFD): compare in NFC.
REAL = sorted(p for p in DATA.glob("*.xml") if unicodedata.normalize("NFC", p.name).startswith("Брокерский"))
# Purchase prices chosen by the user (balance price of the broker), RUB per piece x quantity.
REAL_COSTS = {
    "RU000A101NZ2": Money(D("1.117") * 1600, "RUB"),
    "RU000A1006W1": Money(D("1822") * 1, "RUB"),
    "RU000A100Q43": Money(D("1152.19") * 4, "RUB"),
}
REAL_REPO_TOTAL = D("30.00")  # "Маржинальное кредитование" in the analytics of the broker.


def _groups(data: bytes) -> dict[str, D]:
    """Totals of Trades2/Tablix7 (oper_group -> RUB)."""
    import xml.etree.ElementTree as ET

    result = {}
    for el in ET.fromstring(data).iter():
        if el.tag.endswith("}oper_group") and el.get("oper_group"):
            for p in el.iter():
                if p.tag.endswith("}p_code6") and p.get("p_code6") == "RUB":
                    result[el.get("oper_group")] = D(p.get("volume6"))
    return result


def _deal_nkd_rows(data: bytes) -> list[D]:
    """Amounts of 'НКД по сделке' money rows that are not repo."""
    import xml.etree.ElementTree as ET

    result = []
    for ot in ET.fromstring(data).iter():
        if ot.tag.endswith("}oper_type") and ot.get("oper_type") == "НКД по сделке":
            comment = next(c for c in ot if c.tag.endswith("}comment"))
            if comment.get("comment", "").startswith("репо"):
                continue
            for p in comment.iter():
                if p.tag.endswith("}p_code") and p.get("volume"):
                    result.append(abs(D(p.get("volume"))))
    return result


@pytest.mark.skipif(not REAL, reason="no real Alfa report in data/")
def test_real_report_reconciles():
    data = REAL[0].read_bytes()
    r = parse_alfa_report(data, REAL_COSTS)
    assert r.warnings == []
    acc = replay(r)
    assert acc.balances(date(9999, 12, 31)) == r.expected

    ops = [item.op for item in r.operations]
    groups = _groups(data)
    coupons = sum(op.amount.amount for op in ops if isinstance(op, Income) and op.note.startswith("Купон"))
    assert coupons == groups["Купоны"]
    fees = sum(op.fee.amount for op in ops if isinstance(op, Exchange) and op.fee)
    assert fees == -groups["Списано по тарифам Банка"]
    repo = sum(op.amount.amount for op in ops if isinstance(op, Expense) and op.note.startswith(REPO_NOTE))
    assert repo == REAL_REPO_TOTAL
    # "Внесено по распоряжению Клиента" does not count the money moved in from another broker.
    client = sum(
        op.amount.amount for op in ops
        if isinstance(op, Deposit) and op.amount.currency == "RUB" and "ИИС" not in op.note
    )
    assert client == groups["Внесено по распоряжению Клиента"]

    costs = {op.amount.currency: op.cost for op in ops if isinstance(op, Deposit) and is_security(op.amount.currency)}
    for code, cost in REAL_COSTS.items():
        assert costs[code] == cost
    assert all(costs[c] is None for c in costs if c not in REAL_COSTS)

    ids = [item.external_id for item in r.operations]
    assert len(ids) == len(set(ids))
    assert ids == [item.external_id for item in parse_alfa_report(data, REAL_COSTS).operations]

    # Accrued interest: every deal with an 'НКД по сделке' row has it, and the totals match.
    deals = [op for op in ops if isinstance(op, Exchange) and not op.note.startswith("Погашение")]
    accrued = sum(op.accrued.amount for op in deals if op.accrued)
    assert sum(1 for op in deals if op.accrued) == len(_deal_nkd_rows(data))
    assert accrued == sum(_deal_nkd_rows(data))

    # Without regnumbers every coupon finds its security; one reg. number is one security.
    coupons = [op for op in ops if isinstance(op, Income)]
    assert all(op.asset for op in coupons)
    by_regno = defaultdict(set)
    for op in coupons:
        by_regno[op.note.split()[1]].add(op.asset)
    assert all(len(assets) == 1 for assets in by_regno.values())
    assert set(by_regno) <= r.coupon_regnumbers
