# backend/AGENTS.md

FastAPI monolith for the investment app. Read `/AGENTS.md` first; its financial
invariants apply here and are enforced here.

## Stack

- Python 3.15, FastAPI, Pydantic v2 (+ pydantic-settings for `.env` config)
- SQLAlchemy 2.1 (typed ORM) + Alembic migrations, psycopg 3
- PostgreSQL on Supabase (use the **direct/session** connection string for migrations)
- argon2-cffi for password hashing, PyJWT for the JWT in an HttpOnly cookie
- httpx for Alpaca/Plaid HTTP (or official SDKs, wrapped, see Integrations)
- pytest for tests; ruff for lint/format; `uv` for packages

## Architecture principles

- **Layering:** HTTP routes → domain logic → persistence. Domain logic is pure: no FastAPI,
  no HTTP clients, no SDK objects. It takes plain data and a DB session and is
  unit-testable without network.
- **Integration clients** (one thin client per service) are called only from routes and
  ingestion, never from domain logic.
- **Ingestion** normalizes every external payload into our own event type, dedupes it, then
  dispatches to domain logic, all inside one DB transaction.
- **One money module** owns Decimal helpers and rounding. Nothing else quantizes.
- **All routes live under `/api`**, so the Vercel proxy and the Vite dev proxy can forward a
  single prefix.

## Money & precision

- `Decimal` everywhere; construct from strings (`Decimal("10.25")`), never from floats.
- Pydantic: `Decimal` fields, serialized to **JSON strings**.
- Column types:
  - Cash: `NUMERIC(18,2)`
  - Share quantities: `NUMERIC(18,9)`. **Verify Alpaca's fractional-share precision before
    the first migration.**
  - Prices: `NUMERIC(18,6)`
  - Returns: stored as a **ratio** (`NUMERIC(12,8)`, e.g. `0.01234567`), shown as a percent.
- **Rounding:** `ROUND_HALF_UP` to the cent, **only when posting cash**. Never round in
  intermediate math (valuations, weights, returns).
- **Order allocation:** invest amount × target weight per ticker, half-up to the cent;
  adjust the largest leg so the legs sum exactly to the requested amount. Alpaca rejects
  notional orders under $1, so validate the minimum invest amount.

## Model portfolio

VTI 60% / BND 30% / VXUS 10%. Confirm each asset is `fractionable` via Alpaca's assets
endpoint. BND pays monthly dividends, which is the basis of the late-dividend scenario.

## Ledger (double-entry, append-only)

**Chart of accounts** (keep it this small; ask before adding):

| Account | Units | Holds |
|---|---|---|
| `customer_cash` | USD | Settled cash in the customer's account |
| `customer_holdings` | per ticker | Shares owned |
| `custodian_clearing` | USD + per ticker | Counterparty for trades with Alpaca and dividends owed by it |
| `dividend_income` | USD | Dividends earned, recognized on the ex-date |
| `deposits` | USD | External money in; its balance is the contribution total |

**Rules**
- A journal is a set of entries `(account, unit, amount)`, with debits positive and credits
  negative. `unit` is `USD` or a ticker.
- **Zero-sum per unit:** for each `(journal, unit)`, Σ amount = 0. USD and each ticker are
  checked separately.
- **Required:** the posting function validates zero-sum per unit before insert, inside the
  same DB transaction, and a test proves an unbalanced journal is rejected.
- **Append-only:** no code path updates or deletes journals, entries, or statements.
- *Cut list:* Postgres triggers that re-check zero-sum at commit (deferred constraint
  trigger) and reject `UPDATE`/`DELETE`. Add them only after the core slice works.
- Journal fields: kind, `effective_date` (business date), `posted_at` (when we recorded it),
  origin type + id (external event / order fill / correction), `created_by`, `reason`,
  `reverses_journal_id`.

**Postings** (debit +, credit −):

