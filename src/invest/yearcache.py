"""Cache of daily time series loaded by whole years (exchange rates, crypto prices)."""

from __future__ import annotations

import bisect
import logging
import threading
import urllib.error
from datetime import date
from decimal import Decimal
from typing import Callable

from invest.marketdata import MarketDataStore

log = logging.getLogger(__name__)

NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError)

Series = dict[date, Decimal]


class YearSeriesCache:
    """Loads a series for one (symbol, year) with `fetch` and keeps it in memory
    and in the market data database (`store`, optional).

    - Any year: memory, then the database, then `fetch`.
      Once a year has been saved locally, it is never downloaded again automatically.
      This keeps analytics reproducible and avoids repeated requests for a partially
      completed current year; callers should request a refresh explicitly if needed.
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
    ):
        self._fetch = fetch
        self._store = store
        self._source = source
        self._today = today
        self._memory: dict[tuple[str, int], tuple[list[date], list[Decimal], date]] = {}
        self._lock = threading.RLock()

    def last_on_or_before(self, symbol: str, on: date) -> Decimal | None:
        """Value for the last date <= `on` in the year of `on`, or None."""
        dates, values = self.year(symbol, on.year)
        i = bisect.bisect_right(dates, on) - 1
        return values[i] if i >= 0 else None

    def year(self, symbol: str, year: int) -> tuple[list[date], list[Decimal]]:
        today = self._today()
        with self._lock:
            cached = self._memory.get((symbol, year))
            if cached:
                return cached[0], cached[1]
            data = self._from_store(symbol, year)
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
            self._memory[(symbol, year)] = result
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
