from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from invest.fx import CbrRateProvider
from invest.prices import MarketRates, StaticCryptoPrices
from invest.storage import Storage
from invest.web import create_app

TODAY = date.today()
T3, T1 = TODAY - timedelta(days=3), TODAY - timedelta(days=1)
NEW_YEAR_GAP = date(TODAY.year, 1, 5)  # holidays: no CBR record on this day

# RUB for 1 unit (as stored); AMD is published for 100 dram.
DATA = {
    "USD": {date(TODAY.year - 1, 12, 30): D("90"), T3: D("80"), T1: D("82")},
    "EUR": {date(TODAY.year - 1, 12, 30): D("100"), T1: D("95")},
    "AMD": {date(TODAY.year - 1, 12, 30): D("0.22"), T3: D("0.23"), T1: D("0.2317")},
}


def provider() -> CbrRateProvider:
    p = CbrRateProvider()
    p._cache._fetch = lambda code, year: {d: v for d, v in DATA[code].items() if d.year == year}
    return p


def test_provider_records_and_previous():
    p = provider()
    assert p.rate("AMD", TODAY) == D("0.2317")
    assert p.record_on("USD", TODAY) == (T1, D("82"))
    assert p.previous_record("USD", T1) == (T3, D("80"))
    if NEW_YEAR_GAP < T3:
        # First days of January use the last rate of the previous year.
        assert p.record_on("EUR", NEW_YEAR_GAP) == (date(TODAY.year - 1, 12, 30), D("100"))
    assert p.records("USD", T3 - timedelta(days=1), TODAY) == [(T3, D("80")), (T1, D("82"))]
    with pytest.raises(LookupError):
        p.rate("GBP", TODAY)


@pytest.fixture
def client(tmp_path):
    rates = MarketRates(fiat=provider(), crypto=StaticCryptoPrices({}))
    return TestClient(create_app(storage=Storage(":memory:"), rates=rates, frontend_dist=tmp_path / "x", warm_prices=False))


def test_latest(client):
    r = client.get("/api/rates/cbr/latest").json()
    by = {x["code"]: x for x in r["rates"]}
    assert set(by) == {"USD", "EUR", "AMD"}
    assert by["USD"] == {
        "code": "USD", "name": "Доллар США", "nominal": 1, "rate": "82.0000", "date": T1.isoformat(),
        "prev_rate": "80.0000", "change": "2.0000", "change_rate": "0.025000",
    }
    # AMD: for 100 dram
    assert by["AMD"]["nominal"] == 100 and by["AMD"]["rate"] == "23.1700" and by["AMD"]["prev_rate"] == "23.0000"
    assert by["EUR"]["prev_rate"] == "100.0000" and by["EUR"]["change"] == "-5.0000"


def test_history(client):
    start = T3 - timedelta(days=2)
    r = client.get(f"/api/rates/cbr/history?start={start}&end={TODAY}").json()
    assert [c["code"] for c in r["currencies"]] == ["USD", "EUR", "AMD"]
    pts = r["points"]
    assert [p["date"] for p in pts] == [start.isoformat(), T3.isoformat(), T1.isoformat()]
    assert pts[0]["rates"] == {"USD": "90.0000", "EUR": "100.0000", "AMD": "22.0000"}
    assert pts[1]["rates"] == {"USD": "80.0000", "EUR": "100.0000", "AMD": "23.0000"}  # EUR carried
    assert pts[2]["rates"] == {"USD": "82.0000", "EUR": "95.0000", "AMD": "23.1700"}

    only = client.get(f"/api/rates/cbr/history?codes=amd&start={start}&end={TODAY}").json()
    assert [c["code"] for c in only["currencies"]] == ["AMD"] and set(only["points"][0]["rates"]) == {"AMD"}

    assert client.get(f"/api/rates/cbr/history?codes=GBP&start={start}&end={TODAY}").status_code == 422
    assert client.get(f"/api/rates/cbr/history?start={TODAY}&end={start}").status_code == 422
    assert client.get(f"/api/rates/cbr/history?start=2000-01-01&end={TODAY}").status_code == 422
