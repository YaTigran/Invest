"""Exchange rates. The base currency is RUB: a rate is "RUB for 1 unit of currency"."""

from __future__ import annotations

import bisect
import html
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Callable, Mapping, Protocol

from invest.money import Currency, Money
from invest.marketdata import MarketDataStore
from invest.yearcache import NETWORK_ERRORS, YearSeriesCache


class RateProvider(Protocol):
    def rate(self, currency: Currency, on: date) -> Decimal:
        """RUB for 1 unit of `currency` on date `on`."""
        ...


def convert(money: Money, to: Currency, on: date, rates: RateProvider) -> Money:
    """Convert money to another currency through RUB at the rates of date `on`."""
    if money.currency == to:
        return money
    rub = money.amount * rates.rate(money.currency, on)
    return Money(rub / rates.rate(to, on), to)


class StaticRateProvider:
    """Rates from a fixed table. For a date without a rate, uses the last earlier rate.

    Use it for tests and for manual rates.
    """

    def __init__(self, rates: Mapping[Currency, Mapping[date, Decimal | str | int]]):
        self._dates: dict[Currency, list[date]] = {}
        self._values: dict[Currency, list[Decimal]] = {}
        for cur, by_date in rates.items():
            items = sorted(by_date.items())
            self._dates[cur] = [d for d, _ in items]
            self._values[cur] = [Decimal(str(v)) for _, v in items]

    def rate(self, currency: Currency, on: date) -> Decimal:
        if currency == Currency.RUB:
            return Decimal(1)
        dates = self._dates.get(currency)
        if not dates:
            raise LookupError(f"No rates for {currency}")
        i = bisect.bisect_right(dates, on) - 1
        if i < 0:
            raise LookupError(f"No rate for {currency} on or before {on}")
        return self._values[currency][i]


class CbrRateProvider:
    """Official rates of the Central Bank of Russia (cbr.ru).

    Downloads a whole year of rates for one currency in one request (XML_dynamic).
    CBR publishes records only for dates when a new rate starts. For other dates
    (weekends, holidays) the last earlier rate is in effect, so we use it.
    Caching and the fallback for outages: see `YearSeriesCache`.
    """

    URL = "https://www.cbr.ru/scripts/XML_dynamic.asp?date_req1={:%d/%m/%Y}&date_req2={:%d/%m/%Y}&VAL_NM_RQ={}"
    # code -> (CBR id, name, nominal for display as CBR publishes it)
    CURRENCIES: dict[str, tuple[str, str, int]] = {
        "USD": ("R01235", "Доллар США", 1),
        "EUR": ("R01239", "Евро", 1),
        "AMD": ("R01060", "Армянский драм", 100),
    }
    CBR_IDS = {code: info[0] for code, info in CURRENCIES.items()}
    ATTEMPTS = 3

    def __init__(
        self,
        store: MarketDataStore | None = None,
        timeout: float = 5.0,
        today: Callable[[], date] = date.today,
    ):
        self._timeout = timeout
        self._cache = YearSeriesCache(self._fetch_year, store, "cbr", today, self._fetch_range)

    def rate(self, currency: Currency | str, on: date) -> Decimal:
        """RUB for 1 unit of `currency` (any code from CURRENCIES) in effect on `on`."""
        if currency == Currency.RUB:
            return Decimal(1)
        record = self.record_on(str(currency), on)
        if record is None:
            raise LookupError(f"Нет курса ЦБ для {currency} на {on:%d.%m.%Y}")
        return record[1]

    def record_on(self, code: str, on: date) -> tuple[date, Decimal] | None:
        """The CBR record in effect on `on`: (date of the record, RUB for 1 unit)."""
        self._check_code(code)
        # Look in the year of `on`, then in the year before (for example, 1-9 January).
        for year in (on.year, on.year - 1):
            dates, values = self._cache.year(code, year)
            i = bisect.bisect_right(dates, min(on, date(year, 12, 31))) - 1
            if i >= 0:
                return dates[i], values[i]
        return None

    def previous_record(self, code: str, before: date) -> tuple[date, Decimal] | None:
        """The last CBR record with a date strictly before `before`."""
        return self.record_on(code, before - timedelta(days=1))

    def records(self, code: str, start: date, end: date) -> list[tuple[date, Decimal]]:
        """CBR records with dates in (start, end], in date order."""
        self._check_code(code)
        result: list[tuple[date, Decimal]] = []
        for year in range(start.year, end.year + 1):
            dates, values = self._cache.year(code, year)
            result.extend((d, v) for d, v in zip(dates, values) if start < d <= end)
        return result

    def _check_code(self, code: str) -> None:
        if code not in self.CURRENCIES:
            raise LookupError(f"Нет данных ЦБ для валюты {code}")

    def _fetch_year(self, currency: str, year: int) -> dict[date, Decimal]:
        return self._fetch_range(currency, date(year, 1, 1), date(year, 12, 31))

    def _fetch_range(self, currency: str, start: date, end: date) -> dict[date, Decimal]:
        url = self.URL.format(start, end, self.CBR_IDS[str(currency)])
        req = urllib.request.Request(url, headers={"User-Agent": "invest-analytics"})
        # cbr.ru sometimes does not answer the TLS handshake: try again a few times.
        for attempt in range(self.ATTEMPTS):
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    return parse_cbr_dynamic_xml(resp.read())
            except NETWORK_ERRORS:
                if attempt == self.ATTEMPTS - 1:
                    raise
                time.sleep(0.5 * 2**attempt)
        raise AssertionError("unreachable")


