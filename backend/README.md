# Backend

FastAPI monolith for Corgi Invest. Read `AGENTS.md` here and at the repo root first.

```bash
uv sync
cp .env.example .env      # then fill DATABASE_URL (pooler :6543) and DATABASE_URL_DIRECT (:5432)
uv run alembic upgrade head
uv run backend            # API on http://localhost:8000 (docs at /api/docs); seeds an empty DB
uv run python -m backend.seed   # wipe + re-seed the demo data (also: POST /api/dev/reset)
```

Run the frontend (`cd ../frontend && npm run dev`); Vite proxies `/api` to port 8000.

### Tests

Tests use a throwaway local Postgres (never Supabase; the suite refuses a Supabase URL). The
schema is built by the real Alembic migrations, and every test starts from a fresh seed.

```bash
docker run -d --name corgi-test-db -e POSTGRES_PASSWORD=test -e POSTGRES_DB=corgi_test \
  -p 54329:5432 postgres:17-alpine
uv run pytest
uv run ruff check src tests migrations && uv run ruff format src tests migrations
```

## Current stage: Postgres + live Alpaca sandbox

- **Storage:** Postgres on Supabase. `models.py` holds the tables (SQLAlchemy, mapped as
  dataclasses); `store.py` gives each request one session and one transaction that rolls back
  on error. The database enforces dedupe (`UNIQUE(source, external_id)`), the five ledger
  accounts, whole-cent USD entries, statement version uniqueness and non-empty correction reasons.
- **Custodians** (`integrations/custodian.py`):
  - **Alpaca Broker API sandbox (live)** for the demo customer's account: new deposits (ACH),
    notional orders, status by polling, and cash/positions/transfers/fills for reconciliation.
    Every call is written, sanitized, to `integration_log` (ops → Integrations → Export JSON).
  - **Simulated custodian** for what the sandbox can't do: the seeded October history and
    dividends. Also used for everything when Alpaca isn't configured (tests, offline dev).
- **One-time Alpaca setup:** `uv run python -m backend.integrations.alpaca_setup` opens the demo
  customer's sandbox account (fictional data), links Alpaca's test bank and prints
  `ALPACA_ACCOUNT_ID` for `.env` / Vercel. Then reset the demo data.
- **Market hours:** the sandbox fills orders 9:30–16:00 ET; outside that they stay `accepted`.
  Sandbox ACH deposits complete in about five minutes.
- **Seed:** `seed.py` replays the demo story through the real code paths (no hand-written
  ledger rows). Resets keep `integration_log`.

## Layout

```
src/backend/
  main.py            app, routers, error format
  config.py          settings (.env)
  money.py           Decimal helpers; the only place that rounds
  models.py          tables (SQLAlchemy 2, dataclass-mapped)
  store.py           session-per-request Store + engine (pooler-safe)
  auth.py            argon2, JWT cookie, role guards
  ingestion.py       normalize → dedupe (source, external_id) → dispatch; custodian polling
  services.py        use cases called by routes (the only callers of integrations, with ingestion)
  domain/            pure logic: ledger, valuation, returns, funding, orders, dividends, reconciliation
  integrations/      alpaca (live client + mapping), alpaca_setup, fake_broker (simulated), custodian
  api/               routes + schemas (mirror frontend/src/api/types.ts)
  seed.py, runtime.py
migrations/          Alembic (runs over DATABASE_URL_DIRECT)
```

## Endpoints

| Role | Method | Path |
|---|---|---|
| any | POST | `/api/auth/login`, `/api/auth/logout` · GET `/api/me`, `/api/health` |
| customer | GET | `/api/portfolio`, `/api/orders`, `/api/transactions`, `/api/statements` |
| customer | POST | `/api/deposits`, `/api/invest` (`{"amount": "250.00"}`) |
| ops | GET | `/api/ops/events`, `/api/ops/corrections`, `/api/ops/reconciliation`, `/api/ops/ledger`, `/api/ops/integration-log` |
| ops | POST | `/api/ops/events/{id}/apply` (`{"reason": "..."}`) |
| dev | POST | `/api/dev/reset` · `/api/dev/custodian/dividends` (ops; simulate a dividend report) |

Demo logins: `customer@corgi.demo` / `demo1234`, `ops@corgi.demo` / `demo1234`.
