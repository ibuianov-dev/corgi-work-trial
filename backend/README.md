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
uv run pytest            # or `make test` from the repo root (118 tests)
uv run ruff check src tests migrations && uv run ruff format src tests migrations
```

## What's built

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
- **Plaid sandbox (live):** bank linking via Plaid Link (`/api/plaid/link-token`, `/api/plaid/exchange`),
  a real-time balance check before every deposit, and a processor token that becomes the customer's
  Alpaca ACH relationship (Alpaca allows one, so linking replaces it). Alpaca approves it
  asynchronously and checks the bank owner's name against the account holder; while pending the
  bank shows as pending, and on rejection the app falls back to Alpaca's test bank by itself.
  `FUNDING_MODE=alpaca_direct` skips the processor token entirely. Plaid **webhooks** (`/api/webhooks/plaid`,
  signature-verified, needs `PLAID_WEBHOOK_URL`) report a broken or revoked bank login; deposits from that
  bank pause and the customer gets a Reconnect button. See `AGENTS.md` → Webhooks.
- **Model portfolios:** five (`domain/orders.MODELS`), all over VTI / BND / VXUS at different
  weights: Conservative 20/70/10, Moderate 40/50/10, **Balanced 60/30/10** (default; the seeded
  story and the debrief figures), Growth 65/15/20, Aggressive 70/10/20. `accounts.model_id` holds
  the customer's choice; switching moves no money and doesn't rebalance.
- **Polling:** Alpaca has no webhooks, so pending transfers, open orders and pending bank links
  are polled when a page loads, at most once every 5 s per account (`sync_cursors.alpaca_polled_at`),
  with all open orders in one call. Invest and reconciliation always ask fresh.
- **Reset:** wipes and re-seeds everything except `integration_log`, empties the reused Alpaca
  sandbox account, and records `accounts.live_since` so reconciliation ignores the sandbox's older
  transfers and fills (Alpaca keeps them forever).
- **Schema check:** Vercel deploys don't run migrations. `store.SCHEMA_REVISION` names the newest
  migration; `/api/health` returns 503 and any request that hits a missing column answers
  `database_behind` with the command to run, instead of a bare 500.
- **One-time Alpaca setup:** `uv run python -m backend.integrations.alpaca_setup` opens the demo
  customer's sandbox account (fictional data), links Alpaca's test bank and prints
  `ALPACA_ACCOUNT_ID` for `.env` / Vercel. Then reset the demo data.
- **Market hours:** the sandbox fills orders 9:30–16:00 ET; outside that they stay `accepted`.
  Sandbox ACH deposits complete in about five minutes.
- **Seed:** `seed.py` replays the demo story through the real code paths (no hand-written
  ledger rows). Resets keep `integration_log`.

## Idempotency

Deposits, investments, resolving an event and reversing a journal require an `Idempotency-Key`
header (one per user action). The key, a hash of the request and the response are stored in the same
transaction as the money movement, under the account lock: a retry replays the stored response,
the same key for a different request is rejected (422), and concurrent duplicates serialize and
replay. For orders the key also becomes Alpaca's `client_order_id`; if Alpaca already has it
(we sent it but rolled back before recording), the order is adopted instead of duplicated.
Known gap: Alpaca's transfers API has no client-supplied id, so a crash between Alpaca accepting
a deposit and our commit leaves an orphan transfer, which reconciliation flags as missing in the ledger.

## Funding modes (Cash page → "Fund from")

- **Simulated bank** (default, and after every reset): new deposits and orders run on the
  simulated custodian. Deposits settle in ~30 s; orders fill in ~3 s at the price table.
- **Plaid bank · live**: requires linking a bank with Plaid. Deposits are balance-checked by Plaid
  and pulled by Alpaca (~5 min in the sandbox); orders go to Alpaca and fill in market hours.
  Live orders can only spend cash Alpaca actually holds (the simulated history's cash stays on
  the simulated custodian), and the Invest page shows that amount.

Switching modes never loses anything: transfers and orders already at Alpaca keep being polled,
and reconciliation always covers both custodians.

## Linking a bank in the demo (Plaid sandbox)

Use a sandbox user whose owner name matches the Alpaca account holder, **Alex Rivera**:
in Plaid Link pick any bank, then sign in with the saved user **`custom_alex`** (any password).
Without that saved user, sign in with username `user_custom` and paste this as the password:

```json
{"override_accounts":[{"type":"depository","subtype":"checking","starting_balance":25000,"meta":{"name":"Demo Checking"},"identity":{"names":["Alex Rivera"]}}]}
```

`user_good` / `pass_good` also works, but its owner isn't Alex Rivera, so Alpaca rejects it and
deposits fall back to Alpaca's test bank; its checking account also only has $100 available, so
the balance check blocks larger deposits.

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
  domain/            pure logic: ledger, valuation, returns, funding, orders, dividends, reconciliation,
                     corrections (resolve events, reverse journals)
  integrations/      alpaca (live), plaid (live), alpaca_setup, fake_broker (simulated), custodian
  api/               routes + schemas (mirror frontend/src/api/types.ts); webhooks.py = Plaid receiver
  seed.py, runtime.py
migrations/          Alembic (runs over DATABASE_URL_DIRECT); run `alembic upgrade head` before deploying
tests/               pytest on a local Postgres; Alpaca and Plaid are in-memory fakes (no network)
```

## Endpoints

| Role | Method | Path |
|---|---|---|
| any | POST | `/api/auth/login`, `/api/auth/logout` · GET `/api/me`, `/api/health` (503 when the database is behind the code's `SCHEMA_REVISION`) |
| customer | GET | `/api/portfolio`, `/api/orders`, `/api/transactions`, `/api/statements` |
| customer | GET | `/api/models` (the five model portfolios) · POST `/api/portfolio/model` (`{"model_id": "growth"}`: new investments follow it; no rebalancing) |
| customer | POST | `/api/statements/seen` (the statements page records the first time each version was shown; GETs never write it) |
| customer | POST | `/api/deposits`, `/api/invest` (`{"amount": "250.00"}`, header `Idempotency-Key` required) |
| customer | POST | `/api/plaid/link-token` (`{"update": true}` = reconnect), `/api/plaid/exchange` (`{"public_token": "...", "account_id": "..."}`), `/api/plaid/reconnected` |
| Plaid | POST | `/api/webhooks/plaid` (no cookie; `Plaid-Verification` signature) |
| ops | GET | `/api/ops/events`, `/api/ops/corrections`, `/api/ops/reconciliation`, `/api/ops/ledger`, `/api/ops/integration-log` |
| ops | POST | `/api/ops/events/{id}/resolve` (`{"action": "apply" \| "accept_custodian" \| "dismiss", "reason": "..."}`) · `/api/ops/events/{id}/apply` (same as action `apply`) · `/api/ops/journals/{id}/reverse` (`{"reason": "..."}`); all need an `Idempotency-Key` header |
| ops | POST | `/api/ops/custodian/dividends` (play the custodian: report a dividend) · `/api/ops/reconciliation/{activity_id}/import` (pull an Alpaca activity we never received into review) |
| dev | POST | `/api/dev/reset` (ops) · `/api/dev/plaid/webhook` (ops; ask the Plaid sandbox to send a webhook). Only with `ENABLE_DEV_ROUTES` |

Demo logins: `customer@corgi.demo` / `demo1234`, `ops@corgi.demo` / `demo1234`.
