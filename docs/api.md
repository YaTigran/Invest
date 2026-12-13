# HTTP API

Base URL: `/api`. JSON. Server: FastAPI on `http://127.0.0.1:8000`.

Rules:
- Amounts are **strings** with a decimal point (`"1234.50"`, `"0.00012345"`). Do not use floats.
  Analytics values (value, profit, price) are rounded to 0.01 of the report currency.
  Quantities of assets (operation amounts, holdings) are not rounded (crypto can have 8+ digits).
- Dates are `YYYY-MM-DD`. Date-times are ISO 8601 with timezone.
- Report currency: `"RUB" | "USD" | "EUR"` (fiat).
- Asset: a fiat currency, a crypto symbol or a security ISIN, in upper case:
  `"RUB"`, `"USD"`, `"BTC"`, `"USDT"`, `"RU000A10D533"`, ... A security is any code that is a valid ISIN
  (12 characters with the check digit).
- Sub-account kind: `"cash" | "crypto" | "deposit" | "brokerage"`. Now `"cash"`, `"crypto"` and `"brokerage"` can be created.
- Errors: HTTP 4xx with body `{"detail": "<text for the user>"}`.
  Business errors (for example, negative balance) use 422 or 409 and `detail` is a string.

## Rules by account kind

| | cash | crypto | brokerage |
|---|---|---|---|
| Assets | fiat only | fiat and crypto | fiat and securities (ISIN) |
| deposit / withdrawal | yes | yes | yes (deposit may have `cost`) |
| exchange | yes | yes (this is buy/sell: sold → bought) | yes (buy/sell, bond redemption) |
| income | no | yes (staking, Earn, airdrop) | yes (coupons, dividends) |
| tax_refund | yes (fiat) | yes (fiat) | yes (fiat) |
| expense | yes | yes | yes (fees outside deals, margin interest, taxes) |
| fee on withdrawal / exchange | no | yes (optional) | yes (optional) |
| negative fiat balance | no | no | yes (margin: a debt to the broker) |
| transfer | fiat; to cash account only fiat | any asset | fiat and securities |

Securities in a brokerage account:
- Buy = `exchange` RUB → N pieces of the ISIN. For bonds the RUB amount includes the accrued interest (НКД) paid.
- Value of 1 piece = MOEX price on the date; for bonds: clean price % × face value / 100 + accrued interest.

## Types

```ts
type Currency = "RUB" | "USD" | "EUR";
type Asset = string; // Currency or crypto symbol
type Kind = "cash" | "crypto" | "deposit" | "brokerage";

interface Account { id: string; name: string; kind: Kind }

interface Operation {
  id: number;
  account_id: string;
  type: "deposit" | "withdrawal" | "exchange" | "income" | "tax_refund" | "expense";
  date: string;
  amount: string;          // deposit/withdrawal/income/tax_refund: amount; exchange: sold amount
  currency: Asset;         // deposit/withdrawal/income/tax_refund: asset; exchange: sold asset
  bought_amount: string | null;  // only exchange
  bought_currency: Asset | null; // only exchange
  fee_amount: string | null;     // optional fee (withdrawal, exchange)
  fee_currency: Asset | null;
  counterparty: string | null; // account id for transfers inside the portfolio, else null
  transfer_id: number | null;  // same value on both sides of one transfer
  note: string;
  cost_amount: string | null;    // only deposit: what was paid for the whole amount (purchase price)
  cost_currency: Currency | null;
  external_id: string | null;    // set for imported operations (e.g. "alfa:1234567-000:trade:123")
  accrued_amount: string | null; // only exchange: accrued interest (НКД) inside the fiat side of a bond deal
  accrued_currency: Currency | null;
  ref_asset: Asset | null;       // only income: the security (ISIN) that paid it (coupon, dividend)
}

interface Money { amount: string; currency: Asset }

interface ReturnData {
  start_value: string;
  end_value: string;
  net_flows: string;   // deposits minus withdrawals (income, tax_refund and expense are not flows: they are profit or loss)
  profit: string;
  rate: string | null; // 0.05 = 5%; null if it cannot be calculated
}
```

## Endpoints

