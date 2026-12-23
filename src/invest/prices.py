"""Crypto prices (Binance) and a rate provider for fiat + crypto + securities."""

from __future__ import annotations

import bisect
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Protocol

from invest.fx import RateProvider
from invest.money import Asset, Currency, is_fiat, is_security
from invest.marketdata import MarketDataStore
from invest.yearcache import NETWORK_ERRORS, YearSeriesCache

# Coins with a fixed price of 1 USD. Binance has no USDT/USD pair.
USD_PEGGED = {"USDT"}


@dataclass(frozen=True, slots=True)
class LivePrice:
    asset: Asset
    price_usd: Decimal
    change_24h: Decimal | None  # 0.012 = +1.2 %
    fetched_at: datetime


class CryptoPriceProvider(Protocol):
    def price_usd(self, asset: Asset, on: date) -> Decimal:
        """USD for 1 unit of `asset` at the end of day `on` (today: live price)."""
        ...

    def live(self, asset: Asset) -> LivePrice: ...

    def check(self, asset: Asset) -> Decimal | None:
        """Live USD price, or None if the asset is unknown."""
        ...


class UnknownAsset(LookupError):
    pass


class BinancePriceProvider:
    """Prices from Binance spot pairs `<ASSET>USDT`. USDT = 1 USD.

    - Past dates: daily close (candle 00:00-24:00 UTC). One request per asset per year.
      Caching and the fallback for outages: see `YearSeriesCache`.
    - Today and later: the last completed daily close.
    """

    BASE = "https://api.binance.com/api/v3"
    ATTEMPTS = 3

    def __init__(
        self,
        store: MarketDataStore | None = None,
        live_ttl: float = 60.0,
        timeout: float = 10.0,
        today: Callable[[], date] = date.today,
    ):
        self._live_ttl = live_ttl
        self._timeout = timeout
        self._today = today
        self._cache = YearSeriesCache(self._fetch_year, store, "binance", today, self._fetch_range)
        self._live: dict[Asset, tuple[float, LivePrice]] = {}
        self._unknown: set[Asset] = set()
        self._lock = threading.RLock()

    # --- public ---

    def price_usd(self, asset: Asset, on: date) -> Decimal:
        if asset in USD_PEGGED:
            return Decimal(1)
        # Analytics use the last completed daily close. The current day's candle
        # is still moving, so today's value means yesterday's close.
        if on >= self._today():
            on = self._today() - timedelta(days=1)
        value = self._cache.last_on_or_before(asset, on)
        if value is None and on.month == 1:
            value = self._cache.last_on_or_before(asset, date(on.year - 1, 12, 31))
        if value is not None:
            return value
        raise LookupError(f"Нет цены {asset} на {on:%d.%m.%Y}: монета ещё не торговалась на Binance")

    def live(self, asset: Asset) -> LivePrice:
        if asset in USD_PEGGED:
            return LivePrice(asset, Decimal(1), Decimal(0), datetime.now(timezone.utc))
        with self._lock:
            cached = self._live.get(asset)
            if cached and time.monotonic() - cached[0] < self._live_ttl:
                return cached[1]
            try:
                data = self._get("/ticker/24hr", symbol=self._pair(asset))
            except NETWORK_ERRORS:
                if cached:
                    return cached[1]  # last known price; `fetched_at` shows its age
                raise
            price = LivePrice(
                asset=asset,
                price_usd=Decimal(data["lastPrice"]),
                change_24h=Decimal(data["priceChangePercent"]) / 100,
                fetched_at=datetime.now(timezone.utc),
            )
            self._live[asset] = (time.monotonic(), price)
            return price

    def check(self, asset: Asset) -> Decimal | None:
        """Daily-close USD price, or None if Binance has no `<asset>USDT` pair."""
        try:
            return self.price_usd(asset, self._today())
        except UnknownAsset:
            return None

    def refresh(self, asset: Asset, year: int) -> int:
        return len(self._cache.refresh(asset, year))

    def refresh_range(self, asset: Asset, start: date, end: date) -> int:
        return self._cache.refresh_range(asset, start, end)

    # --- internals ---

    def _pair(self, asset: Asset) -> str:
        if asset in self._unknown:
            raise UnknownAsset(f"Не нашли монету {asset} на Binance (пара {asset}USDT)")
        return f"{asset}USDT"

    def _fetch_year(self, asset: Asset, year: int) -> dict[date, Decimal]:
        return self._fetch_range(asset, date(year, 1, 1), date(year, 12, 31))

    def _fetch_range(self, asset: Asset, start_date: date, end_date: date) -> dict[date, Decimal]:
        start = datetime(start_date.year, start_date.month, start_date.day, tzinfo=timezone.utc)
        end = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=timezone.utc)
        rows = self._get(
            "/klines",
            symbol=self._pair(asset),
            interval="1d",
            startTime=int(start.timestamp() * 1000),
            endTime=int(end.timestamp() * 1000),
            limit=1000,
        )
        # kline: [open_time, open, high, low, close, ...]; open_time is 00:00 UTC of the day.
        return {
            datetime.fromtimestamp(r[0] / 1000, tz=timezone.utc).date(): Decimal(r[4])
            for r in rows
        }

    def _get(self, path: str, **params):
        url = f"{self.BASE}{path}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": "invest-analytics"})
        for attempt in range(self.ATTEMPTS):
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    return json.loads(resp.read())
            except urllib.error.HTTPError as e:
                # Binance answers 400 {"code": -1121, "msg": "Invalid symbol."} for unknown pairs.
                if e.code == 400 and "symbol" in params:
                    body = e.read().decode(errors="replace")
                    if "-1121" in body or "Invalid symbol" in body:
                        asset = params["symbol"].removesuffix("USDT")
                        self._unknown.add(asset)
                        raise UnknownAsset(f"Не нашли монету {asset} на Binance (пара {asset}USDT)") from None
                if attempt == self.ATTEMPTS - 1 or e.code < 500:
                    raise
            except NETWORK_ERRORS:
                if attempt == self.ATTEMPTS - 1:
                    raise
            time.sleep(0.5 * 2**attempt)
        raise AssertionError("unreachable")


