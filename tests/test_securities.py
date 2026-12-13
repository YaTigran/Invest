import copy
import io
import json
import urllib.error
from datetime import date
from decimal import Decimal as D

import pytest

from invest import StaticRateProvider
from invest.marketdata import MarketDataStore
from invest.money import Currency
from invest.securities import MoexPriceProvider, SecurityInfo, StaticSecurityPrices, UnknownSecurity

TODAY = date(2026, 12, 8)  # Tuesday
OFZ = "RU000A10D533"
GOLD = "RU000A101NZ2"
FXWO = "IE00BK224L29"
EURBOND = "RU000A101616"
SPB_ONLY = "RU000A10C1S1"
PAGE = 3  # small page to test paging


def bond(day, board="TQOB", legal=None, close=None, accint=None, face=1000, unit="SUR", cur="SUR", mp3=None, wap=None):
    return {
        "TRADEDATE": day, "BOARDID": board, "CLOSE": close, "LEGALCLOSEPRICE": legal, "ACCINT": accint,
        "FACEVALUE": face, "FACEUNIT": unit, "CURRENCYID": cur, "WAPRICE": wap, "MARKETPRICE3": mp3,
    }


def share(day, board, legal=None, close=None, cur="SUR", mp3=None, wap=None):
    return bond(day, board, legal, close, None, 0, "USD", cur, mp3, wap)


# One ISIN: search rows, description fields, boards of the main SECID.
SECURITIES = {
    OFZ: (
        [{"secid": "SU26254RMFS1", "shortname": "ОФЗ 26254", "regnumber": "26254RMFS", "isin": OFZ, "is_traded": 1,
          "type": "ofz_bond", "group": "stock_bonds", "primary_boardid": "TQOB"}],
        {"FACEUNIT": "SUR"},
        [("TQOB", "bonds", "stock", 1)],
    ),
    GOLD: (
        [{"secid": "VTBG", "shortname": "WIMG ETF", "isin": GOLD, "is_traded": 0,
          "type": "exchange_ppif", "group": "stock_ppif", "primary_boardid": "TQTF"},
         {"secid": "GOLD", "shortname": "GOLD ETF", "isin": GOLD, "is_traded": 1,
          "type": "exchange_ppif", "group": "stock_ppif", "primary_boardid": "TQBR"}],
        {"FACEUNIT": "USD"},
        [("TQTF", "shares", "stock", 0), ("TQBR", "shares", "stock", 1)],
    ),
    FXWO: (
        [{"secid": "FXWO", "shortname": "FXWO ETF", "isin": FXWO, "is_traded": 0,
          "type": "etf_ppif", "group": "stock_etf", "primary_boardid": "TQTF"}],
        {},
        [("TQTF", "shares", "stock", 1), ("MTQR", "shares", "otc", 0)],
    ),
    EURBOND: (
        [{"secid": EURBOND, "shortname": "РСХБ С01Е1", "isin": EURBOND, "is_traded": 1,
          "type": "corporate_bond", "group": "stock_bonds", "primary_boardid": "TQCB"}],
        {"FACEUNIT": "EUR"},
        [("TQCB", "bonds", "stock", 1)],
    ),
}

HISTORY = {
    ("bonds", "SU26254RMFS1"): [
        bond("2025-12-30", legal=90, accint=5),
        bond("2026-12-01", legal="81.978", accint="14.6"),
        bond("2026-12-02", legal=None, close="82.079", accint="14.96"),  # no LEGALCLOSEPRICE: CLOSE
        bond("2026-12-03", mp3="81.891", wap="81.934", accint="15.31"),  # then MARKETPRICE3
        bond("2026-12-04", legal="81.33", close="81.472", accint="15.67"),
        bond("2026-12-04", board="SMAL", legal=1),  # not a main board: ignored
        bond("2026-12-07", legal="81.092", accint="16.74"),
        bond("2026-12-08", accint="17"),  # no price at all: the day is skipped
    ],
    # Old SECID: the fund was renamed in July 2022.
    ("shares", "VTBG"): [
        share("2022-03-25", "TQTF", legal="1.4095", mp3="1.2744"),
        share("2022-03-25", "TQTD", legal="0.014675", cur="USD"),  # USD board: ignored
        share("2022-07-21", "TQTF", legal="0.8255"),
    ],
    # New SECID: TQTF until 2026-06-19, then TQBR (primary).
    ("shares", "GOLD"): [
        share("2022-07-22", "TQTF", legal="0.8304"),
        share("2026-06-19", "TQTF", legal="2.485"),
        share("2026-06-22", "TQBR", legal="2.529"),
        share("2026-06-22", "TQTF", legal="9.999"),  # primary board wins
        share("2026-12-04", "TQBR", legal="2.5615"),
        share("2026-12-07", "TQBR", legal="2.5845"),
    ],
    # Frozen since February 2022; MOEX repeats the last price until August 2023.
    ("shares", "FXWO"): [
        share("2022-02-25", "TQTF", legal="1.6789"),
        share("2022-02-28", "TQTF", legal="1.7061"),
        share("2023-08-08", "TQTF", legal="1.7061"),
        share("2023-08-08", "TQTD", legal="0.01767", cur="USD"),
    ],
    ("bonds", EURBOND): [
        bond("2026-12-04", board="TQCB", legal="76.85", accint="3189.7781", face=150000, unit="EUR", cur="SUR"),
        bond("2026-12-04", board="TQOD", legal="76.85", accint="38.5062", face=150000, unit="EUR", cur="USD"),
    ],
}

