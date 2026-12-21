"""Cache of daily time series loaded by whole years (exchange rates, crypto prices)."""

from __future__ import annotations

import bisect
import logging
import threading
import urllib.error
from datetime import date, timedelta
from decimal import Decimal
from typing import Callable

from invest.marketdata import MarketDataStore

log = logging.getLogger(__name__)

NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError)

Series = dict[date, Decimal]


class YearSeriesCache:
    """Loads a series for one (symbol, year) with `fetch` and keeps it in memory
    and in the market data database (`store`, optional).

    - Past years: memory, then the database, then `fetch`. A past year does not change,
      so it is downloaded only once.
    - The current year: refreshed at most once per calendar day. This is needed for
      sources that publish new daily closes every day, including weekends.
    - If `fetch` fails with a network error, the last saved data is used
      (memory or the database). So a short outage of the source does not break the
      app; the values can be one or more days old.
    """

    def __init__(
        self,
        fetch: Callable[[str, int], Series],
        store: MarketDataStore | None,
        source: str,
        today: Callable[[], date] = date.today,
        fetch_range: Callable[[str, date, date], Series] | None = None,
    ):
        self._fetch = fetch
        self._fetch_range = fetch_range
        self._store = store
        self._source = source
        self._today = today
        self._memory: dict[tuple[str, int], tuple[list[date], list[Decimal], date]] = {}
        self._key_locks: dict[tuple[str, int], threading.Lock] = {}
        self._lock = threading.RLock()

    def last_on_or_before(self, symbol: str, on: date) -> Decimal | None:
        """Value for the last date <= `on` in the year of `on`, or None."""
        dates, values = self.year(symbol, on.year)
        i = bisect.bisect_right(dates, on) - 1
        return values[i] if i >= 0 else None

    def refresh(self, symbol: str, year: int) -> Series:
        """Force a full reload of one symbol/year and replace the local cache."""
        key = (symbol, year)
        with self._lock:
            key_lock = self._key_locks.setdefault(key, threading.Lock())
        with key_lock:
            data = self._fetch(symbol, year)
            today = self._today()
            if self._store is not None:
                self._store.save_year(self._source, symbol, year, data, year < today.year, today)
            items = sorted(data.items())
            with self._lock:
                self._memory[key] = ([d for d, _ in items], [v for _, v in items], today)
            return data

    def refresh_range(self, symbol: str, start: date, end: date) -> int:
        """Force-reload the selected date range and merge it into local years."""
        if end < start:
            raise ValueError("end must not be before start")
        total = 0
        for year in range(start.year, end.year + 1):
            part_start = max(start, date(year, 1, 1))
            part_end = min(end, date(year, 12, 31))
            key = (symbol, year)
            with self._lock:
                key_lock = self._key_locks.setdefault(key, threading.Lock())
            with key_lock:
                existing = self._from_store(symbol, year) or {}
                if self._fetch_range is not None:
                    fresh = self._fetch_range(symbol, part_start, part_end)
                else:
                    fresh = {
                        d: value
                        for d, value in self._fetch(symbol, year).items()
                        if part_start <= d <= part_end
                    }
                data = {**existing, **fresh}
                today = self._today()
                if self._store is not None:
                    self._store.save_year(self._source, symbol, year, data, year < today.year, today)
                items = sorted(data.items())
                with self._lock:
                    self._memory[key] = ([d for d, _ in items], [v for _, v in items], today)
                total += len(fresh)
        return total

    def year(self, symbol: str, year: int) -> tuple[list[date], list[Decimal]]:
        key = (symbol, year)
        with self._lock:
            today = self._today()
            cached = self._memory.get((symbol, year))
            if cached and (year < today.year or cached[2] == today):
                return cached[0], cached[1]
            key_lock = self._key_locks.setdefault(key, threading.Lock())

        # Different symbols/years may fetch concurrently. Only callers for the
        # same symbol/year wait for each other, preventing duplicate downloads.
        with key_lock:
            with self._lock:
                today = self._today()
                cached = self._memory.get(key)
                if cached and (year < today.year or cached[2] == today):
                    return cached[0], cached[1]
            data = self._from_store(symbol, year)
            loaded_today = False
            if self._store is not None:
                info = self._store.year_info(self._source, symbol, year)
                loaded_today = info is not None and info[1] == today
            if data is not None and self._fetch_range is not None and year == today.year and not loaded_today:
                last = max(data) if data else date(year, 1, 1) - timedelta(days=1)
                start = max(date(year, 1, 1), last + timedelta(days=1))
                try:
                    fresh = self._fetch_range(symbol, start, today) if start <= today else {}
                except NETWORK_ERRORS as e:
                    fresh = {}
                    log.warning("%s %s %s: source is not available (%s), using saved data", self._source, symbol, year, e)
                data = {**data, **fresh}
                if self._store is not None:
                    self._store.save_year(self._source, symbol, year, data, False, today)
            if data is None:
                try:
                    data = self._fetch(symbol, year)
                except NETWORK_ERRORS as e:
                    data = self._stale(symbol, year, cached)
                    if data is None:
                        raise
                    log.warning("%s %s %s: source is not available (%s), using saved data", self._source, symbol, year, e)
                else:
                    if self._store is not None:
                        self._store.save_year(self._source, symbol, year, data, year < today.year, today)
            items = sorted(data.items())
            result = ([d for d, _ in items], [v for _, v in items], today)
            with self._lock:
                self._memory[key] = result
            return result[0], result[1]

    def _from_store(self, symbol: str, year: int) -> Series | None:
        if self._store is None:
            return None
        info = self._store.year_info(self._source, symbol, year)
        if info is None:
            return None
        return self._store.read_year(self._source, symbol, year)

    def _stale(self, symbol: str, year: int, cached) -> Series | None:
        if cached:
            return dict(zip(cached[0], cached[1]))
        if self._store is not None and self._store.year_info(self._source, symbol, year) is not None:
            return self._store.read_year(self._source, symbol, year)
        return None