### Accounts
- `GET /api/accounts` → `Account[]`
- `POST /api/accounts` body `{ name: string, kind: Kind }` → 201 `Account` (id is generated). 422 for not supported kind.
- `PATCH /api/accounts/{id}` body `{ name: string }` → `Account`
- `DELETE /api/accounts/{id}` → 204. 409 if the account has operations.

### Operations
- `GET /api/operations?account_id=<id>` → `Operation[]`, newest first. Without `account_id` returns all operations.
- `POST /api/operations` → 201 `Operation[]` (created operations; a transfer creates two). Body is one of:
  - `{ type: "deposit",    account_id, date, amount, currency, cost_amount?, cost_currency?, note? }` —
    `cost_*` (both or none): the purchase price of the whole amount, for assets bought elsewhere.
    Without it the purchase price is the market value on the date.
  - `{ type: "withdrawal", account_id, date, amount, currency, fee_amount?, fee_currency?, note? }`
  - `{ type: "exchange",   account_id, date, amount, currency, bought_amount, bought_currency, fee_amount?, fee_currency?, accrued_amount?, note? }` —
    `accrued_amount`: accrued interest (НКД) inside the fiat side of a security deal (paid on a buy, received on a sell);
    its currency is the fiat side's. It does not change balances; `/api/profit` uses it.
  - `{ type: "income",     account_id, date, amount, currency, ref_asset?, note? }` — `ref_asset`: the security
    (ISIN) that paid the coupon / dividend. It does not change balances; `/api/profit` uses it.
  - `{ type: "tax_refund", account_id, date, amount, currency, note? }` — tax refund (tax deduction).
    Fiat only, any account kind. It is profit, not a deposit.
  - `{ type: "expense",    account_id, date, amount, currency, note? }` — expense (fee outside a deal,
    margin interest, tax). It is a loss, not a withdrawal.
  - `{ type: "transfer",   from_account, to_account, date, amount, currency, note? }`
  `currency` / `bought_currency` / `fee_currency` are assets. `fee_amount` and `fee_currency` go together.
  422 if a balance becomes negative, the asset is not allowed for the account kind,
  there is no price for a crypto symbol (unknown coin) or a security (unknown ISIN), or data is not valid.
- `PUT /api/operations/{id}` → 200 `Operation[]`. Body: the same as for POST. Replaces the operation;
  its id stays, so the order of operations inside a day does not change.
  - A simple operation (deposit / withdrawal / exchange / income / tax_refund / expense) can change its type, account,
    date, amounts and note, but cannot become a transfer.
  - A transfer is changed with a `transfer` body; `{id}` can be either side; both sides change.
  422 for the same reasons as POST (the whole history of the old and new accounts is checked);
  nothing is saved on error.
- `DELETE /api/operations/{id}` → 204. Deletes both sides of a transfer. 409 if a balance becomes negative after delete.

### Analytics
- `GET /api/summary?currency=RUB&on=YYYY-MM-DD` (`on` default: today) →
  ```ts
  { currency: Currency; on: string; total: string;
    accounts: { id: string; name: string; kind: Kind; value: string; holdings: Position[] }[];
    positions: (Position & { account_id: string | null; account_name: string | null })[] }
    // whole portfolio, grouped by asset. Fiat is not summed over accounts: one row per
    // (currency, account) with account_id / account_name (cash in hand and a margin debt
    // at the broker are different money). Securities and crypto: one row per asset, account_* = null.

  interface Position {
    amount: string;            // quantity of the asset (fiat in a brokerage account can be negative: margin)
    currency: Asset;
    name: string | null;       // security name (from imports) for an ISIN, else null
    value: string;             // amount * price on `on`, in report currency
    avg_price: string | null;  // average purchase price of 1 unit, in report currency;
                               // null if the asset is the report currency (RUB in RUB)
    cost: string;              // amount * avg_price (what was paid for what is left)
    pnl: string;               // value - cost (unrealised profit)
    pnl_rate: string | null;   // pnl / cost; null if cost is 0
  }
  ```
  For today crypto uses the live price (refreshed at most once per minute on the server).

  Purchase price: FIFO by transactions. Each acquisition is a lot; its cost is converted at CBR on the deal date:
  - deposit from outside: its `cost` if given; else CBR rate (crypto: Binance price × CBR USD;
    security: MOEX price) on the deposit date;
  - exchange / buy: what was given (sold amount at CBR on the deal date) + fee;
  - income (staking) and tax refund: market price on the date.
  Sell / withdrawal / fee / expense take the oldest lots first. A transfer between own accounts moves
  the lots with their dates and costs. `avg_price` = cost of the remaining lots / their quantity.
