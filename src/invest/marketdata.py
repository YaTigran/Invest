"""Market data database (SQLite): exchange rates and prices by date.

One file (`data/market.db`) for all sources: CBR rates, Binance prices, later MOEX.
It is separate from the portfolio database: it holds only public data that can be
downloaded again.

Tables:
- prices(source, symbol, date, value): value for the end of the day
  (cbr: RUB for 1 unit; binance: USD for 1 unit, daily close).
- loaded_years(source, symbol, year, complete, loaded_on): what was downloaded.
  `complete = 1` for a past year (it does not change any more).
- docs(source, key, value, loaded_on): small JSON documents (for example, MOEX data
  about a security), so a restart does not need the source.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    source TEXT NOT NULL,
    symbol TEXT NOT NULL,
    date   TEXT NOT NULL,
    value  TEXT NOT NULL,
    PRIMARY KEY (source, symbol, date)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS loaded_years (
    source    TEXT NOT NULL,
    symbol    TEXT NOT NULL,
    year      INTEGER NOT NULL,
    complete  INTEGER NOT NULL,
    loaded_on TEXT NOT NULL,
    PRIMARY KEY (source, symbol, year)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS docs (
    source    TEXT NOT NULL,
    key       TEXT NOT NULL,
    value     TEXT NOT NULL,
    loaded_on TEXT NOT NULL,
    PRIMARY KEY (source, key)
) WITHOUT ROWID;
"""


class MarketDataStore:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(SCHEMA)

    def close(self) -> None:
        self._conn.close()

    def year_info(self, source: str, symbol: str, year: int) -> tuple[bool, date] | None:
        """(complete, loaded_on) for a loaded year, or None."""
        with self._lock:
            r = self._conn.execute(
                "SELECT complete, loaded_on FROM loaded_years WHERE source = ? AND symbol = ? AND year = ?",
                (source, symbol, year),
            ).fetchone()
        return (bool(r[0]), date.fromisoformat(r[1])) if r else None

    def read_year(self, source: str, symbol: str, year: int) -> dict[date, Decimal]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT date, value FROM prices WHERE source = ? AND symbol = ? AND date >= ? AND date <= ?",
                (source, symbol, f"{year:04d}-01-01", f"{year:04d}-12-31"),
            ).fetchall()
        return {date.fromisoformat(d): Decimal(v) for d, v in rows}

    def save_year(
        self, source: str, symbol: str, year: int, data: dict[date, Decimal], complete: bool, loaded_on: date
    ) -> None:
        """Replace the data of one year in one transaction."""
        with self._lock:
            c = self._conn
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute(
                    "DELETE FROM prices WHERE source = ? AND symbol = ? AND date >= ? AND date <= ?",
                    (source, symbol, f"{year:04d}-01-01", f"{year:04d}-12-31"),
                )
                c.executemany(
                    "INSERT INTO prices (source, symbol, date, value) VALUES (?, ?, ?, ?)",
                    [(source, symbol, d.isoformat(), str(v)) for d, v in data.items() if d.year == year],
                )
                c.execute(
                    "INSERT OR REPLACE INTO loaded_years (source, symbol, year, complete, loaded_on)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (source, symbol, year, int(complete), loaded_on.isoformat()),
                )
            except BaseException:
                c.execute("ROLLBACK")
                raise
            c.execute("COMMIT")

    def read_doc(self, source: str, key: str) -> tuple[object, date] | None:
        """(value, loaded_on) of a saved JSON document, or None."""
        with self._lock:
            r = self._conn.execute(
                "SELECT value, loaded_on FROM docs WHERE source = ? AND key = ?", (source, key)
            ).fetchone()
        return (json.loads(r[0]), date.fromisoformat(r[1])) if r else None

    def save_doc(self, source: str, key: str, value: object, loaded_on: date) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO docs (source, key, value, loaded_on) VALUES (?, ?, ?, ?)",
                (source, key, json.dumps(value, ensure_ascii=False), loaded_on.isoformat()),
            )

    def stats(self) -> list[dict]:
        """What is in the database: one row per (source, symbol)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT source, symbol, COUNT(*), MIN(date), MAX(date) FROM prices GROUP BY source, symbol"
                " ORDER BY source, symbol"
            ).fetchall()
        return [{"source": s, "symbol": sym, "days": n, "from": a, "to": b} for s, sym, n, a, b in rows]


_CACHE_FILE = re.compile(r"^(?P<source>[a-z]+)_(?P<symbol>[A-Z0-9]+)_(?P<year>\d{4})(?P<partial>\.partial)?\.json$")


def import_json_cache(store: MarketDataStore, directory: Path | str, today: date | None = None) -> int:
    """Move old JSON cache files (`<source>_<SYMBOL>_<year>[.partial].json`) into the database.

    A year that is already in the database is not changed. Imported files are deleted.
    Returns the number of imported files.
    """
    directory = Path(directory)
    if not directory.is_dir():
        return 0
    today = today or date.today()
    imported = 0
    for path in sorted(directory.glob("*.json")):
        m = _CACHE_FILE.match(path.name)
        if not m:
            continue
        source, symbol, year = m["source"], m["symbol"], int(m["year"])
        if store.year_info(source, symbol, year) is None:
            raw = json.loads(path.read_text())
            data = {date.fromisoformat(k): Decimal(v) for k, v in raw.items()}
            complete = m["partial"] is None and year < today.year
            loaded_on = datetime.fromtimestamp(path.stat().st_mtime).date() if not complete else today
            store.save_year(source, symbol, year, data, complete, loaded_on)
            imported += 1
        path.unlink()
    try:
        directory.rmdir()  # only if empty
    except OSError:
        pass
    if imported:
        log.info("market data: imported %d cache files from %s", imported, directory)
    return imported
