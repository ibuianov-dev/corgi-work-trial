# backend/AGENTS.md

FastAPI monolith for the investment app. Read `/AGENTS.md` first; its financial
invariants apply here and are enforced here.

## Stack

- Python 3.12 (Vercel's Python runtime), FastAPI, Pydantic v2 (+ pydantic-settings for `.env` config)
- SQLAlchemy 2.1 (typed ORM) + Alembic migrations, psycopg 3
- PostgreSQL on Supabase: the **transaction pooler** (`DATABASE_URL`, port 6543) for the
  app, the **direct/session** string (`DATABASE_URL_DIRECT`) for migrations
- argon2-cffi for password hashing. PyJWT for the session JWT (HS256) and for Plaid
  webhook JWTs (ES256, which needs PyJWT's `crypto` extra)
- httpx for Alpaca/Plaid HTTP (or official SDKs, wrapped, see Integrations)
- pytest for tests; ruff for lint/format; `uv` for packages. Vercel installs from
  `/requirements.txt`, so re-export it after any dependency change (command at its top).

## Layout

```
backend/
  pyproject.toml, uv.lock     dependencies (uv); runtime deps are exported to /requirements.txt
  .env.example                every setting, with dev defaults (keep it current)
  alembic.ini, migrations/    Alembic; runs over DATABASE_URL_DIRECT, never the pooler
  src/backend/
    main.py                   app factory, routers, error handlers; seeds an empty DB on boot
    config.py                 settings from .env; refuses non-sandbox Alpaca URLs
    money.py                  Decimal helpers; the only module that rounds
    clock.py                  now() in UTC; business dates in US Eastern
    models.py                 tables (SQLAlchemy 2, dataclass-mapped) + NormalizedEvent
    store.py                  one session + one transaction per request; per-account advisory lock
    auth.py                   argon2, JWT cookie, role and ownership guards
    errors.py                 ApiError → {"error": {"code", "message"}}
    idempotency.py            Idempotency-Key: store and replay money-moving responses
    ingestion.py              normalize → dedupe (source, external_id) → dispatch; Alpaca + sim polling
    services.py               use cases called by routes: the only callers of integration clients
                              (besides ingestion polling); webhook side effects live here too
    runtime.py                wiring: clients, integration_log writer, demo reset and seeding
    seed.py                   reproducible demo story, replayed through the real code paths
    domain/                   pure logic (no HTTP, no SDKs): ledger, valuation, returns,
                              funding, orders, dividends, reconciliation, corrections
    integrations/
      alpaca.py               Broker API client; Alpaca JSON → NormalizedEvent
      plaid.py                Plaid client: Link, balance, processor token;
                              webhook verification + webhook → NormalizedEvent
      custodian.py            which custodian an account uses (Alpaca or simulated)
      fake_broker.py          simulated custodian: seeded October history, dividends
      alpaca_setup.py         one-time CLI: opens the demo customer's sandbox account
    api/
      auth_routes.py          /api/auth/login, /api/auth/logout, /api/me
      customer.py             /api/portfolio, orders, transactions, statements, deposits, invest
      banking.py              /api/plaid/link-token, /api/plaid/exchange, /api/bank/simulated
      ops.py                  /api/ops/* events (+ resolve / apply), journals/{id}/reverse,
                              corrections, reconciliation (+ import), ledger, integration-log,
                              statements, custodian/dividends (ops plays the custodian)
      dev.py                  /api/dev/* reset (ops), fire a sandbox Plaid
                              webhook; only with ENABLE_DEV_ROUTES
      webhooks.py             POST /api/webhooks/plaid: no cookie, signature-verified
      schemas.py              request/response bodies; mirrors frontend/src/api/types.ts
      presenters.py           records → response schemas for views that join several records
  tests/                      pytest on a local Postgres in Docker (never Supabase); no network:
                              Alpaca and Plaid are in-memory fakes. test_migrations.py keeps
                              store.SCHEMA_REVISION equal to the newest migration
```


## Architecture principles

- **Layering:** HTTP routes → domain logic → persistence. Domain logic is pure: no FastAPI,
  no HTTP clients, no SDK objects. It takes plain data and a DB session and is
  unit-testable without network.
- **Integration clients** (one thin client per service) are called only from routes and
  ingestion, never from domain logic.
- **Ingestion** normalizes every external payload into our own event type, dedupes it, then
  dispatches to domain logic, all inside one DB transaction. Webhook, polled and simulated
  events all take this path.
- **Inbound webhooks** get one route per provider under `/api/webhooks/<provider>` (only
  Plaid today). The route verifies the signature on the raw body before parsing anything,
  then records and applies the event in one transaction and returns 200. No queue and no
  background worker: the work is small enough to finish inside the provider's timeout.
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

## Model portfolios

Five models in `domain/orders.MODELS`, all over VTI / BND / VXUS (the price table's funds):
Conservative 20/70/10, Moderate 40/50/10, **Balanced 60/30/10** (default; the seeded customer
and every debrief figure), Growth 65/15/20, Aggressive 70/10/20. `accounts.model_id` holds the
customer's choice; `invest` splits by it. Switching (`POST /api/portfolio/model`) moves no money
and doesn't rebalance; open orders keep their split. Keep every weight ≥ 10% (a $10 minimum
then gives every leg ≥ $1; `tests/test_models.py` checks). A new fund needs prices in the
table first. All three are `fractionable` at Alpaca. BND pays monthly dividends, which is the
basis of the late-dividend scenario.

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
- **wᵢ = (CD − Dᵢ) / CD**, where CD = days in the month. Decided: flows happen at end of
  day and Dᵢ = day-of-month of settlement, so a deposit settled on day 1 of a 30-day month has
  weight 29/30.
- **CF comes from entries in the `deposits` account**, whatever the journal kind (settlement,
  correction or reversal), dated by effective date. Never select journals by `kind` for money:
  a reversal has its own kind, and a kind filter turns a reversed deposit into a fake loss.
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
- `bank_links` (plaid item/account ids, processor token ref; no raw tokens in logs).
  Bank connection: `connection` (`ok | needs_reconnect | revoked`), `connection_error`
  (Plaid's code) and `disconnect_at`, set by webhooks and the deposit backstop
- `transfers` (alpaca transfer id, amount, status, initiated_at, settled_at, expected availability)
- `external_events` (id, **source**, **external_id**, type, payload jsonb, occurred_at,
  received_at, processed_at, status), `UNIQUE(source, external_id)`
- `ledger_journals`, `ledger_entries` (see Ledger)
- `orders` / `order_fills` (client_order_id = our id for idempotency, alpaca_order_id,
  status: new → accepted → partially_filled → filled | canceled | rejected)
- `prices` (symbol, date, close, source): documented, fixed for the trial
- `statements` (account_id, period, version, figures + inputs snapshot, computed_at,
  first_viewed_at, supersedes_id, correction_id). Immutable; a revision is a new row.
- `corrections` (id, type, event_id, created_by, reason, created_at, journal_ids, statement_changes).
  Types: `late_dividend`, `dividend_custodian_amount`, `accepted_deposit(_amount)`, `dismissed`,
  `reversal` (no event: started from the ledger). Logic in `domain/corrections.py`; every
  correction needs a reason and re-versions the frozen months it touches
- Reconciliation: computed on demand first. *Cut list:* persisted `reconciliation_runs` /
  `reconciliation_items`.
- Audit: corrections and journals already record who, when, and why. *Cut list:* a
  separate `audit_log` table.
- `integration_log` (direction `out` for our calls / `in` for webhooks, service, endpoint,
  status, sanitized body, at): the source of our sandbox evidence

## Core flows

1. **Deposit:** Plaid Link → processor token → Alpaca ACH relationship (approved
   asynchronously, polled) → per deposit: bank connection must be `ok` → Plaid balance check
   → transfer created (pending, with its expected availability) → when polling shows it
   settled, post the deposit journal. If the processor-token path fails, use the funding
   fallback (see Integrations); everything after "transfer created" is unchanged.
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
   missing_in_ledger / missing_at_custodian / amount_mismatch. Each missing line links to the
   event that explains it; an Alpaca activity we never received can be imported as an event.
   Resolving it (apply, accept the custodian's figures, or dismiss) or reversing a journal
   produces a correction, never a silent edit.
7. **Bank connection (Plaid webhooks):** Plaid reports a problem with the item → verified
   webhook → event recorded → item re-read → bank connection status set → the customer
   sees "Reconnect your bank" and Plaid deposits are refused until Link update mode repairs
   it. No money moves, so no journals.

## Integrations

- **Alpaca Broker API sandbox** (`https://broker-api.sandbox.alpaca.markets`). Basic auth
  with key/secret. **Alpaca has no webhooks.** Its push channel is SSE event streams, which
  need a held-open connection that a Vercel function can't keep. So **status is polled on
  read** (`services.sync` → `ingestion.poll_alpaca`). Only our pending transfers, open
  orders and pending ACH relationships are looked up, so a quiet account makes no calls.
  Open orders come from one list call, not one call per order. Alpaca is asked at most once
  per account every 5 s (`sync_cursors.alpaca_polled_at`), since a page refreshes several
  queries at once; invest and reconciliation pass `fresh=True` and always ask.
  Polled status changes go through ingestion and dedupe like any other event. Don't build
  an Alpaca webhook receiver; SSE stays on the cut list. The sandbox simulates fills and
  transfers: orders fill in market hours only, ACH deposits take about 5 minutes.
- **Plaid sandbox** (`https://sandbox.plaid.com`). Demo bank user `custom_alex` (owner
  Alex Rivera, so Alpaca approves the processor token). `user_good` / `pass_good` also
  links, but Alpaca rejects it and the app falls back to the test bank. Plaid is used for
  bank linking, a **real-time balance check before each deposit** (a synchronous call,
  because the deposit needs a yes/no now), and **webhooks for the bank connection** (see
  Webhooks below). It stays part of the core workflow even if funding falls back.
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

### Webhooks (Plaid)

Plaid tells us when a linked bank stops working. Without webhooks we only find out when a
deposit's balance check fails.

- **Receiver:** `POST /api/webhooks/plaid` (`api/webhooks.py`). No cookie and no
  `require_role`: the signature is the authentication. The URL comes from
  `PLAID_WEBHOOK_URL` and is passed as `webhook` in `/link/token/create`. A bank linked
  before it was set has no webhook: link it again (`/item/webhook/update` would also work, but
  isn't wired up).
- **Verify before parsing** (in `integrations/plaid.py`): the `Plaid-Verification` header
  is a JWT. Require `alg = ES256`. Fetch the key for its `kid` with
  `/webhook_verification_key/get`, cache keys by `kid`, and skip keys whose `expired_at`
  has passed. Check the signature, reject if `iat` is more than 5 minutes old, and compare
  the SHA-256 of the **raw request bytes** with the `request_body_sha256` claim in constant
  time. Hash `await request.body()` exactly, because re-serialized JSON won't match. Any
  failure → 401 and nothing recorded except the `integration_log` line.
- **Guard the key lookup** (each unknown `kid` costs a Plaid call): before looking one up,
  the unsigned claims must already be fresh and match the body; `kid`s Plaid rejected are
  remembered for 10 minutes; and an unknown `kid` is looked up at most once per 10 s.
  Anything over that gets **429 + `Retry-After`**, which Plaid honors, so a real webhook
  signed with a newly rotated key is delayed, not lost. There is no shared webhook secret:
  Plaid signs with its private key and we verify with its public key.
- **Map at the boundary** to our event types:

| Plaid webhook | Our event type | Effect |
|---|---|---|
| `ITEM: ERROR` (e.g. `ITEM_LOGIN_REQUIRED`) | `bank.item_error` | status `needs_reconnect`, with Plaid's error code |
| `ITEM: USER_PERMISSION_REVOKED`, or `ITEM: USER_ACCOUNT_REVOKED` for our linked account | `bank.access_revoked` | status `revoked`; the customer must link a bank again |
| `ITEM: LOGIN_REPAIRED` | `bank.login_repaired` | status `ok` if the re-read shows no error |
| `ITEM: PENDING_DISCONNECT` | `bank.pending_disconnect` | stays `ok`; store `disconnect_time`, show "reconnect before <date>" |
| `AUTH: DEFAULT_UPDATE` | `bank.numbers_changed` | `pending_review`: ops checks the Alpaca ACH relationship |
| anything else | `bank.notice` | recorded only |

- **Duplicates and order:** Plaid webhooks have no event id, and Plaid guarantees neither
  uniqueness nor order. Use `external_id` = `<item_id>:<body SHA-256>`, so an exact retry
  only bumps `deliveries`. Set the status from Plaid's *current* answer (`/item/get`: the
  item's `error`, or the call's own error), never from the order webhooks arrived in.
  Re-read on repeat deliveries too. It's harmless, and it keeps an identical later webhook
  (a second login error after a repair) from being lost. Revocation is the one exception:
  `USER_PERMISSION_REVOKED` (or `USER_ACCOUNT_REVOKED` for our `account_id`) sets `revoked`
  from the webhook itself, and it sticks until a bank is linked again. The only other payload
  field used directly is `disconnect_time`.
- **Where the work runs:** the re-read needs the Plaid client, so it lives in `services`
  and `domain` stays pure. The event still goes through `ingest`, so dedupe and the ops
  event feed work as for every other source. It all runs in one transaction under the
  account lock. **No Plaid webhook moves money**, so never post a journal from one.
- **Responses:** return 200 after commit, duplicates included. Return 401 for a bad
  signature and 400 for a malformed body; Plaid doesn't retry those. 429 (throttled key
  lookup) is the one 4xx Plaid does retry. An `item_id` we don't
  know (e.g. linked before a demo reset) gets an `integration_log` line and 200, so Plaid
  stops retrying. Our own failures (DB, the Plaid re-read) return 5xx so Plaid retries
  (first after 30 s, each delay 4× the last, for up to 24 h). Answer within **10 s** or
  Plaid counts it as failed: one cached key lookup, one `/item/get`, one transaction.
- **Backstop:** when the per-deposit balance check gets an item error from Plaid, it sets
  the same status. A missed webhook then costs latency, not correctness. With
  `PLAID_WEBHOOK_URL` unset (local dev without a tunnel), this is the only path.
- **Reconnect:** `/api/plaid/link-token` creates a token with the item's `access_token`
  (Link **update mode**). On success, re-read the item. There is no token exchange, because
  update mode keeps the same access token.
- **Public URL:** point `PLAID_WEBHOOK_URL` at the **production** domain. Vercel preview
  URLs sit behind Deployment Protection and reject Plaid's POSTs. Locally, leave it empty
  or expose port 8000 through a tunnel.
- **Evidence and demo:** log every delivery, accepted or rejected, to `integration_log`
  with `direction="in"`, the webhook type/code and the verification result (never the JWT
  itself). An ops-only dev route (`POST /api/dev/plaid/webhook`) calls `/sandbox/item/reset_login` (→ `ITEM: ERROR`
  `ITEM_LOGIN_REQUIRED`) or `/sandbox/item/fire_webhook` (`LOGIN_REPAIRED`,
  `USER_PERMISSION_REVOKED`, `PENDING_DISCONNECT`, …). Plaid then calls the real receiver,
  so the demo exercises verification end to end.

## Auth & security

- Two seeded users (customer, ops); passwords hashed with argon2.
- **JWT in an HttpOnly cookie:** on login the API signs a short-lived JWT (`sub` = user id,
  `role`, `exp`) and sets it as an `HttpOnly; Secure; SameSite=Lax; Path=/` cookie. The
  browser reaches the API through the Vercel `/api` proxy (Vite proxy in dev), so the cookie
  is **first-party** and no CORS is needed. Never switch to `SameSite=None` cross-site
  cookies: Safari blocks them. Logout clears the cookie.
- `require_role("customer" | "ops")` on every route except `/api/webhooks/*`, which carry
  no cookie and authenticate by the provider's signature (see Webhooks). Customers can only
  read their own account (check ownership, not just role).
- Ops mutations require a non-empty `reason`, and the actor is taken from the JWT, never
  from the request body.

## Environment

`.env.example` must list: `DATABASE_URL`, `JWT_SECRET`, `ALPACA_API_KEY`,
`ALPACA_API_SECRET`, `ALPACA_BASE_URL`, `PLAID_CLIENT_ID`, `PLAID_SECRET`,
`PLAID_ENV=sandbox`, `FUNDING_MODE=plaid_processor|alpaca_direct`, and (with webhooks)
`PLAID_WEBHOOK_URL`: the public HTTPS URL of `/api/webhooks/plaid` on the production
domain, or empty to turn webhooks off. `.env.example` is the complete list (database
strings, Alpaca account ids, dev and simulation switches).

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
8. Webhooks: a missing or bad signature, a stale `iat` or a body-hash mismatch → 401 and no
   event. The same delivery twice → one event with `deliveries = 2`. Out-of-order deliveries
   (`LOGIN_REPAIRED` before `ERROR`) end in Plaid's current state. A `needs_reconnect` bank
   refuses deposits. Sign test JWTs with a P-256 key that the fake Plaid serves.
9. Corrections: each resolve action and a reversal need a reason, post only new journals,
   re-version frozen months, and can't run twice; a disputed dividend never breaks the sync.

Use Decimal literals in tests. No network in unit tests; fake the integration clients.

## Conventions

- Type hints everywhere; Pydantic schemas for all request/response bodies.
- Wrap "ingest event + post journal + update status" in one DB transaction.
- UTC timestamps (`timestamptz`); business dates (`effective_date`, ex/pay date) as `date`.
- Error responses: `{ "error": { "code": "...", "message": "..." } }`.