LIVE = {
    ("bonds", "TQOB", "SU26254RMFS1"): (
        {"FACEVALUE": 1000, "FACEUNIT": "SUR", "CURRENCYID": "SUR", "ACCRUEDINT": D("17.45")},
        {"LAST": D("80.675"), "LCURRENTPRICE": D("80.634"), "MARKETPRICE": D("81.227")},
    ),
    ("shares", "TQBR", "GOLD"): (
        {"FACEVALUE": 0, "FACEUNIT": "USD", "CURRENCYID": "SUR"},
        {"LAST": None, "LCURRENTPRICE": D("2.575"), "MARKETPRICE": D("2.5805")},
    ),
}


def table(columns, rows):
    return {"columns": columns, "data": rows}


class FakeIss:
    """Answers like iss.moex.com for the paths the provider uses."""

    def __init__(self, live=None):
        self.calls: list[tuple[str, dict]] = []
        self.live = copy.deepcopy(LIVE if live is None else live)
        self.fail: set[str] = set()  # path prefixes that raise a network error

    def __call__(self, provider, path, **params):
        self.calls.append((path, params))
        if any(path.startswith(p) for p in self.fail):
            raise urllib.error.URLError("down")
        if path == "/securities.json":
            cols = ["secid", "shortname", "regnumber", "isin", "is_traded", "type", "group", "primary_boardid"]
            rows = SECURITIES.get(params["q"], ([], {}, []))[0]
            return {"securities": table(cols, [[r.get(c) for c in cols] for r in rows])}
        if path.startswith("/securities/"):
            secid = path.removeprefix("/securities/").removesuffix(".json")
            _, fields, boards = next(v for v in SECURITIES.values() if any(r["secid"] == secid for r in v[0]))
            return {
                "description": table(["name", "value"], [[k, v] for k, v in fields.items()]),
                "boards": table(["boardid", "market", "engine", "is_primary"], [list(b) for b in boards]),
            }
        if path.startswith("/history/"):
            parts = path.split("/")
            market, secid = parts[5], parts[7].removesuffix(".json")
            rows = [r for r in HISTORY.get((market, secid), []) if params["from"] <= r["TRADEDATE"] <= params["till"]]
            start = int(params["start"])
            cols = params["history.columns"].split(",")
            page = [[r[c] for c in cols] for r in rows[start : start + PAGE]]
            return {"history": table(cols, page), "history.cursor": table(["INDEX", "TOTAL", "PAGESIZE"], [[start, len(rows), PAGE]])}
        if path.startswith("/engines/"):
            parts = path.split("/")
            key = (parts[4], parts[6], parts[8].removesuffix(".json"))
            sec, md = self.live.get(key, (None, None))
            return {
                "securities": table(list(sec or {}), [list(sec.values())] if sec else []),
                "marketdata": table(list(md or {}), [list(md.values())] if md else []),
            }
        raise AssertionError(f"unexpected path {path}")

    def count(self, prefix):
        return sum(1 for p, _ in self.calls if p.startswith(prefix))


@pytest.fixture
def iss(monkeypatch):
    fake = FakeIss()
    monkeypatch.setattr(MoexPriceProvider, "_get", lambda self, path, **params: fake(self, path, **params))
    return fake


def provider(**kw):
    kw.setdefault("today", lambda: TODAY)
    return MoexPriceProvider(**kw)


# --- history ------------------------------------------------------------------


def test_bond_dirty_price_from_legal_close_and_accrued_interest(iss):
    p = provider()
    assert p.price_rub(OFZ, date(2026, 12, 4)) == D("81.33") * 1000 / 100 + D("15.67")  # 828.97
    assert p.price_rub(OFZ, date(2026, 12, 4)) == D("828.97")


