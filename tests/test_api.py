from datetime import date

import pytest
from fastapi.testclient import TestClient

from invest import Currency, Money, StaticRateProvider
from invest.prices import MarketRates, StaticCryptoPrices
from invest.storage import Storage
from invest.web import create_app

USD, EUR = Currency.USD, Currency.EUR
RATES = MarketRates(
    fiat=StaticRateProvider(
        {
            USD: {date(2024, 1, 1): "90", date(2024, 1, 11): "95", date(2024, 1, 21): "100"},
            EUR: {date(2024, 1, 1): "100", date(2024, 1, 21): "110"},
        }
    ),
    crypto=StaticCryptoPrices({"BTC": {date(2024, 1, 1): "40000", date(2024, 1, 21): "50000"}}),
)


@pytest.fixture
def client(tmp_path):
    app = create_app(storage=Storage(":memory:"), rates=RATES, frontend_dist=tmp_path / "nope", warm_prices=False)
    return TestClient(app)


def new_account(client, name="Дома"):
    r = client.post("/api/accounts", json={"name": name, "kind": "cash"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def op(client, **body):
    return client.post("/api/operations", json=body)


def test_accounts_crud(client):
    acc = new_account(client)
    assert client.get("/api/accounts").json() == [{"id": acc, "name": "Дома", "kind": "cash"}]

    r = client.patch(f"/api/accounts/{acc}", json={"name": "Сейф"})
    assert r.json()["name"] == "Сейф"

    assert client.post("/api/accounts", json={"name": "Вклад", "kind": "deposit"}).status_code == 422
    assert client.post("/api/accounts", json={"name": "  ", "kind": "cash"}).status_code == 422

    assert client.delete(f"/api/accounts/{acc}").status_code == 204
    assert client.get("/api/accounts").json() == []
    assert client.delete(f"/api/accounts/{acc}").status_code == 404


def test_cannot_delete_account_with_operations(client):
    acc = new_account(client)
    op(client, type="deposit", account_id=acc, date="2024-01-01", amount="100", currency="USD")
    r = client.delete(f"/api/accounts/{acc}")
    assert r.status_code == 409
    assert "операции" in r.json()["detail"]


def test_operations_and_negative_balance(client):
    acc = new_account(client)
    r = op(client, type="deposit", account_id=acc, date="2024-01-01", amount="1000", currency="USD", note="зп")
    assert r.status_code == 201
    created = r.json()[0]
    assert created["amount"] == "1000" and created["note"] == "зп"

    r = op(client, type="withdrawal", account_id=acc, date="2024-01-05", amount="1500", currency="USD")
    assert r.status_code == 422
    assert "Недостаточно средств" in r.json()["detail"]

    r = op(
        client, type="exchange", account_id=acc, date="2024-01-11",
        amount="100", currency="USD", bought_amount="9500", bought_currency="RUB",
    )
    assert r.status_code == 201
    assert r.json()[0]["bought_amount"] == "9500"

    assert op(client, type="deposit", account_id=acc, date="2024-01-01", amount="-5", currency="USD").status_code == 422
    assert op(client, type="deposit", account_id="nope", date="2024-01-01", amount="5", currency="USD").status_code == 404

    ops = client.get(f"/api/operations?account_id={acc}").json()
    assert [o["type"] for o in ops] == ["exchange", "deposit"]  # newest first


def test_delete_operation_checks_balance(client):
    acc = new_account(client)
    dep = op(client, type="deposit", account_id=acc, date="2024-01-01", amount="100", currency="USD").json()[0]
    op(client, type="withdrawal", account_id=acc, date="2024-01-05", amount="80", currency="USD")
    r = client.delete(f"/api/operations/{dep['id']}")
    assert r.status_code == 409
    # Nothing was deleted.
    assert len(client.get("/api/operations").json()) == 2


def test_transfer_creates_two_sides_and_is_internal(client):
    a = new_account(client, "Дома")
    b = new_account(client, "Сейф")
    op(client, type="deposit", account_id=a, date="2024-01-01", amount="1000", currency="USD")
    r = op(client, type="transfer", from_account=a, to_account=b, date="2024-01-11", amount="400", currency="USD")
    assert r.status_code == 201
    out, inc = r.json()
    assert out["type"] == "withdrawal" and out["counterparty"] == b
    assert inc["type"] == "deposit" and inc["counterparty"] == a
    assert out["transfer_id"] == inc["transfer_id"]

    assert op(client, type="transfer", from_account=a, to_account=b, date="2024-01-12",
              amount="700", currency="USD").status_code == 422

    res = client.get("/api/returns?currency=RUB&start=2024-01-01&end=2024-01-21").json()
    # Only the external deposit (1000 USD * 90) is a flow; the transfer is internal.
    assert res["portfolio"]["net_flows"] == "90000.00"
    assert res["portfolio"]["profit"] == "10000.00"
    by_id = {x["id"]: x for x in res["accounts"]}
    assert by_id[a]["profit"] == "8000.00"
    assert by_id[b]["profit"] == "2000.00"

    # Deleting one side deletes both.
    assert client.delete(f"/api/operations/{inc['id']}").status_code == 204
    assert len(client.get("/api/operations").json()) == 1


def test_summary_and_history(client):
    a = new_account(client)
    op(client, type="deposit", account_id=a, date="2024-01-01", amount="1000", currency="USD")
    op(client, type="deposit", account_id=a, date="2024-01-01", amount="500", currency="EUR")

    s = client.get("/api/summary?currency=RUB&on=2024-01-21").json()
    assert s["total"] == "155000.00"  # 1000*100 + 500*110
    assert {h["currency"] for h in s["accounts"][0]["holdings"]} == {"USD", "EUR"}

    s_usd = client.get("/api/summary?currency=USD&on=2024-01-21").json()
    assert s_usd["total"] == "1550.00"

    h = client.get("/api/history?currency=RUB&start=2024-01-01&end=2024-01-21&points=3").json()
    assert [p["date"] for p in h] == ["2024-01-01", "2024-01-11", "2024-01-21"]
    assert h[0]["total"] == "140000.00"  # 1000*90 + 500*100
    assert h[-1]["accounts"][a] == "155000.00"

    assert client.get("/api/meta").json()["first_operation_date"] == "2024-01-01"


def test_returns_validation(client):
    r = client.get("/api/returns?currency=RUB&start=2024-01-10&end=2024-01-01")
    assert r.status_code == 422
    assert client.get("/api/returns?currency=GBP&start=2024-01-01&end=2024-01-10").status_code == 422


def test_storage_persists_to_file(tmp_path):
    path = tmp_path / "db" / "invest.db"
    s = Storage(path)
    acc = s.create_account("Дома", "cash")
    s.add_deposit(acc.id, date(2024, 1, 1), Money("10", USD))
    s.close()
    s2 = Storage(path)
    assert s2.load_portfolio()[acc.id].holdings(date(2024, 1, 1))[0].amount == 10


def test_period_includes_start_day(client):
    """Regression: deposits on the first day of the period are flows, not a part of the start value."""
    a = new_account(client)
    op(client, type="deposit", account_id=a, date="2024-01-01", amount="168400", currency="RUB")
    op(client, type="exchange", account_id=a, date="2024-01-01", amount="168400", currency="RUB",
       bought_amount="2000", bought_currency="USD")
    op(client, type="deposit", account_id=a, date="2024-01-11", amount="252900", currency="RUB")

    r = client.get("/api/returns?currency=RUB&start=2024-01-01&end=2024-01-21").json()["portfolio"]
    assert r["start_value"] == "0.00"
    assert r["net_flows"] == "421300.00"
    # end: 2000 USD * 100 + 252900 RUB; profit = end - flows
    assert r["profit"] == str(2000 * 100 + 252900 - 421300) + ".00"

    one_day = client.get("/api/returns?currency=RUB&start=2024-01-01&end=2024-01-01")
    assert one_day.status_code == 200
    assert one_day.json()["portfolio"]["net_flows"] == "168400.00"


def test_returns_by_currency_and_positions(client):
    a = new_account(client)
    op(client, type="deposit", account_id=a, date="2024-01-01", amount="1000", currency="USD")
    op(client, type="deposit", account_id=a, date="2024-01-11", amount="95000", currency="RUB")
    op(client, type="exchange", account_id=a, date="2024-01-11", amount="95000", currency="RUB",
       bought_amount="1000", bought_currency="USD")

    r = client.get("/api/returns?currency=RUB&start=2024-01-01&end=2024-01-21").json()
    assert set(r["portfolio"]["by_currency"]) == {"RUB", "USD", "EUR"}
    assert r["portfolio"]["profit"] == r["portfolio"]["by_currency"]["RUB"]["profit"]
    assert r["portfolio"]["by_currency"]["USD"]["profit"] == "0.00"  # USD cash in USD: no profit
    assert r["accounts"][0]["by_currency"]["RUB"]["profit"] == r["portfolio"]["by_currency"]["RUB"]["profit"]

    s = client.get("/api/summary?currency=RUB&on=2024-01-21").json()
    (usd,) = s["positions"]
    # 1000 USD deposited at CBR 90 + 1000 USD bought for 95000 RUB -> avg 92.50
    assert usd["amount"] == "2000" and usd["avg_price"] == "92.50"
    assert usd["cost"] == "185000.00" and usd["value"] == "200000.00" and usd["pnl"] == "15000.00"
    assert s["accounts"][0]["holdings"][0]["avg_price"] == "92.50"

    s_usd = client.get("/api/summary?currency=USD&on=2024-01-21").json()
    assert s_usd["positions"][0]["avg_price"] is None  # USD in USD


def test_index_html_is_not_cached(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>")
    (dist / "assets" / "app-abc123.js").write_text("1")
    c = TestClient(create_app(storage=Storage(":memory:"), rates=RATES, frontend_dist=dist, warm_prices=False))
    assert c.get("/").headers["cache-control"] == "no-cache"
    assert "cache-control" not in c.get("/assets/app-abc123.js").headers


def test_update_operation_keeps_id_and_day_order(client):
    a = new_account(client)
    dep = op(client, type="deposit", account_id=a, date="2024-01-01", amount="9000", currency="RUB").json()[0]
    ex = op(client, type="exchange", account_id=a, date="2024-01-01", amount="9000", currency="RUB",
            bought_amount="100", bought_currency="USD").json()[0]

    # Same day, more money: the deposit must stay before the exchange.
    r = client.put(f"/api/operations/{dep['id']}", json={
        "type": "deposit", "account_id": a, "date": "2024-01-01", "amount": "10000", "currency": "RUB", "note": "зп"})
    assert r.status_code == 200, r.text
    assert r.json()[0]["id"] == dep["id"] and r.json()[0]["amount"] == "10000" and r.json()[0]["note"] == "зп"

    # Move the exchange to another date.
    r = client.put(f"/api/operations/{ex['id']}", json={
        "type": "exchange", "account_id": a, "date": "2024-01-11", "amount": "9000", "currency": "RUB",
        "bought_amount": "95", "bought_currency": "USD"})
    assert r.status_code == 200
    holdings = client.get("/api/summary?currency=RUB&on=2024-01-21").json()["accounts"][0]["holdings"]
    assert {h["currency"]: h["amount"] for h in holdings} == {"RUB": "1000", "USD": "95"}


def test_update_operation_rejects_negative_balance_and_keeps_old(client):
    a = new_account(client)
    dep = op(client, type="deposit", account_id=a, date="2024-01-01", amount="100", currency="USD").json()[0]
    op(client, type="withdrawal", account_id=a, date="2024-01-05", amount="80", currency="USD")
    r = client.put(f"/api/operations/{dep['id']}", json={
        "type": "deposit", "account_id": a, "date": "2024-01-01", "amount": "50", "currency": "USD"})
    assert r.status_code == 422 and "Недостаточно средств" in r.json()["detail"]
    assert [o["amount"] for o in client.get("/api/operations").json() if o["type"] == "deposit"] == ["100"]

    # Kind rules are checked too.
    r = client.put(f"/api/operations/{dep['id']}", json={
        "type": "income", "account_id": a, "date": "2024-01-01", "amount": "100", "currency": "USD"})
    assert r.status_code == 422


def test_update_transfer_changes_both_sides(client):
    a = new_account(client, "Дома")
    b = new_account(client, "Сейф")
    c = new_account(client, "Карман")
    op(client, type="deposit", account_id=a, date="2024-01-01", amount="1000", currency="USD")
    out, inc = op(client, type="transfer", from_account=a, to_account=b, date="2024-01-11",
                  amount="400", currency="USD").json()

    r = client.put(f"/api/operations/{inc['id']}", json={
        "type": "transfer", "from_account": a, "to_account": c, "date": "2024-01-12", "amount": "300", "currency": "USD"})
    assert r.status_code == 200, r.text
    new_out, new_inc = r.json()
    assert (new_out["id"], new_inc["id"]) == (out["id"], inc["id"])
    assert new_out["counterparty"] == c and new_inc["account_id"] == c and new_inc["amount"] == "300"
    assert new_out["transfer_id"] == new_inc["transfer_id"]
    s = {x["id"]: x for x in client.get("/api/summary?currency=USD&on=2024-01-21").json()["accounts"]}
    assert (s[a]["value"], s[b]["value"], s[c]["value"]) == ("700.00", "0.00", "300.00")

    # A transfer cannot become a simple operation and the other way round.
    r = client.put(f"/api/operations/{out['id']}", json={
        "type": "withdrawal", "account_id": a, "date": "2024-01-12", "amount": "1", "currency": "USD"})
    assert r.status_code == 422
    dep = client.get(f"/api/operations?account_id={a}").json()[-1]
    r = client.put(f"/api/operations/{dep['id']}", json={
        "type": "transfer", "from_account": a, "to_account": b, "date": "2024-01-01", "amount": "1", "currency": "USD"})
    assert r.status_code == 422
    assert client.put("/api/operations/999", json={
        "type": "deposit", "account_id": a, "date": "2024-01-01", "amount": "1", "currency": "USD"}).status_code == 404


def test_tax_refund_is_profit(client):
    a = new_account(client)
    op(client, type="deposit", account_id=a, date="2024-01-01", amount="100000", currency="RUB")
    r = op(client, type="tax_refund", account_id=a, date="2024-01-11", amount="13000", currency="RUB", note="Вычет")
    assert r.status_code == 201, r.text
    (row,) = r.json()
    assert row["type"] == "tax_refund" and row["counterparty"] is None

    ret = client.get("/api/returns?currency=RUB&start=2024-01-01&end=2024-01-21").json()["portfolio"]
    assert ret["net_flows"] == "100000.00"  # only the deposit
    assert ret["profit"] == "13000.00"

    # Edit: tax refund -> deposit and back.
    put = client.put(f"/api/operations/{row['id']}", json={
        "type": "deposit", "account_id": a, "date": "2024-01-11", "amount": "13000", "currency": "RUB"})
    assert put.status_code == 200 and put.json()[0]["type"] == "deposit"
    put = client.put(f"/api/operations/{row['id']}", json={
        "type": "tax_refund", "account_id": a, "date": "2024-01-11", "amount": "13000", "currency": "RUB"})
    assert put.status_code == 200 and put.json()[0]["type"] == "tax_refund"


def test_tax_refund_rejects_crypto(client):
    r = client.post("/api/accounts", json={"name": "Биржа", "kind": "crypto"})
    ex = r.json()["id"]
    r = op(client, type="tax_refund", account_id=ex, date="2024-01-01", amount="1", currency="BTC")
    assert r.status_code == 422 and "Возврат налога" in r.json()["detail"]
