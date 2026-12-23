"""HTTP API (FastAPI). Contract: docs/api.md."""

from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Union
from urllib.error import URLError

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel, Field, model_validator

from invest.accounts import Deposit, Exchange, Expense, Income, SubAccountKind, TaxRefund, Withdrawal
from invest.costbasis import Position, build_cost_basis
from invest.dealprices import DealPriceFallback
from invest.fx import CbrKeyRateProvider, CbrRateProvider, convert
from invest.marketdata import MarketDataStore, import_json_cache
from invest.money import Currency, Money, is_fiat, is_security, normalize_asset
from invest.prices import BinancePriceProvider, MarketRates
from invest.profit import OTHER_EXPENSES, TAX_REFUND, asset_profits
from invest.returns import ReturnResult, calculate_return
from invest.securities import MoexPriceProvider
from invest.storage import AccountRow, NotFound, OperationRow, SecurityRow, Storage, StorageError

REPO_ROOT = Path(__file__).resolve().parents[3]
MOEX_DEFAULT_BASE = "http://iss.moex.com/iss"
log = logging.getLogger("invest")


def _asset(v: str) -> str:
    try:
        return normalize_asset(v)
    except ValueError:
        raise ValueError("Код актива: 2–15 латинских букв или цифр, например BTC") from None


AssetCode = Annotated[str, AfterValidator(_asset)]

# --- request models -----------------------------------------------------------


class AccountCreate(BaseModel):
    name: str
    kind: SubAccountKind


class AccountRename(BaseModel):
    name: str


class SecurityFormulaIn(BaseModel):
    formula: str | None = None


class _OpBase(BaseModel):
    date: date
    amount: Decimal = Field(gt=0)
    currency: AssetCode
    note: str = ""


class _WithFee(BaseModel):
    fee_amount: Decimal | None = Field(default=None, gt=0)
    fee_currency: AssetCode | None = None

    @model_validator(mode="after")
    def _fee_pair(self):
        if (self.fee_amount is None) != (self.fee_currency is None):
            raise ValueError("Укажите и сумму, и валюту комиссии")
        return self

    def fee(self) -> Money | None:
        return Money(self.fee_amount, self.fee_currency) if self.fee_amount is not None else None


class DepositIn(_OpBase):
    type: Literal["deposit"]
    account_id: str
    # What was paid for the whole amount (for example, securities bought at another broker).
    cost_amount: Decimal | None = Field(default=None, ge=0)
    cost_currency: Currency | None = None

    @model_validator(mode="after")
    def _cost_pair(self):
        if (self.cost_amount is None) != (self.cost_currency is None):
            raise ValueError("Укажите и сумму, и валюту цены покупки")
        return self

    def cost(self) -> Money | None:
        return Money(self.cost_amount, self.cost_currency) if self.cost_amount is not None else None


class WithdrawalIn(_OpBase, _WithFee):
    type: Literal["withdrawal"]
    account_id: str


class ExchangeIn(_OpBase, _WithFee):
    type: Literal["exchange"]
    account_id: str
    bought_amount: Decimal = Field(gt=0)
    bought_currency: AssetCode
    # Accrued interest (НКД) inside the fiat side of a bond deal; its currency is that side's.
    accrued_amount: Decimal | None = Field(default=None, gt=0)

    def accrued(self) -> Money | None:
        if self.accrued_amount is None:
            return None
        fiat = self.currency if is_fiat(self.currency) else self.bought_currency
        return Money(self.accrued_amount, fiat)


class IncomeIn(_OpBase):
    type: Literal["income"]
    account_id: str
    ref_asset: AssetCode | None = None  # the security (ISIN) that paid it: coupon, dividend


class TaxRefundIn(_OpBase):
    type: Literal["tax_refund"]
    account_id: str


class ExpenseIn(_OpBase):
    type: Literal["expense"]
    account_id: str


class TransferIn(_OpBase):
    type: Literal["transfer"]
    from_account: str
    to_account: str


OperationIn = Annotated[
    Union[DepositIn, WithdrawalIn, ExchangeIn, IncomeIn, TaxRefundIn, ExpenseIn, TransferIn], Field(discriminator="type")
]


# --- serialisation ------------------------------------------------------------


def _s(x: Decimal) -> str:
    """Analytics value: rounded to 0.01, plain string without exponent."""
    return format(x.quantize(Decimal("0.01")), "f")


def _raw(x: Decimal) -> str:
    """Quantity as is, plain string without exponent and without trailing zeros."""
    if x == x.to_integral_value():
        return format(x.quantize(Decimal(1)), "f")
    return format(x.normalize(), "f")


