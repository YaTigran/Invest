import urllib.error
from datetime import date
from decimal import Decimal as D

import pytest

from invest.yearcache import YearSeriesCache


class Clock:
    def __init__(self, d):
        self.d = d

    def __call__(self):
        return self.d


def test_current_year_reloads_daily_and_falls_back_on_outage(tmp_path):
    clock = Clock(date(2025, 3, 10))
    calls = []
    state = {"down": False}

    def fetch(key, year):
        calls.append(year)
        if state["down"]:
            raise urllib.error.URLError("handshake timed out")
        return {date(2025, 3, 10): D(len(calls))}

    c = YearSeriesCache(fetch, tmp_path, "t", clock)
    assert c.last_on_or_before("X", date(2025, 3, 10)) == 1
    assert c.last_on_or_before("X", date(2025, 3, 10)) == 1  # same day: memory
    assert len(calls) == 1
    assert (tmp_path / "t_X_2025.partial.json").exists()
    assert not (tmp_path / "t_X_2025.json").exists()

    # Next day the source is down: memory data is used.
    clock.d = date(2025, 3, 11)
    state["down"] = True
    assert c.last_on_or_before("X", date(2025, 3, 11)) == 1

    # New process, source is down: the partial file is used.
    c2 = YearSeriesCache(fetch, tmp_path, "t", clock)
    assert c2.last_on_or_before("X", date(2025, 3, 11)) == 1

    # No saved data at all: the error goes up.
    c3 = YearSeriesCache(fetch, tmp_path / "empty", "t", clock)
    with pytest.raises(urllib.error.URLError):
        c3.last_on_or_before("X", date(2025, 3, 11))


def test_partial_file_is_not_used_as_full_past_year(tmp_path):
    def fetch_2025(key, year):
        return {date(2025, 6, 1): D(1)}

    YearSeriesCache(fetch_2025, tmp_path, "t", Clock(date(2025, 6, 1))).year("X", 2025)

    # A year later 2025 is a past year: it must be loaded in full, not taken from the partial file.
    full = {date(2025, 6, 1): D(1), date(2025, 12, 31): D(2)}
    calls = []
    c = YearSeriesCache(lambda k, y: calls.append(y) or full, tmp_path, "t", Clock(date(2026, 2, 1)))
    assert c.last_on_or_before("X", date(2025, 12, 31)) == 2
    assert calls == [2025]
    assert (tmp_path / "t_X_2025.json").exists()
