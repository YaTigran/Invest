"""Cache of daily time series loaded by whole years (exchange rates, crypto prices)."""

from __future__ import annotations

import bisect
import json
import logging
import threading
import urllib.error
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError)

Series = dict[date, Decimal]


class YearSeriesCache:
    """Loads a series for one (key, year) with `fetch` and keeps it.

    - Past years: memory, then disk file `<prefix>_<key>_<year>.json`, then `fetch`.
      Data of a past year does not change, so it is never loaded again.
    - The current year: loaded again once per day. A copy goes to
      `<prefix>_<key>_<year>.partial.json`.
    - If `fetch` fails with a network error, the last saved data is used
      (memory or the partial file). So a short outage of the source does not
      break the app; the values can be one or more days old.
    """

    def __init__(
        self,
        fetch: Callable[[str, int], Series],
        cache_dir: Path | str | None,
        prefix: str,
        today: Callable[[], date] = date.today,
    ):
        self._fetch = fetch
        self._dir = Path(cache_dir) if cache_dir else None
        self._prefix = prefix
        self._today = today
        self._memory: dict[tuple[str, int], tuple[list[date], list[Decimal], date]] = {}
        self._lock = threading.RLock()

    def last_on_or_before(self, key: str, on: date) -> Decimal | None:
        """Value for the last date <= `on` in the year of `on`, or None."""
        dates, values = self.year(key, on.year)
        i = bisect.bisect_right(dates, on) - 1
        return values[i] if i >= 0 else None

    def year(self, key: str, year: int) -> tuple[list[date], list[Decimal]]:
        today = self._today()
        with self._lock:
            cached = self._memory.get((key, year))
            if cached and (year < today.year or cached[2] == today):
                return cached[0], cached[1]
            data = self._read(key, year, partial=False) if year < today.year else None
            if data is None:
                try:
                    data = self._fetch(key, year)
                except NETWORK_ERRORS as e:
                    data = self._stale(key, year, cached)
                    if data is None:
                        raise
                    log.warning("%s %s %s: source is not available (%s), using saved data", self._prefix, key, year, e)
                else:
                    self._write(key, year, data, partial=year >= today.year)
            items = sorted(data.items())
            result = ([d for d, _ in items], [v for _, v in items], today)
            self._memory[(key, year)] = result
            return result[0], result[1]

    def _stale(self, key, year, cached) -> Series | None:
        if cached:
            return dict(zip(cached[0], cached[1]))
        return self._read(key, year, partial=True)

    def _path(self, key: str, year: int, partial: bool) -> Path | None:
        if self._dir is None:
            return None
        return self._dir / f"{self._prefix}_{key}_{year}{'.partial' if partial else ''}.json"

    def _read(self, key: str, year: int, partial: bool) -> Series | None:
        path = self._path(key, year, partial)
        if path is None or not path.exists():
            return None
        return {date.fromisoformat(k): Decimal(v) for k, v in json.loads(path.read_text()).items()}

    def _write(self, key: str, year: int, data: Series, partial: bool) -> None:
        path = self._path(key, year, partial)
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({k.isoformat(): str(v) for k, v in data.items()}))
        tmp.replace(path)
