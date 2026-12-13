import sqlite3
from datetime import date
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from invest import Currency, Money, StaticRateProvider, calculate_return
from invest.accounts import BrokerageAccount, CashAccount, CryptoAccount, Deposit, Exchange, Expense, Income, TaxRefund
from invest.costbasis import build_cost_basis
from invest.money import is_security
from invest.prices import MarketRates, StaticCryptoPrices
from invest.storage import SCHEMA_VERSION, SecurityRow, Storage, StorageError
from invest.web import create_app

RUB, USD = Currency.RUB, Currency.USD
D0 = date(2025, 12, 31)
D1 = date(2026, 1, 10)
D2 = date(2026, 1, 20)
D3 = date(2026, 1, 31)

OFZ = "RU000A10D533"   # bond
GOLD = "RU000A101NZ2"  # fund


class Prices:
    """RUB for 1 piece by date (last earlier date)."""

    def __init__(self, table):
        self.table = table

    def price_rub(self, isin, on):
        dates = sorted(d for d in self.table.get(isin, {}) if d <= on)
        if not dates:
            raise LookupError(f"Нет цены {isin}")
        return D(str(self.table[isin][dates[-1]]))


RATES = MarketRates(
    fiat=StaticRateProvider({USD: {D1: "90", D2: "100"}, Currency.EUR: {D1: "100"}}),
    crypto=StaticCryptoPrices({"BTC": {D1: "40000"}}),
    securities=Prices({OFZ: {D1: "830", D2: "850"}, GOLD: {D1: "2", D2: "2.5"}}),
)


def m(amount, asset):
    return Money(D(str(amount)), asset)


def test_isin_is_a_security_and_crypto_is_not():
    assert is_security(OFZ) and is_security("IE00BK224L29")
    assert not is_security("RU000A10D534")  # wrong check digit
    assert not is_security("BTC") and not is_security("USDT") and not is_security("RUB")


def test_brokerage_buy_coupon_margin_and_value():
    acc = BrokerageAccount("br", "Брокер")
    acc.deposit(D1, m(10000, RUB))
    # Buy 12 bonds for 9960 + 120 accrued interest, fee 7: cash goes to -87 (margin is allowed).
    acc.exchange(D1, sold=m(10080, RUB), bought=m(12, OFZ), fee=m(7, RUB))
    acc.income(D2, m(300, RUB), note="купон")
    acc.expense(D2, m("0.5", RUB), note="перенос позиции")
    assert acc.balances(D1) == {RUB: D(-87), OFZ: D(12)}
    assert acc.balances(D2) == {RUB: D("212.5"), OFZ: D(12)}
    assert acc.value(D2, RUB, RATES) == m("10412.5", RUB)  # 12 × 850 + 212.5
    r = calculate_return(acc, D0, D2, RUB, RATES)
    assert r.net_flows == m(10000, RUB)  # coupon and expense are not flows
    assert r.profit == m("412.5", RUB)


def test_brokerage_rules():
    acc = BrokerageAccount("br")
    with pytest.raises(ValueError, match="Crypto is not allowed"):
        acc.deposit(D1, m(1, "BTC"))
    acc.deposit(D1, m(5, OFZ))
    with pytest.raises(ValueError, match="Negative"):
        acc.exchange(D2, sold=m(6, OFZ), bought=m(5000, RUB))  # securities cannot go below zero
    with pytest.raises(ValueError, match="Securities are not allowed"):
        CryptoAccount("ex").deposit(D1, m(5, OFZ))
    with pytest.raises(ValueError, match="Only fiat"):
        CashAccount("cash").deposit(D1, m(5, OFZ))
    with pytest.raises(ValueError, match="Negative"):
        CashAccount("cash").withdraw(D1, m(1, RUB))  # no margin outside brokerage
    with pytest.raises(ValueError, match="Deposit cost must be fiat"):
        acc.deposit(D1, m(1, GOLD), cost=m(1, "BTC"))


def test_cost_basis_uses_deposit_cost_and_expense():
    ops = [
        ("br", op)
        for op in BrokerageAccount("br")
        .deposit(D1, m(1000, GOLD), cost=m("1117", RUB))   # bought elsewhere at 1.117
        .deposit(D1, m(100, RUB))
        .expense(D2, m(40, RUB))
        .operations
    ]
    cb = build_cost_basis(ops, D3, RATES)
    gold = cb.position("br", GOLD)
    assert gold.avg_price(RUB) == D("1.117")  # not the market price 2 of D1
    assert gold.avg_price(USD) == D("1117") / D(90) / 1000
    assert cb.position("br", RUB).quantity == D(60)


