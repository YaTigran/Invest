# Invest

Analytics for a personal investment portfolio. The portfolio has sub-accounts
(now: cash and crypto; later: deposits, brokerage). Returns are calculated in RUB, USD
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
- `market.db` — market data (SQLite): CBR rates and Binance prices by date. Past years are
  downloaded once; the current year is updated once per day. It can be deleted at any time:
  the data is downloaded again.
To use another folder, set `INVEST_DATA_DIR`.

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
- `src/invest/prices.py` — crypto prices (Binance) and `MarketRates` (fiat + crypto).
- `src/invest/marketdata.py` — market data database (`data/market.db`).
- `src/invest/yearcache.py` — loads rates/prices by years into memory and `market.db`, with a fallback for outages.
- `src/invest/accounts/` — `SubAccount` interface and sub-account types.
- `src/invest/returns.py` — return calculation (Modified Dietz).
- `src/invest/portfolio.py` — portfolio of sub-accounts.
- `src/invest/storage.py` — SQLite storage.
- `src/invest/web/` — HTTP API (contract: `docs/api.md`).
- `frontend/` — React UI.
