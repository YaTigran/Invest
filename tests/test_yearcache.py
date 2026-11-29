import json
import urllib.error
from datetime import date
from decimal import Decimal as D

import pytest

from invest.marketdata import MarketDataStore, import_json_cache
from invest.yearcache import YearSeriesCache


class Clock:
    def __init__(self, d):
        self.d = d

    def __call__(self):
        return self.d


def test_current_year_reloads_daily_and_falls_back_on_outage(tmp_path):
    store = MarketDataStore(tmp_path / "market.db")
    clock = Clock(date(2025, 3, 10))
    calls = []
    state = {"down": False}

    def fetch(key, year):
        calls.append(year)
        if state["down"]:
            raise urllib.error.URLError("handshake timed out")
        return {date(2025, 3, 10): D(len(calls))}

    c = YearSeriesCache(fetch, store, "t", clock)
    assert c.last_on_or_before("X", date(2025, 3, 10)) == 1
    assert c.last_on_or_before("X", date(2025, 3, 10)) == 1  # same day: memory
    assert store.year_info("t", "X", 2025) == (False, date(2025, 3, 10))

    # Restart on the same day: read from the database, no download.
    c_restart = YearSeriesCache(fetch, store, "t", clock)
    assert c_restart.last_on_or_before("X", date(2025, 3, 10)) == 1
    assert len(calls) == 1

    # Next day the source is down: memory data is used.
    clock.d = date(2025, 3, 11)
    state["down"] = True
    assert c.last_on_or_before("X", date(2025, 3, 11)) == 1

    # New process, source is down: the database is used.
    c2 = YearSeriesCache(fetch, store, "t", clock)
    assert c2.last_on_or_before("X", date(2025, 3, 11)) == 1

    # No saved data at all: the error goes up.
    c3 = YearSeriesCache(fetch, MarketDataStore(":memory:"), "t", clock)
    with pytest.raises(urllib.error.URLError):
        c3.last_on_or_before("X", date(2025, 3, 11))


def test_incomplete_year_is_loaded_again_when_it_is_past(tmp_path):
    store = MarketDataStore(tmp_path / "market.db")
    YearSeriesCache(lambda k, y: {date(2025, 6, 1): D(1)}, store, "t", Clock(date(2025, 6, 1))).year("X", 2025)

    # A year later 2025 is a past year: it must be loaded in full, not taken from the partial data.
    full = {date(2025, 6, 1): D(1), date(2025, 12, 31): D(2)}
    calls = []
    c = YearSeriesCache(lambda k, y: calls.append(y) or full, store, "t", Clock(date(2026, 2, 1)))
    assert c.last_on_or_before("X", date(2025, 12, 31)) == 2
    assert calls == [2025]
    assert store.year_info("t", "X", 2025) == (True, date(2026, 2, 1))

    # And then it is never downloaded again.
    c2 = YearSeriesCache(lambda k, y: pytest.fail("must use the database"), store, "t", Clock(date(2027, 1, 1)))
    assert c2.last_on_or_before("X", date(2025, 12, 31)) == 2


def test_save_year_replaces_only_that_year():
    s = MarketDataStore(":memory:")
    s.save_year("cbr", "USD", 2024, {date(2024, 1, 10): D("90.4")}, True, date(2025, 1, 1))
    s.save_year("cbr", "USD", 2025, {date(2025, 1, 10): D("101")}, False, date(2025, 1, 10))
    s.save_year("cbr", "USD", 2025, {date(2025, 1, 11): D("102")}, False, date(2025, 1, 11))
    assert s.read_year("cbr", "USD", 2024) == {date(2024, 1, 10): D("90.4")}
    assert s.read_year("cbr", "USD", 2025) == {date(2025, 1, 11): D("102")}
    assert s.stats() == [{"source": "cbr", "symbol": "USD", "days": 2, "from": "2024-01-10", "to": "2025-01-11"}]


def test_import_old_json_cache(tmp_path):
    old = tmp_path / "cbr_cache"
    old.mkdir()
    (old / "cbr_USD_2024.json").write_text(json.dumps({"2024-01-10": "90.404"}))
    (old / "cbr_USD_2026.partial.json").write_text(json.dumps({"2026-11-28": "82.27"}))
    (old / "notes.txt").write_text("keep me")
    store = MarketDataStore(":memory:")

    assert import_json_cache(store, old, today=date(2026, 11, 29)) == 2
    assert store.year_info("cbr", "USD", 2024) == (True, date(2026, 11, 29))
    assert store.year_info("cbr", "USD", 2026)[0] is False
    assert store.read_year("cbr", "USD", 2024) == {date(2024, 1, 10): D("90.404")}
    assert sorted(p.name for p in old.iterdir()) == ["notes.txt"]  # only cache files are deleted