def _account(a: AccountRow) -> dict:
    return {"id": a.id, "name": a.name, "kind": a.kind.value}


def _operation(o: OperationRow) -> dict:
    return {
        "id": o.id,
        "account_id": o.account_id,
        "type": o.type,
        "date": o.date.isoformat(),
        "amount": _raw(o.amount),
        "currency": str(o.currency),
        "bought_amount": _raw(o.bought_amount) if o.bought_amount is not None else None,
        "bought_currency": str(o.bought_currency) if o.bought_currency else None,
        "fee_amount": _raw(o.fee_amount) if o.fee_amount is not None else None,
        "fee_currency": str(o.fee_currency) if o.fee_currency else None,
        "counterparty": o.counterparty,
        "transfer_id": o.transfer_id,
        "note": o.note,
        "cost_amount": _raw(o.cost_amount) if o.cost_amount is not None else None,
        "cost_currency": str(o.cost_currency) if o.cost_currency else None,
        "external_id": o.external_id,
        "accrued_amount": _raw(o.accrued_amount) if o.accrued_amount is not None else None,
        "accrued_currency": str(o.accrued_currency) if o.accrued_currency else None,
        "ref_asset": o.ref_asset,
    }


def _return(r: ReturnResult) -> dict:
    return {
        "start_value": _s(r.start_value.amount),
        "end_value": _s(r.end_value.amount),
        "net_flows": _s(r.net_flows.amount),
        "profit": _s(r.profit.amount),
        "rate": str(r.rate.quantize(Decimal("0.000001"))) if r.rate is not None else None,
    }


def _position(
    asset: str, quantity: Decimal, value: Decimal, lot: Position, currency: Currency, names: dict[str, str] | None = None
) -> dict:
    """Position with average purchase price (FIFO lots that are left) and unrealised profit."""
    if asset == currency:
        avg, cost = None, value  # RUB in RUB: no price, no profit
    else:
        avg = lot.avg_price(currency)
        cost = avg * quantity if avg is not None else Decimal(0)
    pnl = value - cost
    return {
        "amount": _raw(quantity),
        "currency": str(asset),
        "name": (names or {}).get(str(asset)),
        "value": _s(value),
        "avg_price": _price(avg) if avg is not None else None,
        "cost": _s(cost),
        "pnl": _s(pnl),
        "pnl_rate": str((pnl / cost).quantize(Decimal("0.000001"))) if cost > 0 else None,
    }


def _price(x: Decimal) -> str:
    """Price of 1 unit: 2 digits for usual prices, more for small ones (1 RUB = 0.0108 USD)."""
    if abs(x) >= 1:
        return format(x.quantize(Decimal("0.01")), "f")
    return format(x.quantize(Decimal("0.00000001")).normalize(), "f")


def _spread_dates(start: date, end: date, points: int) -> list[date]:
    days = (end - start).days
    if days <= 0:
        return [end]
    if days + 1 <= points:
        return [start + timedelta(days=i) for i in range(days + 1)]
    step = days / (points - 1)
    result = sorted({start + timedelta(days=round(i * step)) for i in range(points)})
    result[-1] = end
    return result


# --- app ----------------------------------------------------------------------


class PriceWarmer:
    """Background thread: keeps today's CBR rates available in the local cache.

    Runs at start and then every `interval` seconds, so API requests read warm caches
    and do not wait for cbr.ru. Security and crypto prices are loaded lazily when an
    analytics request actually needs their closing data.
    """

    def __init__(self, storage: Storage, rates: MarketRates, interval: float = 60.0):
        self._storage = storage
        self._rates = rates
        self._interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="price-warmer", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def warm_once(self) -> None:
        today = date.today()
        fiat = self._rates.fiat
        for code in getattr(fiat, "CURRENCIES", (Currency.USD, Currency.EUR)):
            fiat.rate(code, today)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.warm_once()
            except Exception as e:  # never let the thread die; the next round tries again
                log.warning("price warmer: %s", e)
            self._stop.wait(self._interval)


_market_stores: dict[str, MarketDataStore] = {}


def market_store(data_dir: Path) -> MarketDataStore:
    """The market data database of `data_dir` (one per process). Old JSON caches are moved into it."""
    path = str(Path(data_dir) / "market.db")
    if path not in _market_stores:
        store = MarketDataStore(path)
        for old in ("cbr_cache", "price_cache"):
            import_json_cache(store, Path(data_dir) / old)
        _market_stores[path] = store
    return _market_stores[path]


