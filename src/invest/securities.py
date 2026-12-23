"""Security prices (bonds, funds, shares) from the Moscow Exchange (MOEX ISS).

Securities use the ISIN as the asset code. MOEX keys its data by SECID, so we
first find all SECIDs of the ISIN, then merge their histories.
"""

from __future__ import annotations

import bisect
import html
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Callable, Protocol

from invest.fx import RateProvider
from invest.marketdata import MarketDataStore
from invest.money import Currency, is_security
from invest.yearcache import NETWORK_ERRORS, YearSeriesCache

RUB_CODES = {"RUB", "SUR"}  # MOEX uses SUR for rubles in old fields
BOND_GROUPS = {"stock_bonds", "stock_eurobond"}
SHARE_GROUPS = {"stock_shares", "stock_dr", "stock_foreign_shares", "stock_ppif", "stock_etf"}
KNOWN_FLOATING_FORMULAS = {
    "RU000A10ASW4": "Ключевая ставка ЦБ РФ (лаг 7 дней) + 3,40 п.п.",
    "RU000A10F140": "Ключевая ставка ЦБ РФ + 1,60 п.п.",
}

# How far back to look for the last known price (for example, a frozen fund).
MAX_YEARS_BACK = 10

HISTORY_COLUMNS = (
    "TRADEDATE,BOARDID,CLOSE,LEGALCLOSEPRICE,ACCINT,FACEVALUE,FACEUNIT,CURRENCYID,WAPRICE,MARKETPRICE3"
)
# Clean price priority for a day in the history.
PRICE_FIELDS = ("LEGALCLOSEPRICE", "CLOSE", "MARKETPRICE3", "WAPRICE")
# Live price priority (marketdata block). LAST is empty before the first trade of the day.
LIVE_PRICE_FIELDS = ("LAST", "LCURRENTPRICE", "MARKETPRICETODAY", "MARKETPRICE")


@dataclass(frozen=True, slots=True)
class SecurityInfo:
    isin: str
    secids: tuple[str, ...]  # all MOEX SECIDs of the ISIN; the traded one first
    shortname: str
    type: str  # MOEX type: ofz_bond, corporate_bond, exchange_ppif, common_share, ...
    market: str  # "bonds" | "shares"
    board: str  # primary board of the first SECID
    face_unit: str | None  # bonds: currency of the face value (RUB, USD, EUR, CNY, ...)
    traded: bool = False  # True if the first SECID is traded now
    regnumber: str | None = None  # state registration number of the issue (for example, 26254RMFS)
    # Bond terms. MOEX exposes these as optional description fields; they are
    # deliberately optional because funds and shares do not have them.
    maturity_date: str | None = None
    coupon_date: str | None = None
    coupon_period: int | None = None  # days between coupon payments
    coupon_value: Decimal | None = None  # coupon amount per face value
    coupon_percent: Decimal | None = None  # fixed annual coupon rate
    coupon_type: str | None = None
    face_value: Decimal | None = None
    terms_version: int = 5
    coupon_formula: str | None = None
    yield_percent: Decimal | None = None


class SecurityPriceProvider(Protocol):
    def price_rub(self, isin: str, on: date) -> Decimal:
        """RUB for 1 piece at the end of day `on`.

        Bonds: dirty price = clean price % × face value / 100 + accrued interest (НКД).
        Today and later: live price.
        """
        ...

    def info(self, isin: str) -> SecurityInfo | None: ...


class UnknownSecurity(LookupError):
    pass


def _rub(code: str | None) -> str | None:
    """Currency code with SUR replaced by RUB."""
    if code is None:
        return None
    code = str(code).upper()
    return "RUB" if code in RUB_CODES else code


def _first(row: dict, fields: tuple[str, ...]) -> Decimal | None:
    for f in fields:
        v = row.get(f)
        if v is not None and v != 0:
            return Decimal(v)
    return None


