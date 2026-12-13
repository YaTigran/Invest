import sqlite3
from datetime import date
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from invest import Currency, Money, StaticRateProvider
from invest.accounts import BrokerageAccount, CryptoAccount, Deposit, Exchange, Income
from invest.prices import MarketRates, StaticCryptoPrices
from invest.profit import asset_profits
from invest.storage import SCHEMA_VERSION, Storage, StorageError
from invest.web import create_app

RUB, USD = Currency.RUB, Currency.USD
D1 = date(2026, 1, 10)
D2 = date(2026, 2, 10)
D3 = date(2026, 3, 10)
D4 = date(2026, 4, 10)
OFZ = "RU000A10D533"
LSR = "RU000A102T63"
GOLD = "RU000A101NZ2"


class Prices:
    def __init__(self, table):
        self.table = table

    def price_rub(self, isin, on):
        dates = sorted(d for d in self.table.get(isin, {}) if d <= on)
        if not dates:
            raise LookupError(f"Нет цены {isin}")
        return D(str(self.table[isin][dates[-1]]))


RATES = MarketRates(
    fiat=StaticRateProvider({USD: {D1: "90", D3: "100"}, Currency.EUR: {D1: "100"}}),
    crypto=StaticCryptoPrices({"BTC": {D1: "40000", D3: "50000"}, "ETH": {D1: "2000"}}),
    securities=Prices({OFZ: {D1: "1005", D4: "1010"}, GOLD: {D1: "2", D4: "3"}}),
)


def m(amount, asset):
    return Money(D(str(amount)), asset)


def ops(account):
    return [(account.id, op) for op in account.operations]


def test_bond_net_coupon_and_closed_position():
    acc = BrokerageAccount("br")
    acc.deposit(D1, m(10000, RUB))
    # Bond 1: 5 pieces at 100% + 5 RUB of accrued interest each, fee 3.
    acc.exchange(D1, sold=m(5025, RUB), bought=m(5, OFZ), fee=m(3, RUB), accrued=m(25, RUB))
    acc.income(D2, m(35, RUB), "купон", asset=OFZ)  # 7 per piece
    # Bond 2: bought, a coupon, then redeemed at face.
    acc.exchange(D1, sold=m(1990, RUB), bought=m(2, LSR), accrued=m(10, RUB))
    acc.income(D2, m(30, RUB), "купон", asset=LSR)
    acc.exchange(D3, sold=m(2, LSR), bought=m(2000, RUB))
    acc.income(D3, m(500, RUB), "доход без бумаги")  # not a payment of any asset

    items = {x.asset: x for x in asset_profits(ops(acc), acc.balances(D4), RUB, RATES, D4)}
    ofz, lsr = items[OFZ], items[LSR]
    assert ofz.is_open and ofz.quantity == 5
    assert (ofz.invested, ofz.fees, ofz.payments, ofz.accrued_paid) == (D(5025), D(3), D(35), D(25))
    assert ofz.payments_net == D(10)  # 35 - 25: the net coupon
    assert ofz.value == D(5050)  # 5 × 1010
    assert ofz.result == D(57)  # 35 + 5050 - 5025 - 3
    assert ofz.price_result == D(47)
    assert ofz.first_date == D1 and ofz.last_date == D2

    assert not lsr.is_open and lsr.value == 0
    assert (lsr.invested, lsr.proceeds, lsr.payments) == (D(1990), D(2000), D(30))
    assert lsr.result == D(40) and lsr.payments_net == D(20) and lsr.price_result == D(20)
    assert lsr.rate == D(40) / D(1990)
    # Open positions first.
    assert [x.asset for x in asset_profits(ops(acc), acc.balances(D4), RUB, RATES, D4)] == [OFZ, LSR]


def test_report_currency_uses_rate_of_each_date():
    acc = BrokerageAccount("br").deposit(D1, m(9000, RUB))
    acc.exchange(D1, sold=m(9000, RUB), bought=m(9, OFZ))   # 100 USD at 90
    acc.exchange(D3, sold=m(9, OFZ), bought=m(10000, RUB))  # 100 USD at 100
    x = asset_profits(ops(acc), acc.balances(D4), USD, RATES, D4)[0]
    assert (x.invested, x.proceeds, x.result) == (D(100), D(100), D(0))


def test_deposit_with_cost_withdrawal_and_crypto():
    br = BrokerageAccount("br").deposit(D1, m(1000, GOLD), cost=m(1117, RUB))  # moved from another broker
    ex = CryptoAccount("ex")
    ex.deposit(D1, m(1, "BTC"))                                   # at market: 40000 × 90
    ex.exchange(D1, sold=m("0.1", "BTC"), bought=m(2, "ETH"))     # crypto for crypto
    ex.income(D3, m("0.01", "BTC"), "staking")                    # already in the value
    ex.withdraw(D3, m("0.5", "BTC"))                              # out of the portfolio
    allops = ops(br) + ops(ex)
    holdings = {**br.balances(D4), **ex.balances(D4)}
    items = {x.asset: x for x in asset_profits(allops, holdings, RUB, RATES, D4)}
    assert items[GOLD].invested == D(1117) and items[GOLD].value == D(3000)
    btc = items["BTC"]
    assert btc.invested == D(3600000)
    assert btc.proceeds == D("360000") + D("0.5") * 50000 * 100  # sold for ETH + withdrawn
    assert btc.value == D("0.41") * 50000 * 100
    assert btc.payments == 0
    assert items["ETH"].invested == D(360000)


