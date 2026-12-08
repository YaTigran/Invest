import io
import sqlite3
import urllib.error
from datetime import date, datetime, timezone
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from invest import CashAccount, Currency, Money, StaticRateProvider, calculate_return
from invest.accounts import CryptoAccount
from invest.prices import BinancePriceProvider, MarketRates, StaticCryptoPrices, UnknownAsset
from invest.marketdata import MarketDataStore
from invest.storage import SCHEMA_VERSION, Storage
from invest.web import create_app

RUB, USD = Currency.RUB, Currency.USD
D0 = date(2023, 12, 31)
D1 = date(2024, 1, 1)
D11 = date(2024, 1, 11)
D21 = date(2024, 1, 21)

RATES = MarketRates(
    fiat=StaticRateProvider({USD: {D1: "90", D11: "95", D21: "100"}, Currency.EUR: {D1: "100"}}),
    crypto=StaticCryptoPrices({"BTC": {D1: "40000", D21: "50000"}}, change_24h=D("0.0123")),
)


def m(amount, asset):
    return Money(D(str(amount)), asset)


def crypto_account() -> CryptoAccount:
    acc = CryptoAccount("ex", "Биржа")
    acc.deposit(D1, m(1000, "USDT"))
    acc.exchange(D1, sold=m(800, "USDT"), bought=m("0.02", "BTC"), fee=m("0.0001", "BTC"))
    acc.income(D11, m("0.0001", "BTC"), note="staking")
    return acc


# --- domain -------------------------------------------------------------------


def test_crypto_balances_with_fee_and_income():
    acc = crypto_account()
    assert acc.balances(D1) == {"USDT": D(200), "BTC": D("0.0199")}
    assert acc.balances(D21) == {"USDT": D(200), "BTC": D("0.0200")}
    # Exchange, fee and income are not flows.
    assert [f.amount for f in acc.flows(D0, D21)] == [m(1000, "USDT")]


def test_crypto_return_in_usd_and_rub():
    acc = crypto_account()
    usd = calculate_return(acc, D0, D21, USD, RATES)
    assert usd.start_value == m(0, USD)
    assert usd.end_value == m(1200, USD)  # 0.02 BTC * 50000 + 200 USDT
    assert usd.net_flows == m(1000, USD)
    assert usd.profit == m(200, USD)
    assert usd.rate == D(200) / D(1000)  # empty at start: the deposit works the whole period

    rub = calculate_return(acc, D0, D21, RUB, RATES)
    # end 1200 * 100; flow 1000 USDT * 90 on D1
    assert rub.profit == m(1200 * 100 - 1000 * 90, RUB)


def test_crypto_value_uses_price_times_cbr_usd():
    acc = crypto_account()
    # D11: BTC 40000 (last known), USD 95 -> 0.02 BTC * 40000 * 95 + 200 * 95
    assert acc.value(D11, RUB, RATES) == m((D("0.02") * 40000 + 200) * 95, RUB)


def test_crypto_fee_cannot_make_balance_negative():
    acc = CryptoAccount("ex").deposit(D1, m("0.01", "BTC"))
    with pytest.raises(ValueError, match="Negative BTC"):
        acc.withdraw(D11, m("0.01", "BTC"), fee=m("0.0001", "BTC"))


def test_cash_rejects_crypto_income_and_fee():
    cash = CashAccount("c").deposit(D1, m(100, USD))
    with pytest.raises(ValueError, match="Only fiat"):
        cash.deposit(D1, m(1, "BTC"))
    with pytest.raises(ValueError, match="Income"):
        cash.income(D1, m(1, USD))
    with pytest.raises(ValueError, match="Fees"):
        cash.withdraw(D1, m(10, USD), fee=m(1, USD))


def test_asset_codes_are_normalised():
    assert Money(1, "btc").currency == "BTC"
    assert Money(1, "usd").currency is Currency.USD
    with pytest.raises(ValueError):
        Money(1, "B T C")


# --- API ----------------------------------------------------------------------


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(storage=Storage(":memory:"), rates=RATES, frontend_dist=tmp_path / "x", warm_prices=False))


def acc(client, kind, name="x"):
    r = client.post("/api/accounts", json={"name": name, "kind": kind})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def post(client, **body):
    return client.post("/api/operations", json=body)