- `GET /api/returns?currency=RUB&start=YYYY-MM-DD&end=YYYY-MM-DD` →
  ```ts
  { currency: Currency; start: string; end: string;
    portfolio: ReturnData & { by_currency: Record<Currency, ReturnData> };
    accounts: ({ id: string; name: string; kind: Kind; by_currency: Record<Currency, ReturnData> } & ReturnData)[] }
  ```
  The period includes both days: start value = value at the end of the day before `start`,
  flows = deposits/withdrawals from `start` to `end` inclusive. `end` may equal `start` (one day).
  The top-level ReturnData fields are in `currency`. `by_currency` has the same period in RUB, USD and EUR
  (always all three).
- `GET /api/profit?currency=RUB&on=YYYY-MM-DD` (`on` default: today) — profit by asset over the whole time
  of holding, open and closed positions (for the «Прибыль» tab). Every non-fiat asset that was ever in the portfolio:
  ```ts
  { currency: Currency; on: string;
    assets: {
      asset: Asset | "TAX_REFUND" | "OTHER_EXPENSES"; name: string | null;
      kind: "bond" | "fund" | "share" | "other" | "tax_refund" | "expense" | null; // securities and special rows
      status: "open" | "closed" | "tax_refund" | "expense";  // open: quantity != 0 on `on`
      // Special rows (both are in the totals):
      // - "TAX_REFUND" (name «Возвраты налога», status "tax_refund"): all tax_refund operations as payments;
      //   invested/value = 0, result = payments;
      // - "OTHER_EXPENSES" (name «Прочие расходы», status "expense"): all expense operations (margin interest,
      //   money given away, fees outside deals) in `expenses`; result = -expenses, payments_net = price_result = 0.
      quantity: string;            // held on `on`, all accounts
      first_date: string | null;   // first acquisition
      last_date: string | null;    // last operation with the asset
      accounts: string[];          // account ids
      invested: string;            // paid for buys incl. accrued interest; deposits from outside at cost (else market value)
      proceeds: string;            // received from sells and redemptions incl. accrued interest; withdrawals at market value
      payments: string;            // coupons and dividends (income with ref_asset)
      accrued_paid: string;        // accrued interest paid on buys
      accrued_received: string;    // accrued interest received on sells
      payments_net: string;        // payments - accrued_paid + accrued_received (net coupons)
      fees: string;                // fees of the deals
      expenses: string;            // only the OTHER_EXPENSES row, else "0.00"
      value: string;               // market value now (bonds: with current accrued interest); 0 for closed
      price_result: string;        // result - payments_net
      result: string;              // proceeds + payments + value - invested - fees - expenses
      rate: string | null;         // result / (invested + fees), for the whole time (not per year)
    }[];                           // open first, then by result (best first)
    totals: { invested; proceeds; payments; payments_net; fees; expenses; value; price_result; result: string } }
  ```
  Every amount is converted at the rate of its own date. Transfers between own accounts do not change the result.
  Income paid in the asset itself (staking) is already in `value`, so it is not in `payments`.
- `GET /api/history?currency=RUB&start=YYYY-MM-DD&end=YYYY-MM-DD&points=60` →
  `{ date: string; total: string; accounts: Record<string, string> }[]`
  Portfolio value by date for charts. Dates are evenly spread from start to end (inclusive).

### Prices (crypto)
- `GET /api/prices?currency=RUB` → live prices of all crypto assets that are in the portfolio now:
  ```ts
  { currency: Currency; updated_at: string; // date-time of the oldest price in the list
    assets: { asset: string; price: string; price_usd: string;
              change_24h: string | null; // 0.012 = +1.2% for 24 h (in USD)
              quantity: string;          // total quantity in the portfolio
              value: string;             // quantity * price, in `currency`
              avg_price: string | null;  // average purchase price, in `currency` (see /summary)
              pnl: string;               // value - quantity * avg_price
              pnl_rate: string | null }[] }
  ```
  Server cache: 60 s. The UI polls it (and `/summary`) once per minute while the page is visible.