def test_internal_transfer_does_not_change_result():
    s = Storage(":memory:")
    a = s.create_account("A", "brokerage")
    b = s.create_account("B", "brokerage")
    s.add_deposit(a.id, D1, m(5025, RUB))
    s.add_operation(a.id, Exchange(D1, m(5025, RUB), m(5, OFZ), accrued=m(25, RUB)))
    s.add_transfer(a.id, b.id, D2, m(5, OFZ))
    portfolio = s.load_portfolio()
    holdings = {OFZ: sum((sub.balances(D4).get(OFZ, D(0)) for sub in portfolio.sub_accounts), D(0))}
    x = asset_profits(s.ordered_operations(), holdings, RUB, RATES, D4)[0]
    assert x.invested == D(5025) and x.proceeds == 0 and x.value == D(5050)
    assert x.accounts == {a.id, b.id}


def test_accrued_and_income_asset_validation():
    acc = BrokerageAccount("br").deposit(D1, m(10000, RUB))
    with pytest.raises(ValueError, match="part of the fiat side"):
        acc.exchange(D1, sold=m(100, RUB), bought=m(1, OFZ), accrued=m(200, RUB))
    with pytest.raises(ValueError, match="needs a deal of a security"):
        CryptoAccount("ex").deposit(D1, m(100, "USDT")).exchange(D1, m(100, "USDT"), m(1, "ETH"), accrued=m(1, "USDT"))
    with pytest.raises(ValueError, match="Income source must be a security"):
        acc.income(D1, m(1, RUB), asset="BTC")


V4_SCHEMA = """
CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    type TEXT NOT NULL CHECK (type IN ('deposit', 'withdrawal', 'exchange', 'income', 'tax_refund', 'expense')),
    date TEXT NOT NULL, amount TEXT NOT NULL, currency TEXT NOT NULL,
    bought_amount TEXT, bought_currency TEXT, fee_amount TEXT, fee_currency TEXT,
    counterparty TEXT REFERENCES accounts(id), transfer_id INTEGER, note TEXT NOT NULL DEFAULT '',
    cost_amount TEXT, cost_currency TEXT, external_id TEXT);
CREATE INDEX operations_account ON operations(account_id, date, id);
CREATE UNIQUE INDEX operations_external ON operations(external_id) WHERE external_id IS NOT NULL;
CREATE TABLE securities (isin TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'other');
INSERT INTO accounts (id, name, kind) VALUES ('br-1', 'ИИС', 'brokerage');
INSERT INTO operations (account_id, type, date, amount, currency, external_id)
    VALUES ('br-1', 'deposit', '2026-01-10', '10000', 'RUB', 'x:1');
INSERT INTO operations (account_id, type, date, amount, currency, bought_amount, bought_currency, external_id)
    VALUES ('br-1', 'exchange', '2026-01-10', '5025', 'RUB', '5', 'RU000A10D533', 'x:2');
INSERT INTO operations (account_id, type, date, amount, currency, note, external_id)
    VALUES ('br-1', 'income', '2026-02-10', '35', 'RUB', 'купон', 'x:3');
PRAGMA user_version = 4;
"""


def test_migration_from_v4_and_reimport_fills_accrued_and_asset(tmp_path):
    path = tmp_path / "invest.db"
    c = sqlite3.connect(path)
    c.executescript(V4_SCHEMA)
    c.close()
    s = Storage(path)
    assert s._conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert (tmp_path / "invest.db.bak-v4").exists()
    assert len(s.list_operations()) == 3

    items = [
        ("x:1", Deposit(D1, m(10000, RUB))),
        ("x:2", Exchange(D1, m(5025, RUB), m(5, OFZ), accrued=m(25, RUB))),
        ("x:3", Income(D2, m(35, RUB), "купон", asset=OFZ)),
        ("x:4", Income(D3, m(35, RUB), "купон", asset=OFZ)),
    ]
    st = s.import_operations("br-1", items)
    assert (st.added, st.skipped, st.enriched) == (1, 3, 2)
    rows = {r.external_id: r for r in s.list_operations()}
    assert rows["x:2"].accrued_amount == D(25) and rows["x:2"].accrued_currency == RUB
    assert rows["x:3"].ref_asset == OFZ and rows["x:4"].ref_asset == OFZ
    # A second import changes nothing.
    assert s.import_operations("br-1", items).enriched == 0
    # A bad accrued amount is rejected and nothing is saved.
    with pytest.raises(StorageError, match="НКД"):
        s.import_operations("br-1", [("x:5", Exchange(D3, m(10, RUB), m(1, OFZ), accrued=m(20, RUB)))])


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(storage=Storage(":memory:"), rates=RATES, frontend_dist=tmp_path / "nope", warm_prices=False))