def test_storage_brokerage_import_is_idempotent():
    s = Storage(":memory:")
    acc = s.create_account("Альфа", "brokerage")
    items = [
        ("x:1", Deposit(D1, m(10000, RUB))),
        ("x:2", Exchange(D1, m(10080, RUB), m(12, OFZ), fee=m(7, RUB))),
        ("x:3", Income(D2, m(300, RUB), "купон")),
        ("x:4", Deposit(D1, m(1000, GOLD), cost=m(1117, RUB))),
        ("x:5", Expense(D2, m("0.5", RUB))),
    ]
    st = s.import_operations(acc.id, items)
    assert (st.added, st.skipped) == (5, 0)
    st = s.import_operations(acc.id, items + [("x:6", Income(D3, m(10, RUB)))])
    assert (st.added, st.skipped) == (1, 5)
    rows = s.list_operations(acc.id)
    assert len(rows) == 6
    gold = next(r for r in rows if r.currency == GOLD)
    assert gold.cost_amount == D(1117) and gold.cost_currency == RUB and gold.external_id == "x:4"
    assert next(r for r in rows if r.external_id == "x:5").type == "expense"
    assert s.load_portfolio()[acc.id].balances(D3) == {RUB: D("222.5"), OFZ: D(12), GOLD: D(1000)}

    # The same external ids cannot go to another account.
    other = s.create_account("Другой", "brokerage")
    with pytest.raises(StorageError, match="другой счёт"):
        s.import_operations(other.id, items[:1])
    # A bad import saves nothing.
    with pytest.raises(StorageError):
        s.import_operations(acc.id, [("y:1", Exchange(D3, m(100, OFZ), m(1, RUB)))])
    assert len(s.list_operations(acc.id)) == 6

    s.save_securities([SecurityRow(OFZ, "ОФЗ 26254", "bond"), SecurityRow(GOLD, "Золото", "fund")])
    s.save_securities([SecurityRow(GOLD, "БПИФ Золото", "fund")])
    assert [(x.isin, x.name) for x in s.list_securities()] == [(GOLD, "БПИФ Золото"), (OFZ, "ОФЗ 26254")]


V3_SCHEMA = """
CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    type TEXT NOT NULL CHECK (type IN ('deposit', 'withdrawal', 'exchange', 'income', 'tax_refund')),
    date TEXT NOT NULL, amount TEXT NOT NULL, currency TEXT NOT NULL,
    bought_amount TEXT, bought_currency TEXT, fee_amount TEXT, fee_currency TEXT,
    counterparty TEXT REFERENCES accounts(id), transfer_id INTEGER, note TEXT NOT NULL DEFAULT '');
CREATE INDEX operations_account ON operations(account_id, date, id);
INSERT INTO accounts (id, name, kind) VALUES ('cash-1', 'Наличные', 'cash');
INSERT INTO operations (account_id, type, date, amount, currency, note)
    VALUES ('cash-1', 'deposit', '2026-01-10', '1000', 'RUB', 'зарплата');
INSERT INTO operations (account_id, type, date, amount, currency)
    VALUES ('cash-1', 'tax_refund', '2026-01-20', '52000', 'RUB');
PRAGMA user_version = 3;
"""


def test_migration_from_v3(tmp_path):
    path = tmp_path / "invest.db"
    c = sqlite3.connect(path)
    c.executescript(V3_SCHEMA)
    c.close()
    s = Storage(path)
    assert s._conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert (tmp_path / "invest.db.bak-v3").exists()
    assert [(o.type, o.amount, o.note) for o in reversed(s.list_operations())] == [
        ("deposit", D(1000), "зарплата"),
        ("tax_refund", D(52000), ""),
    ]
    s.add_expense("cash-1", D2, m(100, RUB))
    s.import_operations("cash-1", [("e:1", TaxRefund(D3, m(1, RUB)))])
    s.save_securities([SecurityRow(OFZ, "ОФЗ 26254", "bond")])
    assert s.load_portfolio()["cash-1"].balances(D3) == {RUB: D(52901)}


@pytest.fixture
def client(tmp_path):
    app = create_app(storage=Storage(":memory:"), rates=RATES, frontend_dist=tmp_path / "nope", warm_prices=False)
    return TestClient(app)