- `GET /api/prices/check?asset=BTC` → `{ asset: string; ok: boolean; price_usd: string | null }`.
  Use it to validate a crypto symbol in the operation form. For an ISIN it returns `ok: false`:
  use `/api/securities/check`.
  `/api/prices` lists crypto only (not securities).

### Securities
- `GET /api/securities` → `{ isin: string; name: string; kind: "bond" | "fund" | "share" | "other" }[]` —
  names of securities known from imports.
- `GET /api/securities/check?isin=RU000A10D533` →
  `{ isin: string; ok: boolean; name: string | null; price: string | null }` — `price`: RUB for 1 piece today
  (bonds with accrued interest). `ok: false` for a bad ISIN or a security without a price.

### Import
- `POST /api/import/alfa?account_id=<id>` — body: the Alfa-Investments broker report as XML
  (`Content-Type: application/xml`, the file bytes as is). Only for a `brokerage` account. →
  ```ts
  { added: number;      // new operations saved
    skipped: number;    // operations already imported before (same external_id)
    enriched: number;   // of the skipped: got accrued interest / the source security they did not have
    securities: number; // securities found in the report (names are saved)
    period: [string, string] | null;
    warnings: string[]; // rows that were not understood (Russian)
    mismatches: { asset: Asset; expected: string; actual: string }[] } // end positions: report vs account
  ```
  It can be called again with the same or an overlapping report: only new operations are added.
  422 if the file cannot be read or the history becomes invalid (nothing is saved).

### Meta
- `GET /api/meta` → `{ first_operation_date: string | null; today: string }`. Use `first_operation_date` for the "all time" period.

## Prices and rates

- Fiat: official CBR rates.
- Crypto: Binance spot pair `<SYMBOL>USDT`, USDT = 1 USD. The value in RUB/EUR = price in USD × CBR rate.
  Past dates use the daily close (UTC). Today uses the live price.
- Securities: MOEX ISS, daily close on the primary board; today: live price. A security that does not trade
  any more (for example, frozen funds) keeps its last exchange price.
- Rates and prices are stored in the market data database `data/market.db`.
  Past years are downloaded once; the current year is downloaded again once per day
  (not again after a restart on the same day).
- A background thread on the server refreshes today's CBR rates and live prices of held coins
  at start and every 60 s, so API requests usually read a warm cache.
- If cbr.ru or Binance is not available, the server uses the last saved data (it can be old).
  It returns 502 only if there is no saved data at all.

### CBR exchange rates
Official CBR rates of foreign currencies against RUB. Codes: `USD`, `EUR`, `AMD`.
A rate is for `nominal` units, as CBR publishes it (AMD: for 100 dram). Rate strings have 4 digits after the point.

- `GET /api/rates/cbr/latest` →
  ```ts
  { today: string;
    rates: { code: string; name: string; nominal: number;
             rate: string;              // rate in effect today, RUB for `nominal` units
             date: string;              // date from which this rate is in effect (CBR record date)
             prev_rate: string | null;  // the previous CBR rate
             change: string | null;     // rate - prev_rate
             change_rate: string | null // change / prev_rate (0.0012 = +0.12 %)
           }[] }
  ```
  For the header and the rate cards. Cheap (cached); the UI may poll it once per minute.
- `GET /api/rates/cbr/history?codes=USD,EUR,AMD&start=YYYY-MM-DD&end=YYYY-MM-DD` →
  ```ts
  { start: string; end: string;
    currencies: { code: string; name: string; nominal: number }[];
    points: { date: string; rates: Record<string, string> }[] }
  ```
  One point for `start` (the rates in effect on that day) and one point for every date in (start, end]
  when CBR set a new rate for any of the codes. Missing codes on a point carry the last value.
  `codes` default: all. Max range: 10 years. 422 for an unknown code.