def test_api_profit(client):
    ok = lambda r: (r.status_code in (200, 201)) or pytest.fail(r.text)  # noqa: E731
    aid = client.post("/api/accounts", json={"name": "ИИС", "kind": "brokerage"}).json()["id"]
    ok(client.post("/api/operations", json={"type": "deposit", "account_id": aid, "date": str(D1), "amount": "10000", "currency": "RUB"}))
    r = client.post("/api/operations", json={
        "type": "exchange", "account_id": aid, "date": str(D1), "amount": "5025", "currency": "RUB",
        "bought_amount": "5", "bought_currency": OFZ, "fee_amount": "3", "fee_currency": "RUB", "accrued_amount": "25"})
    ok(r)
    assert r.json()[0]["accrued_amount"] == "25" and r.json()[0]["accrued_currency"] == "RUB"
    r = client.post("/api/operations", json={
        "type": "income", "account_id": aid, "date": str(D2), "amount": "35", "currency": "RUB", "ref_asset": OFZ})
    ok(r)
    assert r.json()[0]["ref_asset"] == OFZ
    assert client.post("/api/operations", json={
        "type": "income", "account_id": aid, "date": str(D2), "amount": "1", "currency": "RUB", "ref_asset": "BTC"}).status_code == 422

    p = client.get("/api/profit", params={"currency": "RUB", "on": str(D4)}).json()
    row = p["assets"][0]
    assert row["asset"] == OFZ and row["status"] == "open" and row["quantity"] == "5"
    assert (row["invested"], row["payments"], row["accrued_paid"], row["payments_net"]) == ("5025.00", "35.00", "25.00", "10.00")
    assert (row["value"], row["result"], row["price_result"], row["fees"]) == ("5050.00", "57.00", "47.00", "3.00")
    assert p["totals"]["result"] == "57.00"
    # Main positions do not change: no payments there.
    s = client.get("/api/summary", params={"currency": "RUB", "on": str(D4)}).json()
    assert {x["currency"]: x["pnl"] for x in s["positions"]}[OFZ] == "22.00"  # 5050 - (5025 + 3)


def test_tax_refunds_are_one_row(client):
    ok = lambda r: (r.status_code in (200, 201)) or pytest.fail(r.text)  # noqa: E731
    aid = client.post("/api/accounts", json={"name": "ИИС", "kind": "brokerage"}).json()["id"]
    cash = client.post("/api/accounts", json={"name": "Наличные", "kind": "cash"}).json()["id"]
    ok(client.post("/api/operations", json={"type": "tax_refund", "account_id": aid, "date": str(D2), "amount": "57596.21", "currency": "RUB"}))
    ok(client.post("/api/operations", json={"type": "tax_refund", "account_id": cash, "date": str(D3), "amount": "26000", "currency": "RUB"}))
    p = client.get("/api/profit", params={"currency": "RUB", "on": str(D4)}).json()
    (row,) = p["assets"]
    assert (row["asset"], row["name"], row["status"], row["kind"]) == ("TAX_REFUND", "Возвраты налога", "tax_refund", "tax_refund")
    assert (row["payments"], row["payments_net"], row["result"], row["invested"], row["price_result"]) == (
        "83596.21", "83596.21", "83596.21", "0.00", "0.00")
    assert (row["first_date"], row["last_date"], row["rate"]) == (str(D2), str(D3), None)
    assert p["totals"]["result"] == "83596.21"


def test_other_expenses_row(client):
    ok = lambda r: (r.status_code in (200, 201)) or pytest.fail(r.text)  # noqa: E731
    aid = client.post("/api/accounts", json={"name": "ИИС", "kind": "brokerage"}).json()["id"]
    for body in (
        {"type": "tax_refund", "amount": "52000"},
        {"type": "expense", "amount": "26000", "note": "половина возврата отдана"},
        {"type": "withdrawal", "amount": "26000"},
        {"type": "expense", "amount": "30"},
    ):
        ok(client.post("/api/operations", json={"account_id": aid, "date": str(D2), "currency": "RUB", **body}))
    p = client.get("/api/profit", params={"currency": "RUB", "on": str(D4)}).json()
    rows = {r["asset"]: r for r in p["assets"]}
    exp = rows["OTHER_EXPENSES"]
    assert (exp["name"], exp["status"], exp["kind"]) == ("Прочие расходы", "expense", "expense")
    assert (exp["expenses"], exp["result"], exp["payments_net"], exp["price_result"]) == ("26030.00", "-26030.00", "0.00", "0.00")
    assert rows["TAX_REFUND"]["result"] == "52000.00"
    t = p["totals"]
    assert (t["result"], t["expenses"], t["payments_net"], t["price_result"]) == ("25970.00", "26030.00", "52000.00", "0.00")