class SecurityPrices(Protocol):
    def price_rub(self, isin: str, on: date) -> Decimal:
        """RUB for 1 piece at the end of day `on` (bonds: with accrued interest)."""
        ...


class MarketRates:
    """RateProvider for fiat, crypto and securities: RUB for 1 unit of any asset.

    Fiat: from `fiat` (CBR). Crypto: price in USD × CBR rate of USD on the same date.
    Securities (ISIN): RUB for 1 piece from `securities` (MOEX).
    """

    def __init__(self, fiat: RateProvider, crypto: CryptoPriceProvider, securities: SecurityPrices | None = None, key_rate=None):
        self.fiat = fiat
        self.crypto = crypto
        self.securities = securities
        self.key_rate = key_rate

    def rate(self, currency: Asset, on: date) -> Decimal:
        if is_fiat(currency):
            return self.fiat.rate(Currency(currency), on)
        if is_security(currency):
            if self.securities is None:
                raise LookupError(f"Нет источника цен ценных бумаг для {currency}")
            return self.securities.price_rub(currency, on)
        return self.crypto.price_usd(currency, on) * self.fiat.rate(Currency.USD, on)

    def prefetch(self, requests: list[tuple[Asset, date]], workers: int = 6) -> None:
        """Fetch independent rate points concurrently; caches deduplicate the work."""
        if not requests:
            return
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="market-prefetch") as pool:
            list(pool.map(lambda item: self.rate(item[0], item[1]), requests))


class StaticCryptoPrices:
    """Crypto prices from a fixed table (tests, manual prices). Uses the last earlier price."""

    def __init__(self, prices: dict[Asset, dict[date, Decimal | str | int]], change_24h: Decimal | None = None):
        self._dates = {a: sorted(p) for a, p in prices.items()}
        self._prices = {a: {d: Decimal(str(v)) for d, v in p.items()} for a, p in prices.items()}
        self._change = change_24h

    def price_usd(self, asset: Asset, on: date) -> Decimal:
        if asset in USD_PEGGED:
            return Decimal(1)
        if asset not in self._dates:
            raise UnknownAsset(f"Не нашли монету {asset}")
        dates = self._dates[asset]
        i = bisect.bisect_right(dates, on) - 1
        if i < 0:
            raise LookupError(f"Нет цены {asset} на {on}")
        return self._prices[asset][dates[i]]

    def live(self, asset: Asset) -> LivePrice:
        return LivePrice(asset, self.price_usd(asset, date.max), self._change, datetime.now(timezone.utc))

    def check(self, asset: Asset) -> Decimal | None:
        try:
            return self.live(asset).price_usd
        except LookupError:
            return None
