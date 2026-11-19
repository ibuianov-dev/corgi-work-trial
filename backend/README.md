# Backend

FastAPI monolith for Corgi Invest. Read `AGENTS.md` here and at the repo root first.

```bash
uv sync
uv run backend            # API on http://localhost:8000 (docs at /api/docs)
uv run pytest             # tests
uv run ruff check src tests && uv run ruff format src tests
```

Run the frontend (`cd ../frontend && npm run dev`); Vite proxies `/api` to port 8000.

## Current stage: in-memory, no integrations

- **Storage:** an in-memory store (`store.py`) with a per-request transaction that rolls back on
  error. It is re-seeded on every start and by `POST /api/dev/reset`. Postgres comes next; each
  dataclass in `models.py` maps to one table.
- **Custodian:** `integrations/fake_broker.py` simulates Alpaca. It keeps its own books, settles
  deposits after `SIM_SETTLE_SECONDS`, fills orders after `SIM_FILL_SECONDS` at the documented
  price table, and reports dividends on request. Its events are labelled `simulated:alpaca`.
- **Seed:** `seed.py` replays the demo story through the real code paths (no hand-written ledger
  rows). `uv run python -m backend.seed` prints the October return as a sanity check.

## Layout

```
src/backend/
  main.py            app, routers, error format
  config.py          settings (.env)
  money.py           Decimal helpers; the only place that rounds
  models.py          records (future tables)
  store.py           in-memory DB + transaction
  auth.py            argon2, JWT cookie, role guards
  ingestion.py       normalize → dedupe (source, external_id) → dispatch; custodian polling
  services.py        use cases called by routes (the only callers of integrations, with ingestion)
  domain/            pure logic: ledger, valuation, returns, funding, orders, dividends, reconciliation
  integrations/      fake_broker (simulated Alpaca)
  api/               routes + schemas (mirror frontend/src/api/types.ts)
  seed.py, runtime.py
```

## Endpoints

| Role | Method | Path |
|---|---|---|
| any | POST | `/api/auth/login`, `/api/auth/logout` · GET `/api/me`, `/api/health` |
| customer | GET | `/api/portfolio`, `/api/orders`, `/api/transactions`, `/api/statements` |
| customer | POST | `/api/deposits`, `/api/invest` (`{"amount": "250.00"}`) |
| ops | GET | `/api/ops/events`, `/api/ops/corrections`, `/api/ops/reconciliation`, `/api/ops/ledger` |
| ops | POST | `/api/ops/events/{id}/apply` (`{"reason": "..."}`) |
| dev | POST | `/api/dev/reset` · `/api/dev/custodian/dividends` (ops; simulate a dividend report) |

Demo logins: `customer@corgi.demo` / `demo1234`, `ops@corgi.demo` / `demo1234`.