def test_bond_price_field_priority(iss):
    p = provider()
    assert p.price_rub(OFZ, date(2026, 12, 2)) == D("82.079") * 10 + D("14.96")  # CLOSE
    assert p.price_rub(OFZ, date(2026, 12, 3)) == D("81.891") * 10 + D("15.31")  # MARKETPRICE3


def test_weekend_uses_last_earlier_day(iss):
    p = provider()
    saturday, sunday = date(2026, 12, 5), date(2026, 12, 6)
    assert p.price_rub(OFZ, saturday) == p.price_rub(OFZ, sunday) == D("828.97")
    # 1 January: the last day of the year before.
    assert p.price_rub(OFZ, date(2026, 1, 1)) == D(90) * 10 + 5


def test_history_paging(iss):
    p = provider()
    p.price_rub(OFZ, date(2026, 12, 7))
    pages = [int(params["start"]) for path, params in iss.calls if path.startswith("/history/")]
    assert pages == [0, 3, 6]  # 7 rows in 2026, page size 3
    assert p.price_rub(OFZ, date(2026, 12, 7)) == D("81.092") * 10 + D("16.74")


def test_fund_price_and_info(iss):
    p = provider()
    assert p.price_rub(GOLD, date(2026, 12, 4)) == D("2.5615")
    info = p.info(GOLD)
    assert info == SecurityInfo(GOLD, ("GOLD", "VTBG"), "GOLD ETF", "exchange_ppif", "shares", "TQBR", None, True)
    p.info(GOLD)
    assert iss.count("/securities.json") == 1  # info is cached


def test_merge_of_two_secids_and_board_move(iss):
    p = provider()
    assert p.price_rub(GOLD, date(2022, 3, 25)) == D("1.4095")  # old SECID VTBG, RUB board
    assert p.price_rub(GOLD, date(2022, 7, 21)) == D("0.8255")  # VTBG, last day
    assert p.price_rub(GOLD, date(2022, 7, 22)) == D("0.8304")  # GOLD, first day
    assert p.price_rub(GOLD, date(2026, 6, 19)) == D("2.485")  # GOLD on TQTF (not primary now)
    assert p.price_rub(GOLD, date(2026, 6, 22)) == D("2.529")  # GOLD on TQBR (primary)


def test_delisted_fund_uses_last_price_from_earlier_year(iss):
    p = provider()
    assert p.price_rub(FXWO, date(2024, 8, 12)) == D("1.7061")
    assert p.price_rub(FXWO, TODAY) == D("1.7061")  # not traded: no live request
    assert iss.count("/engines/") == 0
    assert p.price_rub(FXWO, date(2022, 2, 25)) == D("1.6789")


def test_no_price_before_first_trade_stops_after_limit(iss):
    p = provider()
    with pytest.raises(LookupError, match="Нет цены"):
        p.price_rub(FXWO, date(2021, 6, 1))
    years = {params["from"][:4] for path, params in iss.calls if path.startswith("/history/")}
    assert years == {str(y) for y in range(2011, 2022)}  # the year itself and 10 years back


def test_unknown_isin(iss):
    p = provider()
    with pytest.raises(UnknownSecurity, match="Не нашли бумагу RU000A10C1S1"):
        p.price_rub(SPB_ONLY, date(2026, 12, 4))
    assert p.info(SPB_ONLY) is None
    assert iss.count("/securities.json") == 1  # the answer "unknown" is cached too
    # Not an ISIN: no request at all.
    assert p.info("BTC") is None
    assert iss.count("/securities.json") == 1


def test_search_ignores_other_isins(iss, monkeypatch):
    # `q` is a text search; a row with another ISIN must not match.
    other = SECURITIES[OFZ][0][0] | {"isin": "RU000A10D534"}
    monkeypatch.setitem(SECURITIES, SPB_ONLY, ([other], {}, []))
    assert provider().info(SPB_ONLY) is None


def test_bond_with_foreign_face_value(iss):
    eur = {Currency.EUR: {date(2026, 12, 4): "89.9289"}, Currency.USD: {date(2026, 12, 4): "82.838"}}
    p = provider(fx=StaticRateProvider(eur))
    # Price is % of 150 000 EUR; ACCINT on TQCB is already in RUB (CURRENCYID = SUR).
    expected = D("76.85") * 150000 / 100 * D("89.9289") + D("3189.7781")
    assert p.price_rub(EURBOND, date(2026, 12, 4)) == expected
    assert p.info(EURBOND).face_unit == "EUR"


def test_bond_with_foreign_face_value_needs_fx(iss):
    with pytest.raises(LookupError, match="нужен курс EUR"):
        provider().price_rub(EURBOND, date(2026, 12, 4))


# --- live ---------------------------------------------------------------------