class MoexPriceProvider:
    """Prices from MOEX ISS (iss.moex.com). No API key is needed.

    - Past dates: daily history of all SECIDs of the ISIN. One request (or a few
      pages) per SECID per year. The final RUB value per day is cached:
      see `YearSeriesCache` (source "moex", symbol = ISIN).
    - Board: per day, the primary board of the SECID. If it has no price that
      day, another main board ("TQ*") with prices in rubles. A security can move
      between boards (GOLD: TQTF until 2026-06-19, then TQBR).
    - Weekends, holidays, a delisted or frozen security: the last earlier value.
      We look back up to `MAX_YEARS_BACK` years.
    - Today and later: the last completed daily close.

    TLS: iss.moex.com has a certificate from "Russian Trusted Root CA". This root
    is not in the usual CA bundles (Python, Homebrew OpenSSL). Give its PEM file in
    `cafile`; it is added to the default CAs, only for requests to MOEX.
    `base` replaces the ISS address (for example, "http://iss.moex.com/iss").
    """

    BASE = "https://iss.moex.com/iss"
    ATTEMPTS = 3

    def __init__(
        self,
        store: MarketDataStore | None = None,
        fx: RateProvider | None = None,
        live_ttl: float = 60.0,
        timeout: float = 10.0,
        today: Callable[[], date] = date.today,
        cafile: str | Path | None = None,
        base: str | None = None,
    ):
        if base:
            self.BASE = base.rstrip("/")
        self._fx = fx
        self._ssl = ssl.create_default_context()
        if cafile is not None:
            self._ssl.load_verify_locations(cafile=str(cafile))
        self._live_ttl = live_ttl
        self._timeout = timeout
        self._today = today
        self._cache = YearSeriesCache(self._fetch_year, store, "moex", today, self._fetch_range)
        self._infos: dict[str, SecurityInfo | None] = {}
        self._boards: dict[str, dict[str, str]] = {}  # isin -> {secid: primary board}
        self._store = store
        self._live: dict[str, tuple[float, Decimal]] = {}
        # Bond terms and accrued interest are not intraday analytics. Keep the
        # current NKD for each ISIN for the whole local calendar day so opening
        # or refreshing the dashboard does not hit MOEX repeatedly.
        self._accrued: dict[str, tuple[date, Decimal | None]] = {}
        self._info_locks: dict[str, threading.Lock] = {}
        self._lock = threading.RLock()

    # --- public ---

    def price_rub(self, isin: str, on: date) -> Decimal:
        info = self._require(isin)
        # Analytics use the last completed daily close. A live intraday quote is
        # deliberately excluded so all reports use one consistent price basis.
        if on >= self._today():
            on = self._today() - timedelta(days=1)
        return self._last_known(info, on)

    def current_accrued_rub(self, isin: str) -> Decimal | None:
        """Current accrued coupon (НКД) in RUB, when MOEX publishes it."""
        isin = str(isin).upper()
        today = self._today()
        with self._lock:
            cached = self._accrued.get(isin)
            if cached is not None and cached[0] == today:
                return cached[1]
        info = self._require(isin)
        if info.market != "bonds" or not info.traded:
            with self._lock:
                self._accrued[isin] = (today, None)
            return None
        data = self._get(
            f"/engines/stock/markets/{info.market}/boards/{info.board}/securities/{info.secids[0]}.json",
            **{"iss.meta": "off", "iss.only": "securities", "securities.columns": "ACCRUEDINT,CURRENCYID"},
        )
        row = _block_row(data, "securities")
        if not row or row.get("ACCRUEDINT") in (None, ""):
            with self._lock:
                self._accrued[isin] = (today, None)
            return None
        value = Decimal(str(row["ACCRUEDINT"])) * self._rate(info, _rub(row.get("CURRENCYID")) or "RUB", today)
        with self._lock:
            self._accrued[isin] = (today, value)
        return value

    # Data about a security changes rarely (board, name): ask MOEX again after this many days.
    INFO_MAX_AGE_DAYS = 7

    def info(self, isin: str) -> SecurityInfo | None:
        """Data about the security, or None if MOEX does not know the ISIN.

        Kept in memory and in the market data database: after a restart the app does
        not wait for MOEX. If MOEX is not available, old saved data is used.
        """
        isin = str(isin).upper()
        with self._lock:
            if isin in self._infos:
                return self._infos[isin]
            if not is_security(isin):
                self._infos[isin] = None
                return None
            info_lock = self._info_locks.setdefault(isin, threading.Lock())

        # Metadata for different ISINs can be loaded concurrently; only the
        # same ISIN is serialized to avoid duplicate requests.
        with info_lock:
            with self._lock:
                if isin in self._infos:
                    return self._infos[isin]
            saved = self._store.read_doc("moex-info", isin) if self._store is not None else None
            # Data saved by an older version has no reg. number: ask MOEX again.
            fresh = saved is not None and (self._today() - saved[1]).days < self.INFO_MAX_AGE_DAYS
            # Refresh metadata written by older versions: bond terms were added
            # after the original MOEX cache format.
            fresh = fresh and (not saved[0].get("info") or ("regnumber" in saved[0]["info"] and saved[0]["info"].get("terms_version") == 5))
            if fresh:
                info = self._info_from_doc(isin, saved[0])
            else:
                try:
                    info = self._load_info(isin)
                except NETWORK_ERRORS:
                    if saved is None:
                        raise
                    info = self._info_from_doc(isin, saved[0])
                else:
                    if self._store is not None:
                        doc = {"info": _info_doc(info), "boards": self._boards.get(isin, {})} if info else {"info": None}
                        self._store.save_doc("moex-info", isin, doc, self._today())
            with self._lock:
                self._infos[isin] = info
            return info

    def refresh(self, isin: str, year: int) -> int:
        return len(self._cache.refresh(str(isin).upper(), year))

    def refresh_range(self, isin: str, start: date, end: date) -> int:
        return self._cache.refresh_range(str(isin).upper(), start, end)

    def _info_from_doc(self, isin: str, doc) -> SecurityInfo | None:
        if not doc.get("info"):
            return None
        self._boards[isin] = dict(doc.get("boards") or {})
        d = dict(doc["info"])
        d["secids"] = tuple(d["secids"])
        for key in ("coupon_value", "coupon_percent", "face_value", "yield_percent"):
            if d.get(key) is not None:
                d[key] = Decimal(str(d[key]))
        return SecurityInfo(**d)

    # --- internals: lookup ---

    def _require(self, isin: str) -> SecurityInfo:
        info = self.info(isin)
        if info is None:
            raise UnknownSecurity(f"Не нашли бумагу {isin} на Московской бирже")
        return info

    def _load_info(self, isin: str) -> SecurityInfo | None:
        data = self._get(
            "/securities.json",
            q=isin,
            **{"iss.meta": "off", "securities.columns": "secid,shortname,regnumber,isin,is_traded,type,group,primary_boardid"},
        )
        block = data["securities"]
        rows = [dict(zip(block["columns"], r)) for r in block["data"]]
        # `q` is a text search: keep only exact ISIN matches on the stock engine.
        rows = [
            r for r in rows
            if str(r.get("isin") or "").upper() == isin and (r.get("group") or "").startswith("stock_")
        ]
        if not rows:
            return None
        rows.sort(key=lambda r: -int(r.get("is_traded") or 0))  # traded SECID first (stable sort)
        main = rows[0]

        desc = self._get(
            f"/securities/{main['secid']}.json",
            **{
                "iss.meta": "off",
                "iss.only": "description,boards,securities",
                "description.columns": "name,value",
                "boards.columns": "boardid,market,engine,is_primary",
                "securities.columns": "COUPONPERIOD,COUPONVALUE,COUPONPERCENT,COUPONDATE,NEXTCOUPON,MATDATE,COUPONTYPE,FACEVALUE,FACEUNIT,YIELD,YIELDDATPREVWAPRICE",
            },
        )
        fields = {n: v for n, v in desc["description"]["data"]}
        # Current bond terms are exposed by ISS in the securities block. Keep
        # description fields as a fallback for older ISS responses.
        terms_block = desc.get("securities") or {}
        terms = dict(zip(terms_block.get("columns", []), (terms_block.get("data") or [[]])[0])) if terms_block.get("data") else {}
        fields = {**fields, **{k: v for k, v in terms.items() if v not in (None, "")}}
        boards = [dict(zip(desc["boards"]["columns"], r)) for r in desc["boards"]["data"]]
        market = next(
            (b["market"] for b in boards if b["boardid"] == main["primary_boardid"] and b["engine"] == "stock"),
            None,
        )
        if market not in ("bonds", "shares"):
            group, type_ = main.get("group") or "", main.get("type") or ""
            if group in BOND_GROUPS or "bond" in type_:
                market = "bonds"
            elif group in SHARE_GROUPS:
                market = "shares"
            else:
                return None  # indexes, deposits and other things without a price per piece
        with self._lock:
            self._boards[isin] = {r["secid"]: r["primary_boardid"] for r in rows}
        def dec(name: str) -> Decimal | None:
            value = fields.get(name)
            if value in (None, ""):
                return None
            try:
                return Decimal(str(value))
            except Exception:
                return None

        def text(name: str) -> str | None:
            value = fields.get(name)
            return str(value) if value not in (None, "") else None

        period = dec("COUPONPERIOD")
        # A failed web-card lookup must never prevent the regular ISS terms
        # from loading. Known formulas are used immediately; other issues try
        # the generic MOEX card parser.
        coupon_formula = KNOWN_FLOATING_FORMULAS.get(isin) or self._coupon_formula(isin)
        return SecurityInfo(
            isin=isin,
            secids=tuple(r["secid"] for r in rows),
            shortname=main.get("shortname") or isin,
            type=main.get("type") or "",
            market=market,
            board=main["primary_boardid"],
            face_unit=_rub(fields.get("FACEUNIT")) if market == "bonds" else None,
            traded=bool(main.get("is_traded")),
            regnumber=next((r.get("regnumber") for r in rows if r.get("regnumber")), None),
            maturity_date=text("MATDATE"),
            coupon_date=text("NEXTCOUPON") or text("COUPONDATE"),
            coupon_period=int(period) if period is not None else None,
            coupon_value=dec("COUPONVALUE"),
            coupon_percent=dec("COUPONPERCENT"),
            coupon_type=text("COUPONTYPE"),
            face_value=dec("FACEVALUE"),
            coupon_formula=coupon_formula,
            yield_percent=dec("YIELD") or dec("YIELDDATPREVWAPRICE"),
        )

    def _coupon_formula(self, isin: str) -> str | None:
        """Read the human-readable coupon rule from the MOEX bond card.

        ISS provides the current coupon, but the public bond card also contains
        the issue rule (for example, ``Key rate + 3.4%``). It is cached together
        with SecurityInfo, so this page is not fetched on every portfolio call.
        """
        url = f"https://www.moex.com/ru/bonds/{urllib.parse.quote(isin)}"
        request = urllib.request.Request(url, headers={"User-Agent": "invest-analytics"})
        try:
            with urllib.request.urlopen(request, timeout=self._timeout, context=self._ssl) as response:
                source = response.read().decode("utf-8", errors="replace")
        except NETWORK_ERRORS + (OSError,):
            return None
        source = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), source)
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(source))).strip()
        # Keep the rule, not the current coupon amount. The cards use both
        # Russian labels and a compact form such as "Ключевая ставка, + 3,4%".
        patterns = (
            r"(Ключевая ставка[^.;]{0,120}(?:\+|плюс)[^.;]{0,40}(?:п\.\s*п\.|%)[^.;]{0,20})",
            r"(RUONIA[^.;]{0,120}(?:\+|плюс)[^.;]{0,40}(?:п\.\s*п\.|%)[^.;]{0,20})",
            r"(Ключевая ставка[^.;]{0,120})",
            r"(RUONIA[^.;]{0,120})",
        )
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                formula = match.group(1).strip(" :,-")
                return re.sub(r"\s+", " ", formula)
        return None

    # --- internals: history ---

    def _last_known(self, info: SecurityInfo, on: date) -> Decimal:
        # Not ISSUEDATE as a lower bound: it is wrong for some securities (FXWO: 2025-04-28).
        for year in range(on.year, on.year - MAX_YEARS_BACK - 1, -1):
            dates, values = self._cache.year(info.isin, year)
            i = bisect.bisect_right(dates, min(on, date(year, 12, 31))) - 1
            if i >= 0:
                return values[i]
        raise LookupError(f"Нет цены {info.shortname} ({info.isin}) на {on:%d.%m.%Y} на Московской бирже")

    def _fetch_year(self, isin: str, year: int) -> dict[date, Decimal]:
        return self._fetch_range(isin, date(year, 1, 1), date(year, 12, 31))

    def _fetch_range(self, isin: str, start: date, end: date) -> dict[date, Decimal]:
        info = self._require(isin)
        boards = self._boards.get(isin, {})
        # day -> (rank, row); a lower rank wins. Rank = (SECID order, board rank).
        best: dict[date, tuple[tuple[int, int], dict]] = {}
        for si, secid in enumerate(info.secids):
            primary = boards.get(secid, info.board)
            for row in self._history(info.market, secid, start, end):
                board = row.get("BOARDID") or ""
                if board == primary:
                    rank = 0
                elif board.startswith("TQ") and _rub(row.get("CURRENCYID")) == "RUB":
                    rank = 1
                else:
                    continue
                if _first(row, PRICE_FIELDS) is None:
                    continue
                day = date.fromisoformat(row["TRADEDATE"])
                key = (si, rank)
                if day not in best or key < best[day][0]:
                    best[day] = (key, row)
        result: dict[date, Decimal] = {}
        for day, (_, row) in best.items():
            value = self._value(
                info,
                day,
                price=_first(row, PRICE_FIELDS),
                face=row.get("FACEVALUE"),
                face_unit=row.get("FACEUNIT"),
                accint=row.get("ACCINT"),
                currency=row.get("CURRENCYID"),
            )
            if value is not None:
                result[day] = value
        return result

    def _history(self, market: str, secid: str, start: date, end: date) -> list[dict]:
        """All history rows (all boards) of one SECID. MOEX pages them by 100 rows."""
        path = f"/history/engines/stock/markets/{market}/securities/{secid}.json"
        rows: list[dict] = []
        offset = 0
        while True:
            data = self._get(
                path,
                **{
                    "from": start.isoformat(),
                    "till": end.isoformat(),
                    "start": offset,
                    "iss.meta": "off",
                    "history.columns": HISTORY_COLUMNS,
                },
            )
            block = data["history"]
            rows.extend(dict(zip(block["columns"], r)) for r in block["data"])
            cursor = (data.get("history.cursor") or {}).get("data") or []
            if not cursor or not block["data"]:
                return rows
            index, total, size = cursor[0]
            offset = index + size
            if offset >= total:
                return rows

    def _value(self, info, day, *, price, face, face_unit, accint, currency) -> Decimal | None:
        """RUB for 1 piece.

        Bonds: the price is % of the face value in FACEUNIT. ACCINT is in the
        settlement currency of the board (CURRENCYID), not in FACEUNIT. Checked on
        RU000A105104 (face in CNY), 2026-12-04: TQCB (SUR) ACCINT 359.3482 RUB,
        TQOY (CNY) ACCINT 28.93 CNY, TQOD (USD) ACCINT 4.338 USD; 28.93 × 12.4213
        (CBR CNY) = 359.35.
        """
        if price is None:
            return None
        price = Decimal(price)
        currency = _rub(currency) or "RUB"
        if info.market != "bonds":
            return price * self._rate(info, currency, day)
        if not face:
            return None
        face_unit = _rub(face_unit) or currency
        clean = price * Decimal(face) / 100 * self._rate(info, face_unit, day)
        interest = Decimal(accint) * self._rate(info, currency, day) if accint else Decimal(0)
        return clean + interest

    def _rate(self, info: SecurityInfo, code: str, day: date) -> Decimal:
        if code == "RUB":
            return Decimal(1)
        if self._fx is None:
            raise LookupError(f"Для {info.shortname} ({info.isin}) нужен курс {code}, но курсы валют не подключены")
        if code not in Currency.__members__:
            raise LookupError(f"Нет курса валюты {code} для {info.shortname} ({info.isin})")
        return self._fx.rate(Currency(code), day)

    # --- internals: live ---

    def _live_value(self, info: SecurityInfo) -> Decimal | None:
        """Live RUB price, or None (not traded, no price yet, MOEX is not available)."""
        if not info.traded:
            return None  # a frozen or delisted security has no live price
        with self._lock:
            cached = self._live.get(info.isin)
            if cached and time.monotonic() - cached[0] < self._live_ttl:
                return cached[1]
            secid = info.secids[0]
            try:
                data = self._get(
                    f"/engines/stock/markets/{info.market}/boards/{info.board}/securities/{secid}.json",
                    **{"iss.meta": "off", "iss.only": "securities,marketdata"},
                )
            except NETWORK_ERRORS:
                return cached[1] if cached else None
            sec = _block_row(data, "securities")
            md = _block_row(data, "marketdata")
            if sec is None or md is None:
                return cached[1] if cached else None
            value = self._value(
                info,
                self._today(),
                price=_first(md, LIVE_PRICE_FIELDS),
                face=sec.get("FACEVALUE"),
                face_unit=sec.get("FACEUNIT"),
                accint=sec.get("ACCRUEDINT"),
                currency=sec.get("CURRENCYID"),
            )
            if value is None:
                return cached[1] if cached else None
            self._live[info.isin] = (time.monotonic(), value)
            return value

    # --- internals: HTTP ---

    def _get(self, path: str, **params):
        url = f"{self.BASE}{path}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": "invest-analytics"})
        for attempt in range(self.ATTEMPTS):
            try:
                with urllib.request.urlopen(req, timeout=self._timeout, context=self._ssl) as resp:
                    # parse_float=Decimal: prices stay exact (81.33, not 81.3299999...).
                    return json.loads(resp.read(), parse_float=Decimal)
            except urllib.error.HTTPError as e:
                if attempt == self.ATTEMPTS - 1 or e.code < 500:
                    raise
            except NETWORK_ERRORS:
                if attempt == self.ATTEMPTS - 1:
                    raise
            time.sleep(0.5 * 2**attempt)
        raise AssertionError("unreachable")