def create_app(
    storage: Storage | None = None,
    rates: MarketRates | None = None,
    frontend_dist: Path | None = None,
    warm_prices: bool = True,
) -> FastAPI:
    data_dir = Path(os.environ.get("INVEST_DATA_DIR", REPO_ROOT / "data"))
    storage = storage or Storage(data_dir / "invest.db")
    if rates is None:
        fiat = CbrRateProvider(store=market_store(data_dir))
        key_rate = CbrKeyRateProvider(store=market_store(data_dir))
        # MOEX over plain HTTP by default: the HTTPS certificate of iss.moex.com is from
        # "Russian Trusted Root CA", which Python does not trust (see MoexPriceProvider).
        # The data is public. INVEST_MOEX_BASE = other ISS address (for example, the https one
        # together with INVEST_MOEX_CAFILE = PEM of that root CA).
        moex = MoexPriceProvider(
            store=market_store(data_dir),
            fx=fiat,
            # Short timeout: sometimes a request stalls for ~20 s, and a retry usually answers at once.
            timeout=5.0,
            cafile=os.environ.get("INVEST_MOEX_CAFILE") or None,
            base=os.environ.get("INVEST_MOEX_BASE") or MOEX_DEFAULT_BASE,
        )
        rates = MarketRates(
            fiat=fiat,
            crypto=BinancePriceProvider(store=market_store(data_dir)),
            securities=DealPriceFallback(moex, storage.ordered_operations, lambda: storage.revision, fiat),
            key_rate=key_rate,
        )
    if frontend_dist is None:
        frontend_dist = Path(os.environ.get("INVEST_FRONTEND_DIST", REPO_ROOT / "frontend" / "dist"))

    warmer = PriceWarmer(storage, rates) if warm_prices else None

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if warmer:
            warmer.start()
        yield
        if warmer:
            warmer.stop()

    app = FastAPI(title="Invest", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)
    app.state.storage = storage
    app.state.rates = rates

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, e: NotFound):
        return JSONResponse(status_code=404, content={"detail": str(e.args[0]) if e.args else "Не найдено"})

    @app.exception_handler(URLError)
    async def _source_unavailable(_: Request, e: URLError):
        return JSONResponse(status_code=502, content={"detail": f"Не удалось получить курсы или цены: {e.reason}"})

    @app.exception_handler(TimeoutError)
    async def _source_timeout(_: Request, e: TimeoutError):
        return JSONResponse(status_code=502, content={"detail": "Источник курсов или цен не ответил вовремя. Попробуйте позже."})

    @app.exception_handler(LookupError)
    async def _no_rate(_: Request, e: LookupError):
        return JSONResponse(status_code=422, content={"detail": str(e.args[0]) if e.args else str(e)})

    def business(status: int, e: StorageError) -> HTTPException:
        return HTTPException(status_code=status, detail=str(e))

    def check_prices(on: date, *assets: str | None) -> None:
        """Fail early (422) if there is no price for a crypto asset or a security on the date."""
        for a in assets:
            if a and not is_fiat(a):
                rates.rate(a, min(on, date.today()))

    def security_names() -> dict[str, str]:
        return {sec.isin: sec.name for sec in storage.list_securities()}

    # --- accounts ---

    @app.get("/api/accounts")
    def list_accounts() -> list[dict]:
        return [_account(a) for a in storage.list_accounts()]

    @app.post("/api/accounts", status_code=201)
    def create_account(body: AccountCreate) -> dict:
        try:
            return _account(storage.create_account(body.name, body.kind))
        except StorageError as e:
            raise business(422, e)

    @app.patch("/api/accounts/{account_id}")
    def rename_account(account_id: str, body: AccountRename) -> dict:
        try:
            return _account(storage.rename_account(account_id, body.name))
        except StorageError as e:
            raise business(422, e)

    @app.delete("/api/accounts/{account_id}", status_code=204)
    def delete_account(account_id: str) -> Response:
        try:
            storage.delete_account(account_id)
        except StorageError as e:
            raise business(409, e)
        return Response(status_code=204)

    # --- operations ---

    @app.get("/api/operations")
    def list_operations(account_id: str | None = None) -> list[dict]:
        if account_id is not None:
            storage.get_account(account_id)
        return [_operation(o) for o in storage.list_operations(account_id)]

    @app.post("/api/operations", status_code=201)
    def create_operation(body: OperationIn) -> list[dict]:
        money = Money(body.amount, body.currency)
        try:
            if isinstance(body, DepositIn):
                check_prices(body.date, body.currency)
                rows = storage.add_operation(body.account_id, Deposit(body.date, money, None, body.note, body.cost()))
            elif isinstance(body, WithdrawalIn):
                check_prices(body.date, body.currency, body.fee_currency)
                rows = storage.add_withdrawal(body.account_id, body.date, money, body.note, body.fee())
            elif isinstance(body, ExchangeIn):
                check_prices(body.date, body.currency, body.bought_currency, body.fee_currency)
                bought = Money(body.bought_amount, body.bought_currency)
                rows = storage.add_operation(
                    body.account_id, Exchange(body.date, money, bought, body.note, body.fee(), body.accrued())
                )
            elif isinstance(body, IncomeIn):
                check_prices(body.date, body.currency)
                rows = storage.add_operation(body.account_id, Income(body.date, money, body.note, body.ref_asset))
            elif isinstance(body, TaxRefundIn):
                # Fiat only: the domain rejects crypto, so no price check.
                rows = storage.add_tax_refund(body.account_id, body.date, money, body.note)
            elif isinstance(body, ExpenseIn):
                check_prices(body.date, body.currency)
                rows = storage.add_expense(body.account_id, body.date, money, body.note)
            else:
                check_prices(body.date, body.currency)
                rows = storage.add_transfer(body.from_account, body.to_account, body.date, money, body.note)
        except StorageError as e:
            raise business(422, e)
        return [_operation(o) for o in rows]

    @app.put("/api/operations/{op_id}")
    def update_operation(op_id: int, body: OperationIn) -> list[dict]:
        money = Money(body.amount, body.currency)
        try:
            if isinstance(body, TransferIn):
                check_prices(body.date, body.currency)
                rows = storage.update_transfer(op_id, body.from_account, body.to_account, body.date, money, body.note)
            else:
                if isinstance(body, DepositIn):
                    check_prices(body.date, body.currency)
                    op = Deposit(body.date, money, None, body.note, body.cost())
                elif isinstance(body, WithdrawalIn):
                    check_prices(body.date, body.currency, body.fee_currency)
                    op = Withdrawal(body.date, money, None, body.note, body.fee())
                elif isinstance(body, ExchangeIn):
                    check_prices(body.date, body.currency, body.bought_currency, body.fee_currency)
                    op = Exchange(
                        body.date, money, Money(body.bought_amount, body.bought_currency), body.note, body.fee(), body.accrued()
                    )
                elif isinstance(body, IncomeIn):
                    check_prices(body.date, body.currency)
                    op = Income(body.date, money, body.note, body.ref_asset)
                elif isinstance(body, ExpenseIn):
                    check_prices(body.date, body.currency)
                    op = Expense(body.date, money, body.note)
                else:
                    op = TaxRefund(body.date, money, body.note)
                rows = storage.update_operation(op_id, body.account_id, op)
        except StorageError as e:
            raise business(422, e)
        return [_operation(o) for o in rows]

    @app.delete("/api/operations/{op_id}", status_code=204)
    def delete_operation(op_id: int) -> Response:
        try:
            storage.delete_operation(op_id)
        except StorageError as e:
            raise business(409, e)
        return Response(status_code=204)

    # --- analytics ---

    @app.get("/api/summary")
    def summary(currency: Currency = Currency.RUB, on: date | None = None) -> dict:
        on = on or date.today()
        portfolio = storage.load_portfolio()
        cb = build_cost_basis(storage.ordered_operations(), on, rates)
        names = security_names()
        accounts = []
        total = Money.zero(currency)
        # (asset, account id) -> (quantity, value). Money (fiat) stays per account: cash in hand and
        # a margin debt at the broker are different money. Securities and crypto are summed over accounts.
        by_asset: dict[tuple[str, str | None], tuple[Decimal, Decimal]] = {}
        for sub in portfolio.sub_accounts:
            holdings = []
            value = Money.zero(currency)
            for m in sub.holdings(on):
                v = convert(m, currency, on, rates).amount
                value += Money(v, currency)
                holdings.append(_position(m.currency, m.amount, v, cb.position(sub.id, m.currency), currency, names))
                key = (m.currency, sub.id if is_fiat(m.currency) else None)
                q, tv = by_asset.get(key, (Decimal(0), Decimal(0)))
                by_asset[key] = (q + m.amount, tv + v)
            total += value
            accounts.append(
                {"id": sub.id, "name": sub.name, "kind": sub.kind.value, "value": _s(value.amount), "holdings": holdings}
            )
        account_names = {s_.id: s_.name for s_ in portfolio.sub_accounts}
        positions = [
            {
                **_position(asset, q, v, cb.position(acc, asset) if acc else cb.total(asset), currency, names),
                "account_id": acc,
                "account_name": account_names[acc] if acc else None,
            }
            for (asset, acc), (q, v) in sorted(by_asset.items(), key=lambda kv: -kv[1][1])
        ]
        return {
            "currency": currency.value,
            "on": on.isoformat(),
            "total": _s(total.amount),
            "accounts": accounts,
            "positions": positions,
        }

    @app.get("/api/returns")
    def returns(currency: Currency, start: date, end: date) -> dict:
        if end < start:
            raise HTTPException(422, "Дата окончания должна быть не раньше даты начала")
        portfolio = storage.load_portfolio()
        # The period includes the start day: the start value is at the end of the day
        # before, so deposits made on `start` are flows (not a part of the start value).
        before = start - timedelta(days=1)

        def all_currencies(source) -> dict:
            by_cur = {c.value: _return(calculate_return(source, before, end, c, rates)) for c in Currency}
            return {**by_cur[currency.value], "by_currency": by_cur}

        return {
            "currency": currency.value,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "portfolio": all_currencies(portfolio),
            "accounts": [
                {"id": s.id, "name": s.name, "kind": s.kind.value, **all_currencies(s)} for s in portfolio.sub_accounts
            ],
        }

    @app.get("/api/profit")
    def profit(currency: Currency = Currency.RUB, on: date | None = None) -> dict:
        """Profit by asset over the whole time of holding (see invest.profit)."""
        on = on or date.today()
        holdings: dict[str, Decimal] = {}
        for sub in storage.load_portfolio().sub_accounts:
            for m in sub.holdings(on):
                holdings[m.currency] = holdings.get(m.currency, Decimal(0)) + m.amount
        items = asset_profits(storage.ordered_operations(), holdings, currency, rates, on)
        known = {sec.isin: sec for sec in storage.list_securities()}

        def row(x) -> dict:
            sec = known.get(x.asset)
            special = {TAX_REFUND: ("Возвраты налога", "tax_refund"), OTHER_EXPENSES: ("Прочие расходы", "expense")}
            if x.asset in special:
                name, kind = special[x.asset]
                status = kind
            else:
                name, kind = (sec.name, sec.kind) if sec else (None, None)
                status = "open" if x.is_open else "closed"
            return {
                "asset": x.asset,
                "name": name,
                "kind": kind,
                "status": status,
                "quantity": _raw(x.quantity),
                "first_date": x.first_date.isoformat() if x.first_date else None,
                "last_date": x.last_date.isoformat() if x.last_date else None,
                "accounts": sorted(x.accounts),
                "invested": _s(x.invested),
                "proceeds": _s(x.proceeds),
                "payments": _s(x.payments),
                "accrued_paid": _s(x.accrued_paid),
                "accrued_received": _s(x.accrued_received),
                "payments_net": _s(x.payments_net),
                "fees": _s(x.fees),
                "expenses": _s(x.expenses),
                "value": _s(x.value),
                "price_result": _s(x.price_result),
                "result": _s(x.result),
                "rate": str(x.rate.quantize(Decimal("0.000001"))) if x.rate is not None else None,
            }

        fields = ("invested", "proceeds", "payments", "payments_net", "fees", "expenses", "value", "price_result", "result")
        totals = {f: _s(sum((getattr(x, f) for x in items), Decimal(0))) for f in fields}
        return {"currency": currency.value, "on": on.isoformat(), "assets": [row(x) for x in items], "totals": totals}

    @app.get("/api/history")
    def history(currency: Currency, start: date, end: date, points: int = Query(60, ge=2, le=500)) -> list[dict]:
        if end < start:
            raise HTTPException(422, "Дата окончания должна быть не раньше даты начала")
        portfolio = storage.load_portfolio()
        result = []
        for d in _spread_dates(start, end, points):
            values = {s.id: s.value(d, currency, rates).amount for s in portfolio.sub_accounts}
            result.append(
                {
                    "date": d.isoformat(),
                    "total": _s(sum(values.values(), Decimal(0))),
                    "accounts": {k: _s(v) for k, v in values.items()},
                }
            )
        return result

    # --- prices ---

    @app.get("/api/prices")
    def prices(currency: Currency = Currency.RUB) -> dict:
        today = date.today()
        quantities: dict[str, Decimal] = {}
        for sub in storage.load_portfolio().sub_accounts:
            for m in sub.holdings(today):
                if not is_fiat(m.currency) and not is_security(m.currency):  # crypto only
                    quantities[m.currency] = quantities.get(m.currency, Decimal(0)) + m.amount
        usd_rate = convert(Money(1, Currency.USD), currency, today, rates.fiat).amount
        cb = build_cost_basis(storage.ordered_operations(), today, rates)
        assets = []
        for asset in sorted(quantities):
            close_usd = rates.crypto.price_usd(asset, today)
            previous_close = rates.crypto.price_usd(asset, today - timedelta(days=1))
            price = close_usd * usd_rate
            change_24h = (close_usd / previous_close - 1) if previous_close else None
            assets.append(
                {
                    "asset": asset,
                    "price": _s(price),
                    "price_usd": _raw(close_usd),
                    "change_24h": str(change_24h.quantize(Decimal("0.0001"))) if change_24h is not None else None,
                    **{
                        k: v
                        for k, v in _position(asset, quantities[asset], price * quantities[asset], cb.total(asset), currency).items()
                        if k in ("avg_price", "pnl", "pnl_rate")
                    },
                    "quantity": _raw(quantities[asset]),
                    "value": _s(price * quantities[asset]),
                }
            )
        updated = datetime.now(timezone.utc)
        return {"currency": currency.value, "updated_at": updated.isoformat(), "assets": assets}

    @app.get("/api/prices/check")
    def check_price(asset: str) -> dict:
        try:
            code = normalize_asset(asset)
        except ValueError:
            return {"asset": asset.strip().upper(), "ok": False, "price_usd": None}
        if is_fiat(code):
            return {"asset": str(code), "ok": True, "price_usd": None}
        if is_security(code):
            return {"asset": code, "ok": False, "price_usd": None}  # see /api/securities/check
        price = rates.crypto.check(code)
        return {"asset": code, "ok": price is not None, "price_usd": _raw(price) if price is not None else None}

    # --- securities ---

    @app.get("/api/securities")
    def list_securities() -> list[dict]:
        return [{"isin": sec.isin, "name": sec.name, "kind": sec.kind} for sec in storage.list_securities()]

    @app.get("/api/securities/{isin}/details")
    def security_details(isin: str) -> dict:
        """Terms of a security used by the expandable bond row."""
        code = isin.strip().upper()
        info_fn = getattr(rates.securities, "info", None)
        if not is_security(code) or info_fn is None:
            return {"isin": code, "available": False}
        try:
            info = info_fn(code)
        except (LookupError, URLError, TimeoutError, ConnectionError):
            info = None
        if info is None or info.market != "bonds":
            return {"isin": code, "available": False}
        accrued_fn = getattr(rates.securities, "current_accrued_rub", None)
        # DealPriceFallback delegates metadata but not optional market fields.
        if accrued_fn is None:
            accrued_fn = getattr(getattr(rates.securities, "primary", None), "current_accrued_rub", None)
        try:
            current_nkd = accrued_fn(code) if accrued_fn is not None else None
        except (LookupError, URLError, TimeoutError, ConnectionError):
            current_nkd = None
        key_rate_percent = None
        key_rate_provider = getattr(rates, "key_rate", None)
        if key_rate_provider is not None:
            try:
                key_rate_percent = str(key_rate_provider.rate(date.today()))
            except (LookupError, URLError, TimeoutError, ConnectionError):
                pass
        stored = next((sec.coupon_formula_fallback for sec in storage.list_securities() if sec.isin == code), None)
        return {
            "isin": code,
            "available": True,
            "maturity_date": info.maturity_date,
            "coupon_date": info.coupon_date,
            "coupon_period": info.coupon_period,
            "coupon_value": str(info.coupon_value) if info.coupon_value is not None else None,
            "coupon_percent": str(info.coupon_percent) if info.coupon_percent is not None else None,
            "coupon_type": info.coupon_type,
            "face_value": str(info.face_value) if info.face_value is not None else None,
            "face_unit": info.face_unit,
            "coupon_formula": stored or info.coupon_formula,
            "coupon_formula_auto": info.coupon_formula,
            "coupon_formula_manual": stored is not None,
            "yield_percent": str(info.yield_percent) if info.yield_percent is not None else None,
            "key_rate_percent": key_rate_percent,
            "current_nkd": str(current_nkd) if current_nkd is not None else None,
        }

    @app.patch("/api/securities/{isin}/formula")
    def update_security_formula(isin: str, body: SecurityFormulaIn) -> dict:
        code = isin.strip().upper()
        if not is_security(code):
            raise HTTPException(422, "Некорректный ISIN")
        formula = body.formula.strip() if body.formula and body.formula.strip() else None
        try:
            storage.set_security_formula(code, formula)
        except NotFound as e:
            raise HTTPException(404, str(e)) from e
        return {"isin": code, "formula": formula, "manual": formula is not None}

    @app.get("/api/securities/check")
    def check_security(isin: str) -> dict:
        code = isin.strip().upper()
        if not is_security(code):
            return {"isin": code, "ok": False, "name": None, "price": None}
        known = security_names().get(code)
        info = getattr(rates.securities, "info", None)
        name = known
        if name is None and info is not None:
            try:
                found = info(code)
            except (LookupError, URLError):
                found = None
            name = found.shortname if found is not None else None
        try:
            price = rates.rate(code, date.today())
        except (LookupError, URLError):
            price = None
        return {"isin": code, "ok": price is not None, "name": name, "price": _s(price) if price is not None else None}

    @app.post("/api/import/alfa")
    async def import_alfa(request: Request, account_id: str) -> dict:
        """Import an Alfa-Investments broker report (XML, the request body) into a brokerage account."""
        acc = storage.get_account(account_id)
        if acc.kind != SubAccountKind.BROKERAGE:
            raise HTTPException(422, "Отчёт брокера можно загрузить только в брокерский счёт")
        from invest.importers.alfa import parse_alfa_report
        data = await request.body()
        if not data:
            raise HTTPException(422, "Пустой файл")
        try:
            result = parse_alfa_report(data)
        except ValueError as e:
            raise HTTPException(422, f"Не удалось прочитать отчёт: {e}") from e
        # Coupons name the issue by its registration number. Ask MOEX (cached) for the reg. numbers
        # of the securities in the report and parse again, so each coupon finds its ISIN exactly.
        # Without MOEX the parser still matches by the issuer name.
        regnumbers: dict[str, str] = {}
        info = getattr(rates.securities, "info", None)
        if info is not None and result.coupon_regnumbers:
            for sec in result.securities:
                try:
                    found = info(sec.isin)
                except (LookupError, URLError, TimeoutError, ConnectionError):
                    continue
                if found is not None and found.regnumber:
                    regnumbers[found.regnumber] = sec.isin
            if regnumbers:
                result = parse_alfa_report(data, regnumbers=regnumbers)
        try:
            storage.save_securities([SecurityRow(s_.isin, s_.name, s_.kind) for s_ in result.securities])
            stats = storage.import_operations(account_id, [(i.external_id, i.op) for i in result.operations])
        except StorageError as e:
            raise business(422, e)
        # Reconciliation: positions after the import vs the end positions in the report.
        account = storage.load_portfolio()[account_id]
        end = result.period[1] if result.period else date.today()
        actual = account.balances(max(end, date.today()))
        mismatches = [
            {"asset": a, "expected": _raw(result.expected.get(a, Decimal(0))), "actual": _raw(actual.get(a, Decimal(0)))}
            for a in sorted(set(result.expected) | set(actual), key=str)
            if result.expected.get(a, Decimal(0)) != actual.get(a, Decimal(0))
        ]
        return {
            "added": stats.added,
            "skipped": stats.skipped,
            "enriched": stats.enriched,
            "securities": len(result.securities),
            "period": [d.isoformat() for d in result.period] if result.period else None,
            "warnings": result.warnings,
            "mismatches": mismatches,
        }

    # --- CBR exchange rates ---

    def cbr() -> CbrRateProvider:
        fiat = rates.fiat
        if not isinstance(fiat, CbrRateProvider) and not hasattr(fiat, "records"):
            raise HTTPException(501, "Курсы ЦБ недоступны: источник курсов не ЦБ")
        return fiat  # type: ignore[return-value]

    @app.post("/api/marketdata/refresh")
    def refresh_market_data(
        source: Literal["cbr", "binance", "moex"] | None = None,
        symbol: str | None = None,
        start: date | None = None,
        end: date | None = None,
        year: int | None = None,
    ) -> dict:
        """Force-reload market data for a selected range.

        Without source/symbol, refreshes all currencies and all non-fiat assets
        known in the portfolio.
        """
        today = date.today()
        if start is None or end is None:
            target_year = year or today.year
            start, end = date(target_year, 1, 1), date(target_year, 12, 31)
        if end < start or start.year < 1990 or end > today:
            raise HTTPException(422, "Некорректный диапазон обновления")
        if (source is None) != (symbol is None):
            raise HTTPException(422, "source и symbol нужно указывать вместе")

        targets: list[tuple[str, str, object]] = []
        if source is not None and symbol is not None:
            code = symbol.strip().upper()
            if source == "cbr":
                provider = cbr()
                if code not in provider.CURRENCIES:
                    raise HTTPException(422, f"Нет данных ЦБ для валюты: {code}")
            elif source == "binance":
                try:
                    code = normalize_asset(code)
                except ValueError as e:
                    raise HTTPException(422, str(e)) from e
                if is_fiat(code):
                    raise HTTPException(422, "Для валюты используйте source=cbr")
                provider = rates.crypto
            else:
                if not is_security(code):
                    raise HTTPException(422, f"Некорректный ISIN: {code}")
                provider = getattr(rates.securities, "primary", rates.securities)
            targets.append((source, code, provider))
        else:
            targets.extend(("cbr", code, cbr()) for code in cbr().CURRENCIES)
            assets = {
                asset
                for account in storage.load_portfolio().sub_accounts
                for asset in account.assets()
                if not is_fiat(asset)
            }
            security_provider = getattr(rates.securities, "primary", rates.securities)
            targets.extend(("moex", asset, security_provider) for asset in sorted(assets) if is_security(asset))
            targets.extend(("binance", asset, rates.crypto) for asset in sorted(assets) if not is_security(asset))

        def refresh_one(item: tuple[str, str, object]) -> dict:
            source_name, code, provider = item
            refresh = getattr(provider, "refresh_range", None)
            if refresh is None:
                raise HTTPException(501, f"Принудительное обновление источника {source_name} недоступно")
            return {"source": source_name, "symbol": code, "points": refresh(code, start, end)}

        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="market-refresh") as pool:
            items = list(pool.map(refresh_one, targets))
        return {"start": start.isoformat(), "end": end.isoformat(), "items": items, "forced": True}

    def _rate4(x: Decimal) -> str:
        return format(x.quantize(Decimal("0.0001")), "f")

    @app.get("/api/rates/cbr/latest")
    def cbr_latest() -> dict:
        provider = cbr()
        today = date.today()
        result = []
        for code, (_, name, nominal) in provider.CURRENCIES.items():
            cur = provider.record_on(code, today)
            if cur is None:
                continue
            prev = provider.previous_record(code, cur[0])
            rate = cur[1] * nominal
            prev_rate = prev[1] * nominal if prev else None
            change = rate - prev_rate if prev_rate is not None else None
            result.append(
                {
                    "code": code,
                    "name": name,
                    "nominal": nominal,
                    "rate": _rate4(rate),
                    "date": cur[0].isoformat(),
                    "prev_rate": _rate4(prev_rate) if prev_rate is not None else None,
                    "change": _rate4(change) if change is not None else None,
                    "change_rate": str((change / prev_rate).quantize(Decimal("0.000001"))) if change is not None and prev_rate else None,
                }
            )
        return {"today": today.isoformat(), "rates": result}

    @app.get("/api/rates/cbr/history")
    def cbr_history(start: date, end: date, codes: str | None = None) -> dict:
        provider = cbr()
        if end < start:
            raise HTTPException(422, "Дата окончания должна быть не раньше даты начала")
        if (end - start).days > 3660:
            raise HTTPException(422, "Период не может быть больше 10 лет")
        wanted = [c.strip().upper() for c in codes.split(",") if c.strip()] if codes else list(provider.CURRENCIES)
        unknown = [c for c in wanted if c not in provider.CURRENCIES]
        if unknown:
            raise HTTPException(422, f"Нет данных ЦБ для валюты: {', '.join(unknown)}")

        nominal = {c: provider.CURRENCIES[c][2] for c in wanted}
        current: dict[str, Decimal] = {}
        for c in wanted:
            rec = provider.record_on(c, start)
            if rec is not None:
                current[c] = rec[1]
        changes: dict[date, dict[str, Decimal]] = {}
        for c in wanted:
            for d, v in provider.records(c, start, end):
                changes.setdefault(d, {})[c] = v

        def point(d: date) -> dict:
            return {"date": d.isoformat(), "rates": {c: _rate4(v * nominal[c]) for c, v in current.items()}}

        points = [point(start)]
        for d in sorted(changes):
            current.update(changes[d])
            points.append(point(d))
        return {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "currencies": [{"code": c, "name": provider.CURRENCIES[c][1], "nominal": nominal[c]} for c in wanted],
            "points": points,
        }

    @app.get("/api/meta")
    def meta() -> dict:
        first = storage.first_operation_date()
        return {"first_operation_date": first.isoformat() if first else None, "today": date.today().isoformat()}

    # --- frontend ---

    @app.middleware("http")
    async def _no_cache_html(request: Request, call_next):
        # index.html must always be fresh: after a new build it points to new asset files.
        # Files in /assets have a hash in the name, so the browser may cache them.
        response = await call_next(request)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    if frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
    else:

        @app.get("/")
        def no_frontend() -> dict:
            return {"detail": "Frontend is not built. Run: cd frontend && npm install && npm run build"}

    return app