def test_live_price_with_ttl(iss, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("invest.securities.time.monotonic", lambda: clock[0])
    p = provider(live_ttl=60)
    assert p.price_rub(OFZ, TODAY) == D("80.675") * 10 + D("17.45")  # LAST + ACCRUEDINT
    assert p.price_rub(OFZ, date(2027, 1, 1)) == D("824.200")  # later dates: live too
    assert iss.count("/engines/") == 1
    clock[0] += 61
    iss.live[("bonds", "TQOB", "SU26254RMFS1")][1]["LAST"] = D("80")
    assert p.price_rub(OFZ, TODAY) == D("817.45")
    assert iss.count("/engines/") == 2


def test_live_price_fallback_field(iss):
    assert provider().price_rub(GOLD, TODAY) == D("2.575")  # no LAST: LCURRENTPRICE


def test_live_network_error_uses_cached_then_history(iss, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("invest.securities.time.monotonic", lambda: clock[0])
    p = provider(live_ttl=60)
    assert p.price_rub(OFZ, TODAY) == D("824.200")
    clock[0] += 61
    iss.fail.add("/engines/")
    assert p.price_rub(OFZ, TODAY) == D("824.200")  # last live value

    p2 = provider()
    # No live value yet: the last history value (2026-12-07; 2026-12-08 has no price).
    assert p2.price_rub(OFZ, TODAY) == D("81.092") * 10 + D("16.74")


def test_no_live_price_uses_history(iss):
    iss.live[("bonds", "TQOB", "SU26254RMFS1")] = ({"FACEVALUE": 1000, "CURRENCYID": "SUR"}, {"LAST": None})
    assert provider().price_rub(OFZ, TODAY) == D("81.092") * 10 + D("16.74")


# --- market data database -----------------------------------------------------


def test_values_saved_to_store_and_read_back(iss, monkeypatch):
    store = MarketDataStore(":memory:")
    p = provider(store=store)
    assert p.price_rub(GOLD, date(2022, 3, 25)) == D("1.4095")
    assert store.year_info("moex", GOLD, 2022) == (True, TODAY)
    assert store.read_year("moex", GOLD, 2022) == {
        date(2022, 3, 25): D("1.4095"), date(2022, 7, 21): D("0.8255"), date(2022, 7, 22): D("0.8304"),
    }

    # After a restart: the past year comes from the database, no history request.
    before = iss.count("/history/")
    p2 = provider(store=store)
    assert p2.price_rub(GOLD, date(2022, 7, 22)) == D("0.8304")
    assert iss.count("/history/") == before


def test_info_saved_to_store_survives_restart_and_outage(iss):
    store = MarketDataStore(":memory:")
    info = provider(store=store).info(GOLD)
    assert info is not None and provider(store=store).info("RU000A10C1S1") is None
    assert provider().info(OFZ).regnumber == "26254RMFS" and info.regnumber is None
    lookups = iss.count("/securities")

    # A restart within a week: no request to MOEX.
    p2 = provider(store=store)
    assert p2.info(GOLD) == info and p2.info("RU000A10C1S1") is None
    assert iss.count("/securities") == lookups
    assert p2.price_rub(GOLD, date(2022, 7, 22)) == D("0.8304")  # boards come from the saved data too

    # Old data and MOEX is down: the old data is used.
    later = provider(store=store, today=lambda: date(TODAY.year + 1, 1, 15))
    iss.fail.add("/securities")
    assert later.info(GOLD) == info


# --- HTTP layer ---------------------------------------------------------------


def test_http_layer_parses_decimals_and_sends_user_agent(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout, context=None):
        seen["ua"] = req.get_header("User-agent")
        seen["url"] = req.full_url
        return io.BytesIO(json.dumps({"x": 81.33}).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    data = provider()._get("/securities.json", q=OFZ)
    assert data == {"x": D("81.33")}
    assert seen["ua"] == "invest-analytics"
    assert seen["url"].startswith("https://iss.moex.com/iss/securities.json?q=RU000A10D533")


# --- static prices ------------------------------------------------------------


def test_static_security_prices():
    p = StaticSecurityPrices({OFZ: {date(2026, 12, 4): "828.97", date(2026, 12, 7): 827}})
    assert p.price_rub(OFZ, date(2026, 12, 6)) == D("828.97")
    assert p.price_rub(OFZ, date(2030, 1, 1)) == D(827)
    with pytest.raises(LookupError):
        p.price_rub(OFZ, date(2026, 12, 3))
    with pytest.raises(UnknownSecurity):
        p.price_rub(FXWO, date(2026, 12, 4))
    assert p.info(OFZ).isin == OFZ
    assert p.info(FXWO) is None