| Event | Entries |
|---|---|
| Deposit settled | `customer_cash` +X USD, `deposits` −X USD |
| Buy fill (q shares for $X) | `customer_holdings` +q TICKER, `custodian_clearing` −q TICKER; `custodian_clearing` +X USD, `customer_cash` −X USD |
| Dividend, ex-date | `custodian_clearing` +d USD, `dividend_income` −d USD |
| Dividend, pay date | `customer_cash` +d USD, `custodian_clearing` −d USD |
| Fixing a wrong journal | Reversal journal (negated entries, `reverses_journal_id`) + a new correct journal |

Pending deposits are not posted. They live on the transfer record and are shown as pending
until settlement, which is when the money becomes the customer's and investable. Trades are
posted at fill (trade date); T+1 settlement is not modeled separately. Both are assumptions
for the decision log.

Cash reserved by open orders is tracked on the orders, not in the ledger:
available cash = `customer_cash` balance − open order reservations.

## Returns engine (Modified Dietz, monthly)

```
R = (EMV − BMV − CF) / (BMV + Σ wᵢ · CFᵢ)
```

- **BMV / EMV:** account value at the start/end of the month = customer cash + Σ qty ×
  documented price + accrued dividends.
- **CF:** net external flows in the month (settled deposits). Dividends are **not** flows;
  they are income and show up in EMV.
- **wᵢ = (CD − Dᵢ) / CD**, where CD = days in the month. *Proposed convention (confirm, then
  log):* flows happen at end of day and Dᵢ = day-of-month of settlement, so a deposit settled
  on day 1 of a 30-day month has weight 29/30.
- If the denominator is 0 (no money in the account), the return is null and shown as "—".
- Compute at full Decimal precision; store the ratio.
- **Every statement version stores its inputs** (BMV, EMV, each flow with its weight,
  accrued dividends, prices used, and the journal ids it included). That snapshot is what
  preserves v1. It also powers the UI breakdown and lets v1 and v2 be diffed.
- *Cut list:* a `knowledge_cutoff` (max `posted_at` seen) to recompute any version from the
  ledger by filtering `posted_at ≤ cutoff`.

## Data model (sketch, adjust with the human before migrating)