def test_api_crypto_flow(client):
    ex = acc(client, "crypto", "Биржа")
    assert post(client, type="deposit", account_id=ex, date="2024-01-01", amount="1000", currency="usdt").status_code == 201
    r = post(
        client, type="exchange", account_id=ex, date="2024-01-01", amount="800", currency="USDT",
        bought_amount="0.02", bought_currency="BTC", fee_amount="0.0001", fee_currency="BTC",
    )
    assert r.status_code == 201, r.text
    op = r.json()[0]
    assert (op["bought_amount"], op["fee_amount"], op["fee_currency"]) == ("0.02", "0.0001", "BTC")
    assert post(client, type="income", account_id=ex, date="2024-01-11", amount="0.0001", currency="BTC").status_code == 201

    s = client.get("/api/summary?currency=USD&on=2024-01-21").json()
    holdings = {h["currency"]: h for h in s["accounts"][0]["holdings"]}
    # 0.02 BTC: 800 USDT (fee 0.0001 BTC taken from the bought BTC) + staking 0.0001 BTC at 40000
    assert holdings["BTC"] == {
        "amount": "0.02", "currency": "BTC", "name": None, "value": "1000.00",
        "avg_price": "40200.00", "cost": "804.00", "pnl": "196.00", "pnl_rate": "0.243781",
    }
    assert holdings["USDT"]["value"] == "200.00"
    assert s["total"] == "1200.00"

    r = client.get("/api/returns?currency=USD&start=2024-01-01&end=2024-01-21").json()
    assert r["portfolio"]["profit"] == "200.00"
    assert r["portfolio"]["net_flows"] == "1000.00"

    p = client.get("/api/prices?currency=RUB").json()
    assert [a["asset"] for a in p["assets"]] == ["BTC", "USDT"]
    btc, usdt = p["assets"]
    assert usdt["price_usd"] == "1" and usdt["value"] == "20000.00"  # 200 * 1 * 100
    assert btc["price_usd"] == "50000" and btc["price"] == "5000000.00"
    assert btc["quantity"] == "0.02" and btc["value"] == "100000.00"
    assert btc["change_24h"] == "0.0123"


def test_api_crypto_errors(client):
    ex = acc(client, "crypto")
    cash = acc(client, "cash")
    r = post(client, type="deposit", account_id=ex, date="2024-01-01", amount="1", currency="NOPE")
    assert r.status_code == 422 and "NOPE" in r.json()["detail"]

    r = post(client, type="deposit", account_id=cash, date="2024-01-01", amount="1", currency="BTC")
    assert r.status_code == 422 and "только RUB, USD и EUR" in r.json()["detail"]

    r = post(client, type="income", account_id=cash, date="2024-01-01", amount="1", currency="USD")
    assert r.status_code == 422 and "Доход недоступен" in r.json()["detail"]

    r = post(client, type="withdrawal", account_id=ex, date="2024-01-01", amount="1", currency="USD", fee_amount="1")
    assert r.status_code == 422  # fee without currency

    post(client, type="deposit", account_id=ex, date="2024-01-01", amount="1", currency="BTC")
    r = post(client, type="transfer", from_account=ex, to_account=cash, date="2024-01-02", amount="0.5", currency="BTC")
    assert r.status_code == 422
    assert len(client.get(f"/api/operations?account_id={ex}").json()) == 1  # nothing half-saved

    ex2 = acc(client, "crypto")
    r = post(client, type="transfer", from_account=ex, to_account=ex2, date="2024-01-02", amount="0.5", currency="BTC")
    assert r.status_code == 201
    assert client.get("/api/returns?currency=RUB&start=2023-12-31&end=2024-01-21").json()["portfolio"]["net_flows"] != "0.00"


def test_api_price_check(client):
    assert client.get("/api/prices/check?asset=btc").json() == {"asset": "BTC", "ok": True, "price_usd": "50000"}
    assert client.get("/api/prices/check?asset=NOPE").json()["ok"] is False
    assert client.get("/api/prices/check?asset=usd").json()["ok"] is True
    assert client.get("/api/prices/check?asset=b t c").json()["ok"] is False


# --- migration ----------------------------------------------------------------

V1_SCHEMA = """
CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL REFERENCES accounts(id),
    type TEXT NOT NULL CHECK (type IN ('deposit', 'withdrawal', 'exchange')),
    date TEXT NOT NULL, amount TEXT NOT NULL, currency TEXT NOT NULL,
    bought_amount TEXT, bought_currency TEXT, counterparty TEXT REFERENCES accounts(id),
    transfer_id INTEGER, note TEXT NOT NULL DEFAULT '');
CREATE INDEX operations_account ON operations(account_id, date, id);
"""


def test_migration_from_v1_keeps_data_and_makes_backup(tmp_path):
    path = tmp_path / "invest.db"
    c = sqlite3.connect(path)
    c.executescript(V1_SCHEMA)
    c.execute("INSERT INTO accounts (id, name, kind) VALUES ('cash-1', 'Дома', 'cash')")
    c.execute(
        "INSERT INTO operations (account_id, type, date, amount, currency, note)"
        " VALUES ('cash-1', 'deposit', '2024-01-01', '100', 'USD', 'old')"
    )
    c.commit()
    c.close()

    s = Storage(path)
    ops = s.list_operations()
    assert len(ops) == 1 and ops[0].note == "old" and ops[0].fee_amount is None
    assert s._conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert (tmp_path / "invest.db.bak-v0").exists()

    # New features work after migration.
    ex = s.create_account("Биржа", "crypto")
    s.add_income(ex.id, D1, m(1, "USDT"))
    s.close()

    # Second open does not migrate again.
    s2 = Storage(path)
    assert len(s2.list_operations()) == 2