def _info_doc(info: SecurityInfo) -> dict:
    d = asdict(info)
    d["secids"] = list(info.secids)
    for key in ("coupon_value", "coupon_percent", "face_value", "yield_percent"):
        if d.get(key) is not None:
            d[key] = str(d[key])
    return d


def _block_row(data: dict, name: str) -> dict | None:
    block = data.get(name)
    if not block or not block.get("data"):
        return None
    return dict(zip(block["columns"], block["data"][0]))


class StaticSecurityPrices:
    """Security prices from a fixed table {isin: {date: rub}} (tests, manual prices).

    Uses the last earlier price.
    """

    def __init__(
        self,
        prices: dict[str, dict[date, Decimal | str | int]],
        infos: dict[str, SecurityInfo] | None = None,
    ):
        self._dates = {i: sorted(p) for i, p in prices.items()}
        self._prices = {i: {d: Decimal(str(v)) for d, v in p.items()} for i, p in prices.items()}
        self._infos = dict(infos or {})

    def price_rub(self, isin: str, on: date) -> Decimal:
        if isin not in self._dates:
            raise UnknownSecurity(f"Не нашли бумагу {isin}")
        dates = self._dates[isin]
        i = bisect.bisect_right(dates, on) - 1
        if i < 0:
            raise LookupError(f"Нет цены {isin} на {on:%d.%m.%Y}")
        return self._prices[isin][dates[i]]

    def info(self, isin: str) -> SecurityInfo | None:
        if isin in self._infos:
            return self._infos[isin]
        if isin in self._dates:
            return SecurityInfo(isin, (), isin, "", "shares", "", None)
        return None
