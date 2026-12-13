"""Parser of the Alfa-Investments broker report (XML, namespace "MyBroker").

Sections of the report (local tag names):
- Positions: positions at the end of the period (real_rest, forward_rest).
- Trades: deals (Tablix2/Details) and deals that settle after the period end
  (Tablix3/Details2).
- Trades2: money moves by settlement date: deal settlements, accrued interest,
  fees, transfers, coupons, redemptions.
- Trades3: moves of securities that are not deals (transfers, cancellation of an issue).

Rules:
- The date of an operation is the settlement date. Inside a day, operations are
  ordered by time: the deal time for deals, the row time for money rows.
- Money rows are the truth for cash. The deal table gives quantities and checks.
- A deal is an Exchange. The price part and the accrued interest go together;
  the commission is the fee.
- Repo is not a deal: the broker covers a negative cash balance with the client's
  securities overnight. A pair gives an Expense equal to its cost, nothing else.
- Coupon = Income. Bond redemption = Exchange (pieces -> RUB).
- Transfer of securities in without a change of owner = Deposit with an optional cost.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation

from invest.accounts.ledger import (
    Deposit,
    Exchange,
    Expense,
    Income,
    Operation,
    TaxRefund,
    Withdrawal,
)
from invest.money import Money, is_security, normalize_asset

REPO_NOTE = "Перенос маржинальной позиции (репо)"


@dataclass(frozen=True)
class ImportedOperation:
    """An operation with a stable id. The same report row always gets the same id."""

    external_id: str
    op: Operation


@dataclass(frozen=True)
class SecurityRef:
    isin: str
    name: str
    kind: str  # "bond" | "fund" | "share" | "other"


@dataclass
class ImportResult:
    account: str
    # The XML has no period header: this is the range of dates found in the rows.
    period: tuple[date, date] | None
    operations: list[ImportedOperation] = field(default_factory=list)
    securities: list[SecurityRef] = field(default_factory=list)
    # Planned positions at the end of the report (forward_rest), zero rows omitted.
    expected: dict[str, Decimal] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    # Registration numbers of bond issues seen in coupon and redemption rows.
    # The caller can map them to ISINs (for example, from MOEX) and pass `regnumbers`.
    coupon_regnumbers: set[str] = field(default_factory=set)


# --- XML helpers -----------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _iter(el: ET.Element, name: str):
    return (e for e in el.iter() if _local(e.tag) == name)


def _child(el: ET.Element | None, name: str) -> ET.Element | None:
    if el is None:
        return None
    return next((c for c in el if _local(c.tag) == name), None)


def _attrs(el: ET.Element) -> dict[str, str]:
    """Attributes without trailing digits: "trade_no1" -> "trade_no" (Details2 uses such names)."""
    return {re.sub(r"\d+$", "", k): v for k, v in el.attrib.items()}


def _parts(value: str | None) -> list[str]:
    """Values of a multi-value attribute: "12.08.2024/\\r\\n12.08.2024" -> ["12.08.2024", "12.08.2024"]."""
    result = []
    for part in re.split(r"[\r\n]+", value or ""):
        part = part.strip().strip("/").strip()
        if part:
            result.append(part)
    return result


def _first(value: str | None) -> str:
    parts = _parts(value)
    return parts[0] if parts else ""


def _text(value: str | None) -> str:
    """One line with single spaces."""
    return " ".join((value or "").split())


def _clean(d: Decimal) -> Decimal:
    """Drop trailing zeros: 2572.5600000000 -> 2572.56, 400000.0000 -> 400000."""
    if d == d.to_integral_value():
        return d.quantize(Decimal(1))
    return d.normalize()


def _dec(value: str | None) -> Decimal:
    value = (value or "").strip().replace(" ", "").replace(",", ".")
    if not value:
        return Decimal(0)
    try:
        return _clean(Decimal(value))
    except InvalidOperation:
        raise ValueError(f"Bad number: {value!r}") from None


def _date(value: str | None) -> date | None:
    v = _first(value)
    if not v:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}", v):
        return date.fromisoformat(v[:10])
    try:
        return datetime.strptime(v[:10], "%d.%m.%Y").date()
    except ValueError:
        return None


def _datetime(value: str | None) -> datetime | None:
    v = _first(value)
    if not v:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}", v):
        try:
            return datetime.fromisoformat(v)
        except ValueError:
            return None
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M"):
        try:
            return datetime.strptime(v, fmt)
        except ValueError:
            continue
    return None


def _sign(d: Decimal) -> int:
    return (d > 0) - (d < 0)


def _norm(s: str) -> str:
    """Name for matching: lower case, only letters and digits."""
    return re.sub(r"[^0-9a-zа-я]", "", s.lower().replace("ё", "е"))


def _d(day: date) -> str:
    return f"{day:%d.%m.%Y}"


# --- Internal rows -----------------------------------------------------------


@dataclass
class _Cash:
    """One currency of one money row of Trades2."""

    day: date
    when: datetime
    oper_type: str
    comment: str
    currency: str
    amount: Decimal
    external_id: str = ""
    used: bool = False

    def describe(self) -> str:
        return f"{_d(self.day)} «{self.oper_type}» «{self.comment}» {self.amount} {self.currency}"


@dataclass
class _Trade:
    no: str
    numbers: tuple[str, ...]
    when: datetime
    settle: date
    isin: str
    name: str
    qty: Decimal
    summ: Decimal  # deal amount in the settlement currency, accrued interest included
    nkd: Decimal
    fee: Decimal
    currency: str
    comment: str
    repo_no: str
    pending: bool  # settles after the end of the report (Tablix3/Details2)
    has_nkd: bool  # the row has a summ_nkd attribute (a bond)
    cash: list[_Cash] = field(default_factory=list)  # settlement and accrued interest rows
    fees: list[_Cash] = field(default_factory=list)  # commission rows

    def describe(self) -> str:
        return f"сделка {self.no} ({_d(self.settle)}, {self.name}, {self.qty} шт.)"


@dataclass
class _Move:
    """A row of Trades3 (securities move that is not a deal)."""

    day: date
    when: datetime
    isin: str
    name: str
    qty: Decimal
    comment: str


_DEAL_ROW_RE = re.compile(r"^(Расчеты|Комиссия)\s+по\s+сделке\s+(\S+)", re.IGNORECASE)
_REPO_RE = re.compile(r"репо\s*ч\.?\s*([12])", re.IGNORECASE)
_NKD_COMMENT_RE = re.compile(r"^(?:(репо\s*ч\.?\s*[12])\s*)?[cс]\s+(.*)$", re.IGNORECASE)
_FUND_RE = re.compile(r"(?<![A-Za-zА-Яа-я])(БПИФ|ОПИФ|ИПИФ|ЗПИФ|ПИФ|ETF)(?![A-Za-zА-Яа-я])", re.IGNORECASE)
_BOND_RE = re.compile(r"(?<![A-Za-zА-Яа-я])(ОФЗ|БО)(?![A-Za-zА-Яа-я])|\d{3}[РP]-|облигац", re.IGNORECASE)
_LEGAL_FORMS = {"облигации", "пао", "ооо", "ао", "оао", "зао", "нко", "мфк", "биржевые", "серии", "серия"}
_REGNO_RE = re.compile(r"погашени[еяи]\s+(?:купона|номинала)\s+([0-9A-ZА-Я][0-9A-ZА-Я-]*)", re.IGNORECASE)
_RECORD_DATE_RE = re.compile(r"д\.\s*ф\.\s*(\d{2}\.\d{2}\.\d{2,4})", re.IGNORECASE)
_OFZ_REGNO_RE = re.compile(r"^(\d{5})RMFS$", re.IGNORECASE)


def _repo_leg(comment: str) -> int | None:
    m = _REPO_RE.search(comment or "")
    return int(m.group(1)) if m else None


def _kind(active_type: str, name: str, has_nkd: bool = False) -> str:
    t = active_type.lower()
    if t.startswith("облигац"):
        return "bond"
    if t.startswith("акци"):
        return "share"
    if _FUND_RE.search(name) or t.startswith("па"):
        return "fund"
    if has_nkd or _BOND_RE.search(name):
        return "bond"
    return "other"


def _issuer_tokens(comment: str) -> list[str]:
    """Issuer words from a money comment: '... (облигации ПАО "Группа ЛСР") ...' -> ['группа', 'лср']."""
    start, end = comment.find("("), comment.rfind(")")
    text = comment[start + 1 : end] if 0 <= start < end else comment
    words = [_norm(w) for w in re.split(r"[\s\"«»'.,]+", text)]
    return [w for w in words if len(w) >= 2 and w not in _LEGAL_FORMS]


def _regno(comment: str) -> str | None:
    """Registration number of the issue: 'погашение купона 4B02-01-55038-E-002P (...)' -> '4B02-01-55038-E-002P'."""
    m = _REGNO_RE.search(comment)
    return m.group(1).upper() if m else None


def _record_date(comment: str) -> date | None:
    """Record date: '... д.ф.20.02.26' -> 2026-02-20."""
    m = _RECORD_DATE_RE.search(comment)
    if not m:
        return None
    value = m.group(1)
    try:
        return datetime.strptime(value, "%d.%m.%y" if len(value) == 8 else "%d.%m.%Y").date()
    except ValueError:
        return None


def _name_score(tokens: list[str], name: str) -> int:
    target = _norm(name)
    return sum(1 for t in tokens if t in target)


def _security_moves(op: Operation) -> list[Money]:
    """Signed changes of securities made by an operation."""
    if isinstance(op, Exchange):
        moves = [-op.sold, op.bought]
    elif isinstance(op, Deposit):
        moves = [op.amount]
    elif isinstance(op, Withdrawal):
        moves = [-op.amount]
    else:
        return []
    return [m for m in moves if is_security(m.currency)]


# --- Parser ------------------------------------------------------------------


class _Parser:
    def __init__(
        self, data: bytes, cost_overrides: dict[str, Money] | None, regnumbers: dict[str, str] | None = None
    ):
        self.root = ET.fromstring(data)
        self.cost_overrides = dict(cost_overrides or {})
        self.regnumbers = {k.strip().upper(): v.strip().upper() for k, v in (regnumbers or {}).items()}
        self.coupon_regnumbers: set[str] = set()
        # Income ops (coupons, dividends, amortization) whose security is to be found: id -> cash row.
        self.incomes: dict[str, _Cash] = {}
        self.warnings: list[str] = []
        self.account = ""
        self.securities: dict[str, SecurityRef] = {}
        self.expected: dict[str, Decimal] = defaultdict(Decimal)
        self.trades: list[_Trade] = []
        self.cash: list[_Cash] = []
        self.moves: list[_Move] = []
        self.out: list[tuple[date, datetime, int, ImportedOperation]] = []

    def warn(self, text: str) -> None:
        self.warnings.append(text)

    def section(self, name: str) -> ET.Element | None:
        return _child(self.root, name)

    def emit(self, external_id: str, op: Operation, when: datetime) -> None:
        self.out.append((op.date, when, len(self.out), ImportedOperation(external_id, op)))

    def add_security(self, isin: str, name: str, kind: str) -> None:
        if isin and is_security(isin) and isin not in self.securities:
            self.securities[isin] = SecurityRef(isin, name, kind)

    # --- reading -------------------------------------------------------------

    def read_positions(self) -> None:
        sec = self.section("Positions")
        if sec is None:
            self.warn("В отчёте нет раздела позиций (Positions).")
            return
        for el in _iter(sec, "Details"):
            a = _attrs(el)
            self.account = self.account or a.get("acc_code", "")
            active_type = a.get("active_type", "")
            name = _text(a.get("active_name"))
            isin = (a.get("ISIN") or "").strip()
            forward = _dec(a.get("forward_rest"))
            if isin:
                if not is_security(isin):
                    self.warn(f"Позиция «{name}»: неверный ISIN {isin!r}, пропущена.")
                    continue
                asset = isin
                self.add_security(isin, name, _kind(active_type, name))
            else:
                try:
                    asset = normalize_asset(name)
                except ValueError:
                    self.warn(f"Позиция «{name}» ({active_type}) без ISIN не распознана.")
                    continue
            self.expected[asset] += forward

    def read_trades(self) -> None:
        sec = self.section("Trades")
        if sec is None:
            return
        for tag, pending in (("Details", False), ("Details2", True)):
            for el in _iter(sec, tag):
                a = _attrs(el)
                numbers = tuple(_parts(a.get("trade_no")))
                settle = _date(a.get("save_settlement_date"))
                if not numbers or settle is None:
                    self.warn(f"Сделка без номера или даты расчётов пропущена: {a.get('trade_no')!r}.")
                    continue
                when = _datetime(a.get("db_time")) or datetime.combine(settle, time())
                self.account = self.account or a.get("acc_code", "")
                isin = (a.get("isin_reg") or "").strip()
                name = _text(a.get("p_name"))
                trade = _Trade(
                    no=numbers[0],
                    numbers=numbers,
                    when=when,
                    settle=settle,
                    isin=isin,
                    name=name,
                    qty=_dec(a.get("qty")),
                    summ=_dec(a.get("summ_trade")),
                    nkd=_dec(a.get("summ_nkd")),
                    fee=_dec(a.get("bank_tax")),
                    currency=(a.get("curr_calc") or "RUB").strip() or "RUB",
                    comment=_text(a.get("comment")),
                    repo_no=_first(a.get("repo_no")),
                    pending=pending,
                    has_nkd="summ_nkd" in a,
                )
                self.trades.append(trade)
                self.add_security(isin, name, _kind("", name, trade.has_nkd))

    def read_cash(self) -> None:
        sec = self.section("Trades2")
        if sec is None:
            return
        seen: dict[tuple, int] = defaultdict(int)
        rows: list[_Cash] = []
        for sd in _iter(sec, "settlement_date"):
            day = _date(sd.get("settlement_date"))
            if day is None:
                continue
            for rn in _iter(sd, "rn"):
                ot = _child(rn, "oper_type")
                cm = _child(ot, "comment")
                if ot is None or cm is None:
                    continue
                when = _datetime(rn.get("last_update")) or datetime.combine(day, time())
                oper_type = _text(ot.get("oper_type"))
                comment = _text(cm.get("comment"))
                for p in _iter(cm, "p_code"):
                    currency = (p.get("p_code") or "").strip()
                    amount = _dec(p.get("volume"))
                    if not currency or amount == 0:
                        continue
                    rows.append(_Cash(day, when, oper_type, comment, currency, amount))
        # Rows of a day keep the report order (it is by time). Identical rows get an index.
        rows.sort(key=lambda r: (r.day, r.when))
        for r in rows:
            key = (r.day, r.oper_type, r.comment, f"{r.amount:f}", r.currency)
            n = seen[key]
            seen[key] += 1
            digest = hashlib.sha1("|".join(key[1:]).encode()).hexdigest()[:12]
            r.external_id = f"alfa:{self.account}:cash:{r.day.isoformat()}:{digest}:{n}"
        self.cash = rows

    def read_moves(self) -> None:
        sec = self.section("Trades3")
        if sec is None:
            return
        for el in _iter(sec, "Details"):
            a = _attrs(el)
            day = _date(a.get("settlement_date"))
            if day is None:
                continue
            parts = _parts(a.get("p_name"))
            isin = parts[-1] if parts and is_security(parts[-1]) else ""
            name = _text(parts[0]) if parts else ""
            t = _first(a.get("settlement_time"))
            try:
                when = datetime.combine(day, time.fromisoformat(t)) if t else datetime.combine(day, time())
            except ValueError:
                when = datetime.combine(day, time())
            comment = _text(a.get("comment_new"))
            if a.get("oper_type", "").strip() != "Перевод":
                comment = f"{_text(a.get('oper_type'))}: {comment}"
            self.moves.append(_Move(day, when, isin, name, _dec(a.get("qty")), comment))
            self.add_security(isin, name, _kind("", name))

    # --- building ------------------------------------------------------------

    def attach_cash(self) -> tuple[list[_Cash], list[_Cash]]:
        """Attach deal rows to deals. Returns (accrued interest rows, other rows)."""
        by_number: dict[str, _Trade] = {}
        for t in self.trades:
            for n in t.numbers:
                by_number.setdefault(n, t)
        nkd_rows, other = [], []
        for r in self.cash:
            m = _DEAL_ROW_RE.match(r.oper_type)
            if m:
                trade = by_number.get(m.group(2))
                if trade is None:
                    self.warn(f"Денежная строка по сделке, которой нет в отчёте: {r.describe()}.")
                    continue
                (trade.fees if m.group(1).lower().startswith("комисс") else trade.cash).append(r)
                r.used = True
            elif r.oper_type.lower().startswith("нкд по сделке"):
                nkd_rows.append(r)
            else:
                other.append(r)
        return nkd_rows, other

    def attach_nkd(self, nkd_rows: list[_Cash]) -> None:
        """Accrued interest rows have no deal number: match them by date, leg, name and amount."""

        def leg_key(comment: str) -> str:
            leg = _repo_leg(comment)
            return f"repo{leg}" if leg else ""

        trades_by_key: dict[tuple, list[_Trade]] = defaultdict(list)
        for t in self.trades:
            if not t.pending:
                trades_by_key[(t.settle, leg_key(t.comment), _norm(t.name))].append(t)
        rows_by_key: dict[tuple, list[_Cash]] = defaultdict(list)
        for r in nkd_rows:
            m = _NKD_COMMENT_RE.match(r.comment)
            name = m.group(2) if m else r.comment
            rows_by_key[(r.day, leg_key(r.comment), _norm(name))].append(r)

        for key, rows in rows_by_key.items():
            free = [t for t in trades_by_key.get(key, [])]
            for r in sorted(rows, key=lambda r: r.when):
                hits = [
                    t
                    for t in free
                    if t.nkd and abs(r.amount) == t.nkd and r.currency == t.currency
                    and _sign(r.amount) == -_sign(t.qty)
                ]
                if not hits:
                    continue
                same_time = [t for t in hits if any(c.when == r.when for c in t.cash)]
                trade = (same_time or hits)[0]
                trade.cash.append(r)
                r.used = True
                free.remove(trade)
            left = [r for r in rows if not r.used]
            if len(left) == 1 and len(free) == 1:
                trade = free[0]
                if trade.nkd and abs(left[0].amount) != trade.nkd:
                    self.warn(
                        f"НКД {left[0].describe()} не совпадает с НКД в таблице сделок "
                        f"({trade.nkd}) для {trade.describe()}; взята денежная строка."
                    )
                trade.cash.append(left[0])
                left[0].used = True
            elif left:
                for r in left:
                    self.warn(f"Не удалось сопоставить строку НКД со сделкой: {r.describe()}.")

    def build_deals(self) -> None:
        for t in self.trades:
            if _repo_leg(t.comment) is not None:
                continue
            if "своп" in t.comment.lower():
                self.warn(f"Сделка своп не поддерживается, пропущена: {t.describe()}.")
                continue
            if not is_security(t.isin):
                self.warn(f"Неверный ISIN {t.isin!r}, пропущена {t.describe()}.")
                continue
            if t.qty == 0:
                self.warn(f"Нулевое количество, пропущена {t.describe()}.")
                continue
            direction = _sign(t.qty)

            cash: dict[str, Decimal] = defaultdict(Decimal)
            for r in t.cash:
                cash[r.currency] += r.amount
            if not t.cash:
                if not t.pending:
                    self.warn(f"Нет денежных строк для {t.describe()}: суммы взяты из таблицы сделок.")
                else:
                    self.warn(
                        f"Сделка {t.no} исполнится {_d(t.settle)}, после конца отчёта: "
                        f"суммы взяты из таблицы незавершённых сделок."
                    )
                cash[t.currency] = -direction * t.summ
            if len(cash) != 1:
                self.warn(f"Расчёты в нескольких валютах, пропущена {t.describe()}: {dict(cash)}.")
                continue
            (currency, amount), = cash.items()
            if amount == 0 or _sign(amount) != -direction:
                self.warn(f"Знак или сумма расчётов не соответствуют направлению, пропущена {t.describe()}: {amount}.")
                continue
            if t.summ and abs(amount) != t.summ:
                self.warn(
                    f"Сумма {t.describe()} в таблице сделок ({t.summ}) не равна денежным строкам "
                    f"({abs(amount)}); взяты денежные строки."
                )

            fee = None
            fees: dict[str, Decimal] = defaultdict(Decimal)
            for r in t.fees:
                fees[r.currency] -= r.amount
            if not t.fees and t.pending and t.fee:
                fees[t.currency] = t.fee
            fees = {c: a for c, a in fees.items() if a != 0}
            if len(fees) > 1:
                self.warn(f"Комиссия в нескольких валютах для {t.describe()}: {fees}; комиссия не учтена.")
            elif fees:
                (fee_currency, fee_amount), = fees.items()
                if fee_amount < 0:
                    self.warn(f"Отрицательная комиссия для {t.describe()}: {fee_amount}; не учтена.")
                else:
                    fee = Money(fee_amount, fee_currency)
                    if t.fee and fee_amount != t.fee:
                        self.warn(
                            f"Комиссия {t.describe()} в таблице ({t.fee}) не равна строкам ({fee_amount}); "
                            f"взяты строки."
                        )

            other_days = {r.day for r in t.cash + t.fees} - {t.settle}
            if other_days:
                self.warn(
                    f"Денежные строки {t.describe()} в другие дни: "
                    f"{', '.join(_d(d) for d in sorted(other_days))}; взята дата расчётов сделки."
                )

            accrued = self.accrued(t, currency, amount)
            money = Money(abs(amount), currency)
            security = Money(abs(t.qty), t.isin)
            if direction > 0:
                op = Exchange(
                    t.settle, sold=money, bought=security, note=f"Покупка: {t.name}", fee=fee, accrued=accrued
                )
            else:
                op = Exchange(
                    t.settle, sold=security, bought=money, note=f"Продажа: {t.name}", fee=fee, accrued=accrued
                )
            self.emit(f"alfa:{self.account}:trade:{t.no}", op, t.when)

    def accrued(self, t: _Trade, currency: str, amount: Decimal) -> Money | None:
        """Accrued interest of a deal: the matched 'НКД по сделке' rows, or the deal table without money rows."""
        rows = [r for r in t.cash if r.oper_type.lower().startswith("нкд")]
        if rows:
            if any(r.currency != currency for r in rows):
                self.warn(f"НКД в другой валюте у {t.describe()}: НКД не указан.")
                return None
            value = sum((r.amount for r in rows), Decimal(0))
        elif not t.cash and t.nkd:
            value = -_sign(t.qty) * t.nkd
        else:
            return None
        if value == 0:
            return None
        if _sign(value) != _sign(amount) or abs(value) > abs(amount):
            self.warn(f"НКД {value} не согласуется с суммой {amount} у {t.describe()}: НКД не указан.")
            return None
        return Money(abs(value), currency)

    def build_repo(self) -> None:
        repo = [t for t in self.trades if _repo_leg(t.comment) is not None]
        by_number: dict[str, _Trade] = {}
        for t in repo:
            for n in t.numbers:
                by_number.setdefault(n, t)
        paired: set[int] = set()

        def total(rows: list[_Cash]) -> dict[str, Decimal]:
            result: dict[str, Decimal] = defaultdict(Decimal)
            for r in rows:
                result[r.currency] += r.amount
            return result

        for p1 in repo:
            if _repo_leg(p1.comment) != 1:
                continue
            p2 = by_number.get(p1.repo_no)
            if p2 is None or _repo_leg(p2.comment) != 2:
                self.warn(f"Репо ч.1 без второй части в отчёте: {p1.describe()}, пара {p1.repo_no!r}.")
                continue
            paired.add(id(p2))
            if p1.pending:
                continue  # Nothing has moved yet.
            if not p1.cash:
                self.warn(f"Нет денежных строк для репо ч.1: {p1.describe()}.")
                continue
            cash = total(p1.cash + p1.fees)
            if p2.pending:
                cash[p2.currency] += -_sign(p2.qty) * p2.summ - p2.fee
            else:
                if not p2.cash:
                    self.warn(f"Нет денежных строк для репо ч.2: {p2.describe()}.")
                    continue
                for c, a in total(p2.cash + p2.fees).items():
                    cash[c] += a
            for currency, amount in sorted(cash.items()):
                if amount == 0:
                    continue
                ext = f"alfa:{self.account}:repo:{p1.no}"
                if len([a for a in cash.values() if a != 0]) > 1:
                    ext += f":{currency}"
                note = f"{REPO_NOTE}: {p1.name}"
                if amount < 0:
                    op = Expense(p2.settle, Money(-amount, currency), note=note)
                else:
                    op = Income(p2.settle, Money(amount, currency), note=note)
                    self.warn(f"Репо {p1.no}/{p2.no} принесло доход {amount} {currency}: проверьте.")
                if p2.pending:
                    self.warn(
                        f"Репо {p1.no} закроется {_d(p2.settle)}, после конца отчёта: "
                        f"стоимость {-amount} {currency} взята из таблицы незавершённых сделок."
                    )
                self.emit(ext, op, p2.when)

        for t in repo:
            if _repo_leg(t.comment) == 2 and id(t) not in paired and not t.pending:
                self.warn(f"Репо ч.2 без первой части в отчёте (началось до периода?): {t.describe()}.")

    def build_cash_rows(self, rows: list[_Cash]) -> list[_Cash]:
        """Transfers, coupons, taxes, fees. Returns redemption rows for build_moves."""
        redemptions = []
        for r in rows:
            text = f"{r.oper_type} {r.comment}".lower()
            if "погашени" in text:
                regno = _regno(r.comment)
                if regno:
                    self.coupon_regnumbers.add(regno)
            money = Money(abs(r.amount), r.currency)
            op: Operation | None = None
            if "погашение купона" in text or text.startswith("купон"):
                issue = re.sub(r"^.*?погашение купона\s*", "", r.comment, flags=re.IGNORECASE)
                issue = re.sub(r"\s*д\.ф\.\s*[\d.]+\s*$", "", issue)
                if r.amount > 0:
                    op = Income(r.day, money, note=f"Купон: {issue}")
                    self.incomes[r.external_id] = r
                else:
                    self.warn(f"Отрицательный купон, пропущен: {r.describe()}.")
            elif "частичное погашение" in text:
                if r.amount > 0:
                    op = Income(r.day, money, note=f"Частичное погашение номинала: {r.comment}")
                    self.incomes[r.external_id] = r
                    self.warn(
                        f"Частичное погашение (амортизация) учтено как доход: {r.describe()}. "
                        f"Цена бумаги после амортизации ниже: проверьте."
                    )
                else:
                    self.warn(f"Отрицательное частичное погашение, пропущено: {r.describe()}.")
            elif "погашение номинала" in text:
                redemptions.append(r)
                continue
            elif "дивиденд" in text:
                if r.amount > 0:
                    op = Income(r.day, money, note=f"Дивиденды: {r.comment}")
                    self.incomes[r.external_id] = r
                else:
                    self.warn(f"Отрицательные дивиденды, пропущены: {r.describe()}.")
            elif "ндфл" in text or "налог" in text:
                if r.amount < 0:
                    op = Expense(r.day, money, note=f"Налог: {r.comment}")
                else:
                    op = TaxRefund(r.day, money, note=f"Возврат налога: {r.comment}")
            elif r.oper_type.lower().startswith("перевод") or "вывод" in text:
                c = r.comment.lower()
                if r.amount > 0:
                    op = Deposit(r.day, money, note=r.comment)
                    if not (c.startswith("из ") or "перевод" in c or "зачисл" in c or "пополн" in c):
                        self.warn(f"Перевод учтён как внесение, проверьте: {r.describe()}.")
                else:
                    op = Withdrawal(r.day, money, note=r.comment)
                    if not (c.startswith(("в ", "на ")) or "вывод" in c or "перевод" in c):
                        self.warn(f"Перевод учтён как вывод, проверьте: {r.describe()}.")
            elif r.amount < 0 and any(w in text for w in ("комисси", "тариф", "вознагражд", "плата")):
                op = Expense(r.day, money, note=r.comment or r.oper_type)
            else:
                self.warn(f"Не распознана денежная строка, пропущена: {r.describe()}.")
            if op is not None:
                r.used = True
                self.emit(r.external_id, op, r.when)
        return redemptions

    def build_moves(self, redemptions: list[_Cash]) -> None:
        transfers: dict[tuple[date, str], list[_Move]] = defaultdict(list)
        for m in self.moves:
            c = m.comment.lower()
            if not m.isin:
                self.warn(f"Движение бумаг без ISIN пропущено: {_d(m.day)} «{m.name}» {m.qty} «{m.comment}».")
            elif "аннулирование" in c and m.qty < 0:
                self.build_redemption(m, redemptions)
            elif "без смены прав" in c:
                transfers[(m.day, m.isin)].append(m)
            else:
                self.warn(f"Не распознано движение бумаг, пропущено: {_d(m.day)} «{m.name}» {m.qty} «{m.comment}».")

        deposits_by_isin: dict[str, int] = defaultdict(int)
        for (day, isin), moves in transfers.items():
            if sum(m.qty for m in moves) > 0:
                deposits_by_isin[isin] += 1
        for (day, isin), moves in sorted(transfers.items()):
            net = sum(m.qty for m in moves)
            if net == 0:
                continue  # A move between storage places of the same account.
            name = moves[0].name
            when = max(m.when for m in moves)
            ext = f"alfa:{self.account}:transfer:{day.isoformat()}:{isin}"
            if net > 0:
                cost = self.cost_overrides.get(isin)
                if cost is not None and deposits_by_isin[isin] > 1:
                    self.warn(f"Цена покупки {isin} задана, но бумага зачислялась несколько раз: цена применена к каждому.")
                op = Deposit(day, Money(net, isin), note=f"Перевод бумаг: {name}", cost=cost)
            else:
                op = Withdrawal(day, Money(-net, isin), note=f"Перевод бумаг: {name}")
                self.warn(f"Списание бумаг без смены владельца учтено как вывод: {_d(day)} {name} {net}.")
            self.emit(ext, op, when)

        for r in redemptions:
            if not r.used:
                self.warn(f"Погашение номинала без списания бумаг в отчёте, пропущено: {r.describe()}.")

    def build_redemption(self, move: _Move, redemptions: list[_Cash]) -> None:
        cands = [r for r in redemptions if not r.used and r.day == move.day and r.amount > 0]
        scored = [(_name_score(_issuer_tokens(r.comment), move.name), r) for r in cands]
        best = max((s for s, _ in scored), default=0)
        top = [r for s, r in scored if s == best and s > 0]
        what = f"{_d(move.day)} {move.name} ({move.isin}) {move.qty} шт."
        if len(top) == 1:
            row = top[0]
        elif not top and len(cands) == 1:
            row = cands[0]
            self.warn(f"Погашение {what} сопоставлено с {row.describe()} только по дате: проверьте.")
        else:
            reason = "несколько подходящих строк" if top else "нет строки «полное погашение номинала»"
            self.warn(f"Аннулирование выпуска {what} пропущено: {reason}.")
            return
        row.used = True
        op = Exchange(
            move.day,
            sold=Money(-move.qty, move.isin),
            bought=Money(row.amount, row.currency),
            note=f"Погашение: {move.name}",
        )
        self.emit(f"alfa:{self.account}:redemption:{move.day.isoformat()}:{move.isin}", op, move.when)

    def resolve_income_assets(self) -> None:
        """Set `Income.asset`: the security that paid a coupon, a dividend or an amortization.

        1. The registration number of the comment is in `regnumbers`.
        2. Else the only security held at the record date (before the payment) whose
           name matches the issuer of the comment. Securities known (by `regnumbers`)
           to be other issues are not candidates.

        The report has no opening positions. They are the end positions minus the change
        made by all operations (not below zero): so a report that starts after a purchase works too.
        """
        self.opening: dict[str, Decimal] = defaultdict(Decimal)
        for asset, qty in self.expected.items():
            if is_security(asset):
                self.opening[asset] += qty
        for _, _, _, item in self.out:
            for m in _security_moves(item.op):
                self.opening[m.currency] -= m.amount
        # Below zero means the positions do not agree with the operations: do not guess.
        self.opening = {a: q for a, q in self.opening.items() if q > 0}
        for i, (day, when, seq, item) in enumerate(self.out):
            row = self.incomes.get(item.external_id)
            if row is None:
                continue
            isin, reason = self.find_income_asset(row, i)
            if isin is None:
                self.warn(f"Не найдена бумага для дохода {row.describe()}: {reason}.")
                continue
            self.out[i] = (day, when, seq, ImportedOperation(item.external_id, replace(item.op, asset=isin)))

    def holdings(self, before: int, on: date) -> dict[str, Decimal]:
        """Securities held at the end of day `on`, counting only operations before index `before`."""
        result: dict[str, Decimal] = defaultdict(Decimal, self.opening)
        for day, _, _, item in self.out[:before]:
            if day <= on:
                for m in _security_moves(item.op):
                    result[m.currency] += m.amount
        return {a: q for a, q in result.items() if q > 0}

    def find_income_asset(self, row: _Cash, index: int) -> tuple[str | None, str]:
        regno = _regno(row.comment)
        if regno and regno in self.regnumbers:
            isin = self.regnumbers[regno]
            if is_security(isin):
                return isin, ""
            self.warn(f"Неверный ISIN {isin!r} для рег. номера {regno}.")
        record = _record_date(row.comment)
        on = record if record is not None and record <= row.day else row.day
        other_issues = {isin for r, isin in self.regnumbers.items() if r != regno}
        held = [a for a in self.holdings(index, on) if a not in other_issues]
        if not held:
            return None, f"на {_d(on)} нет подходящих бумаг на счёте"

        def name(isin: str) -> str:
            ref = self.securities.get(isin)
            return ref.name if ref else isin

        ofz = _OFZ_REGNO_RE.match(regno or "")
        if ofz:
            # Federal loan bonds: '26254RMFS' is 'ОФЗ 26254'.
            found = [a for a in held if "офз" in _norm(name(a)) and ofz.group(1) in _norm(name(a))]
        else:
            tokens = _issuer_tokens(row.comment)
            scores = {a: _name_score(tokens, name(a)) for a in held}
            best = max(scores.values(), default=0)
            found = [a for a, sc in scores.items() if sc == best] if best > 0 else []
        if len(found) == 1:
            return found[0], ""
        if not found:
            return None, f"на {_d(on)} среди бумаг на счёте нет эмитента из комментария"
        names = ", ".join(f"{name(a)} ({a})" for a in sorted(found))
        return None, f"на {_d(on)} подходят несколько бумаг: {names}; нужен ISIN для рег. номера {regno}"

    def period(self) -> tuple[date, date] | None:
        days = [r.day for r in self.cash] + [m.day for m in self.moves]
        days += [t.settle for t in self.trades if not t.pending]
        return (min(days), max(days)) if days else None

    def run(self) -> ImportResult:
        self.read_positions()
        self.read_trades()
        self.read_cash()
        self.read_moves()
        nkd_rows, other = self.attach_cash()
        self.attach_nkd(nkd_rows)
        self.build_deals()
        self.build_repo()
        redemptions = self.build_cash_rows(other)
        self.build_moves(redemptions)

        self.out.sort(key=lambda x: (x[0], x[1], x[2]))
        self.resolve_income_assets()
        operations = []
        seen: dict[str, int] = defaultdict(int)
        for _, _, _, item in self.out:
            n = seen[item.external_id]
            seen[item.external_id] += 1
            if n:
                self.warn(f"Повтор id {item.external_id}: добавлен суффикс #{n}.")
                item = ImportedOperation(f"{item.external_id}#{n}", item.op)
            operations.append(item)
        return ImportResult(
            account=self.account,
            period=self.period(),
            operations=operations,
            securities=list(self.securities.values()),
            expected={a: _clean(v) for a, v in self.expected.items() if v != 0},
            warnings=self.warnings,
            coupon_regnumbers=set(self.coupon_regnumbers),
        )


def parse_alfa_report(
    data: bytes,
    cost_overrides: dict[str, Money] | None = None,
    regnumbers: dict[str, str] | None = None,
) -> ImportResult:
    """Parse an Alfa-Investments broker report (XML) into operations of a brokerage account.

    `cost_overrides` maps an ISIN to what was paid for the securities moved in from
    another broker (the whole amount, in fiat). Without it the deposit has no cost.

    `regnumbers` maps a registration number of an issue ("4B02-01-55038-E-002P",
    "26254RMFS") to its ISIN. It helps to find the security of a coupon.
    `ImportResult.coupon_regnumbers` lists the numbers to look up.
    """
    return _Parser(data, cost_overrides, regnumbers).run()