V2_SCHEMA = """
CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL REFERENCES accounts(id),
    type TEXT NOT NULL CHECK (type IN ('deposit', 'withdrawal', 'exchange', 'income')),
    date TEXT NOT NULL, amount TEXT NOT NULL, currency TEXT NOT NULL,
    bought_amount TEXT, bought_currency TEXT, fee_amount TEXT, fee_currency TEXT,
    counterparty TEXT REFERENCES accounts(id), transfer_id INTEGER, note TEXT NOT NULL DEFAULT '');
CREATE INDEX operations_account ON operations(account_id, date, id);
PRAGMA user_version = 2;
"""


def test_migration_from_v2_keeps_fees_and_allows_tax_refund(tmp_path):
    path = tmp_path / "invest.db"
    c = sqlite3.connect(path)
    c.executescript(V2_SCHEMA)
    c.execute("INSERT INTO accounts (id, name, kind) VALUES ('crypto-1', 'Биржа', 'crypto')")
    c.execute(
        "INSERT INTO operations (account_id, type, date, amount, currency, note)"
        " VALUES ('crypto-1', 'deposit', '2024-01-01', '100', 'USDT', '')"
    )
    c.execute(
        "INSERT INTO operations (account_id, type, date, amount, currency, fee_amount, fee_currency, note)"
        " VALUES ('crypto-1', 'withdrawal', '2024-01-02', '10', 'USDT', '1', 'USDT', 'fee')"
    )
    c.commit()
    c.close()

    s = Storage(path)
    assert s._conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert (tmp_path / "invest.db.bak-v2").exists()
    w = next(o for o in s.list_operations() if o.type == "withdrawal")
    assert w.fee_amount == D(1) and w.fee_currency == "USDT" and w.note == "fee"
    s.add_tax_refund("crypto-1", D1, m(1000, "RUB"))
    assert len(s.list_operations()) == 3


# --- Binance provider ---------------------------------------------------------


def _ms(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)


def test_binance_history_and_live(monkeypatch, tmp_path):
    calls = []

    def fake_get(self, path, **params):
        calls.append((path, params.get("symbol")))
        if path == "/klines":
            return [[_ms(date(2024, 1, 2)), "0", "0", "0", "45000.5"], [_ms(date(2024, 1, 3)), "0", "0", "0", "46000"]]
        return {"lastPrice": "60000.10", "priceChangePercent": "-2.5"}

    monkeypatch.setattr(BinancePriceProvider, "_get", fake_get)
    store = MarketDataStore(tmp_path / "market.db")
    p = BinancePriceProvider(store=store, today=lambda: date(2025, 6, 1))

    assert p.price_usd("BTC", date(2024, 1, 2)) == D("45000.5")
    assert p.price_usd("BTC", date(2024, 1, 10)) == D("46000")  # last known close
    assert p.price_usd("BTC", date(2025, 6, 1)) == D("60000.10")  # today -> live
    assert p.live("BTC").change_24h == D("-0.025")
    assert p.price_usd("USDT", date(2020, 1, 1)) == 1
    assert store.year_info("binance", "BTC", 2024) == (True, date(2025, 6, 1))

    # Live price is cached for 60 s, past year is cached on disk.
    p.live("BTC")
    p2 = BinancePriceProvider(store=store, today=lambda: date(2025, 6, 1))
    monkeypatch.setattr(BinancePriceProvider, "_get", lambda *a, **k: pytest.fail("must use disk cache"))
    assert p2.price_usd("BTC", date(2024, 1, 3)) == D("46000")
    assert calls.count(("/ticker/24hr", "BTCUSDT")) == 1


def test_binance_unknown_symbol(monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 400, "Bad", {}, io.BytesIO(b'{"code":-1121,"msg":"Invalid symbol."}'))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    p = BinancePriceProvider()
    assert p.check("NOPE") is None
    with pytest.raises(UnknownAsset):
        p.price_usd("NOPE", date(2024, 1, 1))


def test_price_warmer_touches_rates_and_held_coins():
    from invest.web.app import PriceWarmer

    seen = []

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def rate(self, cur, on):
            seen.append(("fx", str(cur)))
            return self.inner.rate(cur, on)

        def live(self, asset):
            seen.append(("live", asset))
            return self.inner.live(asset)

        def price_usd(self, asset, on):
            seen.append(("daily", asset))
            return self.inner.price_usd(asset, on)

    storage = Storage(":memory:")
    ex = storage.create_account("Биржа", "crypto")
    storage.add_deposit(ex.id, D1, m("0.1", "BTC"))
    rates = MarketRates(Spy(RATES.fiat), Spy(RATES.crypto))
    PriceWarmer(storage, rates).warm_once()
    assert ("fx", "USD") in seen and ("fx", "EUR") in seen and ("live", "BTC") in seen and ("daily", "BTC") in seen