class CbrKeyRateProvider:
    """Bank of Russia key rate, cached as a daily time series."""

    URL = "https://www.cbr.ru/hd_base/KeyRate/?UniDbQuery.From={:%d.%m.%Y}&UniDbQuery.To={:%d.%m.%Y}&UniDbQuery.Posted=True"

    def __init__(self, store: MarketDataStore | None = None, timeout: float = 5.0, today: Callable[[], date] = date.today):
        self._timeout = timeout
        self._today = today
        self._cache = YearSeriesCache(self._fetch_year, store, "cbr-key-rate", today, self._fetch_range)

    def rate(self, on: date) -> Decimal:
        for year in (on.year, on.year - 1):
            dates, values = self._cache.year("RUB", year)
            i = bisect.bisect_right(dates, min(on, date(year, 12, 31))) - 1
            if i >= 0:
                return values[i]
        raise LookupError(f"Нет ключевой ставки ЦБ на {on:%d.%m.%Y}")

    def _fetch_year(self, _: str, year: int) -> dict[date, Decimal]:
        return self._fetch_range("RUB", date(year, 1, 1), date(year, 12, 31))

    def _fetch_range(self, _: str, start: date, end: date) -> dict[date, Decimal]:
        req = urllib.request.Request(self.URL.format(start, end), headers={"User-Agent": "invest-analytics"})
        with urllib.request.urlopen(req, timeout=self._timeout) as response:
            source = html.unescape(response.read().decode("utf-8", errors="replace"))
        text = re.sub(r"<[^>]+>", " ", source)
        result: dict[date, Decimal] = {}
        for raw_date, raw_rate in re.findall(r"(\d{2}\.\d{2}\.\d{4})\s+([0-9]+(?:[,.][0-9]+)?)", text):
            result[datetime.strptime(raw_date, "%d.%m.%Y").date()] = Decimal(raw_rate.replace(",", "."))
        if not result:
            raise LookupError("ЦБ не вернул данные по ключевой ставке")
        return result

    def refresh(self, code: str, year: int) -> int:
        return len(self._cache.refresh(code, year))

    def refresh_range(self, code: str, start: date, end: date) -> int:
        return self._cache.refresh_range(code, start, end)

def parse_cbr_dynamic_xml(data: bytes) -> dict[date, Decimal]:
    """Parse CBR XML_dynamic response into {date: RUB per 1 unit}."""
    root = ET.fromstring(data)
    result: dict[date, Decimal] = {}
    for rec in root.iter("Record"):
        d = datetime.strptime(rec.get("Date", ""), "%d.%m.%Y").date()
        value = rec.findtext("Value")
        nominal = rec.findtext("Nominal") or "1"
        if value:
            result[d] = Decimal(value.replace(",", ".")) / Decimal(nominal)
    return result
