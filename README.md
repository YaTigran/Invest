# Invest

Analytics for a personal investment portfolio. The portfolio has sub-accounts
(now: cash, crypto and brokerage; later: deposits). Returns are calculated in RUB, USD
and EUR at official Central Bank of Russia rates.

## Setup (once)

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
cd frontend && npm install && npm run build && cd ..
```

## Run

```sh
.venv/bin/python -m invest.web
```

Open http://127.0.0.1:8000. API docs: http://127.0.0.1:8000/api/docs.

Data is stored in `data/` (not in git):
- `invest.db` — accounts and operations (SQLite). Before a schema change the app saves
  a copy as `invest.db.bak-v<N>`.
- `market.db` — market data (SQLite): CBR rates, Binance and MOEX prices by date. Past years are
  downloaded once; the current year is updated once per day. It can be deleted at any time:
  the data is downloaded again.
To use another folder, set `INVEST_DATA_DIR`.

MOEX (prices of securities): the app uses `http://iss.moex.com/iss` (plain HTTP, public data).
The HTTPS certificate of iss.moex.com is from "Russian Trusted Root CA", which is not in the usual
CA bundle of Python. To use HTTPS, set `INVEST_MOEX_BASE=https://iss.moex.com/iss` and
`INVEST_MOEX_CAFILE` = path to the PEM file of that root CA (trusted only for MOEX requests).

Brokerage report import: on the «Счета» page, a brokerage account has «Загрузить отчёт брокера (XML)»
(Alfa-Investments broker report in XML). A repeated upload adds only new operations.

## Frontend development

Run the backend (command above) and, in another terminal:

```sh
cd frontend && npm run dev
```

The Vite dev server proxies `/api` to `http://127.0.0.1:8000`.

## Tests

```sh
.venv/bin/pytest
```

## Structure

- `src/invest/money.py` — currencies and money.
- `src/invest/fx.py` — CBR exchange rates.
- `src/invest/prices.py` — crypto prices (Binance) and `MarketRates` (fiat + crypto + securities).
- `src/invest/securities.py` — prices of securities (MOEX ISS) by ISIN; bonds with accrued interest.
- `src/invest/dealprices.py` — fallback price of a security from own deals (when MOEX does not know it).
- `src/invest/importers/` — import of broker reports (`alfa.py`: Alfa-Investments XML).
- `src/invest/marketdata.py` — market data database (`data/market.db`).
- `src/invest/yearcache.py` — loads rates/prices by years into memory and `market.db`, with a fallback for outages.
- `src/invest/accounts/` — `SubAccount` interface and sub-account types.
- `src/invest/returns.py` — return calculation (Modified Dietz).
- `src/invest/portfolio.py` — portfolio of sub-accounts.
- `src/invest/storage.py` — SQLite storage.
- `src/invest/web/` — HTTP API (contract: `docs/api.md`).
- `frontend/` — React UI.