- `users` (id, email, password_hash, role ∈ {customer, ops})
- `accounts` (customer's investment account; alpaca_account_id, status)
- `bank_links` (plaid item/account ids, processor token ref; no raw tokens in logs)
- `transfers` (alpaca transfer id, amount, status, initiated_at, settled_at, expected availability)
- `external_events` (id, **source**, **external_id**, type, payload jsonb, occurred_at,
  received_at, processed_at, status), `UNIQUE(source, external_id)`
- `ledger_journals`, `ledger_entries` (see Ledger)
- `orders` / `order_fills` (client_order_id = our id for idempotency, alpaca_order_id,
  status: new → accepted → partially_filled → filled | canceled | rejected)
- `prices` (symbol, date, close, source): documented, fixed for the trial
- `statements` (account_id, period, version, figures + inputs snapshot, computed_at,
  first_viewed_at, supersedes_id, correction_id). Immutable; a revision is a new row.
- `corrections` (id, type, source_event_id, created_by, reason, created_at)
- Reconciliation: computed on demand first. *Cut list:* persisted `reconciliation_runs` /
  `reconciliation_items`.
- Audit: corrections and journals already record who, when, and why. *Cut list:* a
  separate `audit_log` table.
- `integration_log` (direction, service, endpoint, status, sanitized body, at): the
  source of our sandbox evidence

## Core flows

1. **Deposit:** Plaid Link → Plaid balance check → processor token → Alpaca ACH
   relationship → transfer created (pending, with its expected availability) → when polling
   shows it settled, post the deposit journal. If the processor-token path fails, use the
   funding fallback (see Integrations); everything after "transfer created" is unchanged.
2. **Invest:** amount ≤ available cash → allocate legs by target weight → one notional order
   per ticker (reserving cash) → each fill posts a buy journal; cancel/reject/partial
   releases the unused reservation.
3. **Valuation & performance:** ledger balances × documented prices; contributions from
   `deposits`; return via Modified Dietz.
4. **Statements:** monthly figures computed and frozen as v1; `first_viewed_at` set when the
   customer first opens it.
5. **Late dividend (the scenario):** ops submits a custodian dividend report. It is a
   simulated source but still goes through `external_events` + dedupe. That creates a
   correction record and journals with `effective_date` = ex-date / pay date and
   `posted_at` = now. Then **every already-frozen month from the ex-date onward** is
   recomputed (later months' BMV changes too), and each affected month gets a new statement
   version linked to the previous one, the event, the correction, and the ops user.
6. **Reconciliation:** pull Alpaca positions/activities → compare with `customer_cash` and
   `customer_holdings` per ticker, and transactions by external id → items: matched /
   missing_in_ledger / missing_at_custodian / amount_mismatch. Resolving an item produces a
   correction, never a silent edit.

## Integrations

- **Alpaca Broker API sandbox** (`https://broker-api.sandbox.alpaca.markets`). Basic auth
  with key/secret. **Polling is the primary mechanism** for order and transfer status
  (simple and predictable in a demo). Polled status changes still go through ingestion and
  dedupe. Alpaca's SSE event streams are on the cut list. Sandbox fills and transfers are
  simulated by Alpaca and may be delayed.
- **Plaid sandbox** (`https://sandbox.plaid.com`). Test user `user_good` / `pass_good`.
  Plaid is used for bank linking and a **balance check before each deposit**, so it stays
  part of the core workflow even if funding falls back. Verify webhook signatures if
  webhooks are used.
- **Plaid → Alpaca funding (riskiest integration, timebox 1–2h):** `/processor/token/create`
  with processor `alpaca` → Alpaca ACH relationship. First, check whether the Alpaca
  integration must be enabled in the Plaid dashboard.
  **Fallback:** an Alpaca sandbox ACH relationship with test bank details, or a sandbox
  journal from the firm account. Select it with `FUNDING_MODE`, and update the
  live/simulated table in `/AGENTS.md` if it's used.
- Every external call goes through its service client, is written to `integration_log`,
  has a timeout, and maps external payloads to our types at the boundary.
- If a sandbox can't produce an event we need, simulate it through the **same ingestion
  path** and label it `source="simulated:<name>"`. Update the live/simulated table in
  `/AGENTS.md`.

## Auth & security

- Two seeded users (customer, ops); passwords hashed with argon2.
- **JWT in an HttpOnly cookie:** on login the API signs a short-lived JWT (`sub` = user id,
  `role`, `exp`) and sets it as an `HttpOnly; Secure; SameSite=Lax; Path=/` cookie. The
  browser reaches the API through the Vercel `/api` proxy (Vite proxy in dev), so the cookie
  is **first-party** and no CORS is needed. Never switch to `SameSite=None` cross-site
  cookies: Safari blocks them. Logout clears the cookie.
- `require_role("customer" | "ops")` on every route. Customers can only read their own
  account (check ownership, not just role).
- Ops mutations require a non-empty `reason`, and the actor is taken from the JWT, never
  from the request body.

## Environment

`.env.example` must list: `DATABASE_URL`, `JWT_SECRET`, `ALPACA_API_KEY`,
`ALPACA_API_SECRET`, `ALPACA_BASE_URL`, `PLAID_CLIENT_ID`, `PLAID_SECRET`,
`PLAID_ENV=sandbox`, `FUNDING_MODE=plaid_processor|alpaca_direct`.

## Testing priorities

1. **Zero-sum per unit:** every journal balances for USD and each ticker separately, and a
   deliberately unbalanced journal is rejected by the posting function.
2. Modified Dietz with **hand-computed** expected values (a mid-month deposit is not a gain).
3. Balances derived from entries match cached balances.
4. A duplicate external event has a single effect.
5. End-to-end late dividend: v1 preserved, v2 correct, later months re-versioned, links present.
6. Order allocation sums exactly to the invest amount; partial fill and rejection release
   reserved cash.
7. Role and ownership checks on customer and ops routes.

Use Decimal literals in tests. No network in unit tests; fake the integration clients.

## Conventions

- Type hints everywhere; Pydantic schemas for all request/response bodies.
- Wrap "ingest event + post journal + update status" in one DB transaction.
- UTC timestamps (`timestamptz`); business dates (`effective_date`, ex/pay date) as `date`.
- Error responses: `{ "error": { "code": "...", "message": "..." } }`.