def test_api_brokerage_flow(client):
    acc = client.post("/api/accounts", json={"name": "Альфа", "kind": "brokerage"}).json()
    aid = acc["id"]
    ok = lambda r: (r.status_code in (200, 201)) or pytest.fail(r.text)  # noqa: E731
    ok(client.post("/api/operations", json={"type": "deposit", "account_id": aid, "date": str(D1), "amount": "10000", "currency": "RUB"}))
    ok(client.post("/api/operations", json={
        "type": "exchange", "account_id": aid, "date": str(D1), "amount": "10080", "currency": "RUB",
        "bought_amount": "12", "bought_currency": OFZ, "fee_amount": "7", "fee_currency": "RUB"}))
    r = client.post("/api/operations", json={
        "type": "deposit", "account_id": aid, "date": str(D1), "amount": "1000", "currency": GOLD,
        "cost_amount": "1117", "cost_currency": "RUB"})
    ok(r)
    dep = r.json()[0]
    assert dep["cost_amount"] == "1117" and dep["cost_currency"] == "RUB"
    ok(client.post("/api/operations", json={"type": "expense", "account_id": aid, "date": str(D2), "amount": "0.5", "currency": "RUB"}))

    # Cost is required in pairs; a security with no price is rejected early.
    assert client.post("/api/operations", json={
        "type": "deposit", "account_id": aid, "date": str(D1), "amount": "1", "currency": GOLD, "cost_amount": "1"}).status_code == 422
    assert client.post("/api/operations", json={
        "type": "deposit", "account_id": aid, "date": str(D1), "amount": "1", "currency": "US0378331005"}).status_code == 422

    s = client.get("/api/summary", params={"currency": "RUB", "on": str(D2)}).json()
    assert s["total"] == "12612.50"  # -87.5 RUB + 12 × 850 + 1000 × 2.5
    pos = {p["currency"]: p for p in s["positions"]}
    assert pos[GOLD]["avg_price"] == "1.12" and pos[GOLD]["name"] is None
    assert pos[OFZ]["avg_price"] == "840.58"  # (10080 + 7) / 12
    assert pos["RUB"]["amount"] == "-87.5"

    # /api/prices lists crypto only.
    assert client.get("/api/prices").json()["assets"] == []


def test_api_securities_check_and_import_needs_brokerage(client):
    r = client.get("/api/securities/check", params={"isin": OFZ}).json()
    assert r["ok"] is True and r["price"] == "850.00"
    assert client.get("/api/securities/check", params={"isin": "BTC"}).json()["ok"] is False
    cash = client.post("/api/accounts", json={"name": "Кошелёк", "kind": "cash"}).json()
    r = client.post("/api/import/alfa", params={"account_id": cash["id"]}, content=b"<x/>")
    assert r.status_code == 422


def test_deal_price_fallback_for_securities_unknown_to_moex():
    from invest.dealprices import DealPriceFallback
    from invest.securities import StaticSecurityPrices, UnknownSecurity

    SIBN = "RU000A10C1S1"
    s = Storage(":memory:")
    acc = s.create_account("Альфа", "brokerage")
    s.import_operations(acc.id, [
        ("a", Deposit(D1, m(200000, RUB))),
        ("b", Exchange(D1, m("114448.21", RUB), m(13, SIBN), fee=m("0.91", RUB))),
    ])
    fx = StaticRateProvider({USD: {D1: "90"}})
    prices = DealPriceFallback(StaticSecurityPrices({OFZ: {D1: "830"}}), s.ordered_operations, lambda: s.revision, fx)
    assert prices.price_rub(OFZ, D2) == D(830)  # known to the primary source
    assert prices.price_rub(SIBN, D2) == D("114448.21") / 13  # fee is not a part of the price
    assert prices.uses_deal_price(SIBN) and not prices.uses_deal_price(OFZ)
    with pytest.raises(LookupError, match="своих сделок до этой даты нет"):
        prices.price_rub(SIBN, D0)
    with pytest.raises(UnknownSecurity):
        prices.price_rub("US0378331005", D2)
    # A new deal changes the price (the table is built again after a write).
    s.import_operations(acc.id, [("c", Exchange(D2, m(10, SIBN), m(85000, RUB)))])
    assert prices.price_rub(SIBN, D3) == D(8500)


def test_api_fiat_positions_stay_per_account(client):
    ok = lambda r: (r.status_code in (200, 201)) or pytest.fail(r.text)  # noqa: E731
    cash = client.post("/api/accounts", json={"name": "Наличные", "kind": "cash"}).json()["id"]
    br = client.post("/api/accounts", json={"name": "ИИС", "kind": "brokerage"}).json()["id"]
    ok(client.post("/api/operations", json={"type": "deposit", "account_id": cash, "date": str(D1), "amount": "25000", "currency": "RUB"}))
    ok(client.post("/api/operations", json={"type": "deposit", "account_id": br, "date": str(D1), "amount": "5000", "currency": "RUB"}))
    ok(client.post("/api/operations", json={
        "type": "exchange", "account_id": br, "date": str(D1), "amount": "9960", "currency": "RUB",
        "bought_amount": "12", "bought_currency": OFZ}))
    ok(client.post("/api/operations", json={
        "type": "exchange", "account_id": br, "date": str(D1), "amount": "1660", "currency": "RUB",
        "bought_amount": "2", "bought_currency": OFZ}))
    s = client.get("/api/summary", params={"currency": "RUB", "on": str(D2)}).json()
    rub = sorted((p["account_name"], p["amount"]) for p in s["positions"] if p["currency"] == "RUB")
    assert rub == [("ИИС", "-6620"), ("Наличные", "25000")]  # not one row of 18380
    ofz = [p for p in s["positions"] if p["currency"] == OFZ]
    assert len(ofz) == 1 and ofz[0]["amount"] == "14" and ofz[0]["account_id"] is None
    assert s["total"] == "30280.00"  # 25000 - 6620 + 14 × 850
