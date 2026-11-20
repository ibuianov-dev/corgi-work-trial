# Corgi Invest · Work Trial, Track 2: Investment App

Customers fund an account, choose one of five model portfolios, invest in it and follow their performance. An
operations team checks the records against the custodian and corrects them, with every change traceable.

- **Live app:** https://corgi-work-trial.vercel.app/
- **Sandbox evidence:** [evidence/](evidence/): the exported integration log ([sandbox-evidence.json](evidence/sandbox-evidence.json): every Alpaca and Plaid call and the signed Plaid webhook, sanitized) and screenshots of the Alpaca and Plaid dashboards. For the current log, sign in as ops → **Integrations** → **Export JSON**.
- **Decision log:** [NOTES.md](NOTES.md) (dated, ends with a walkthrough of the finished app) · **System design:** [initial-system-design.svg](initial-system-design.svg)

## Demo logins

| Role | Email | Password |
|---|---|---|
| Customer | `customer@corgi.demo` | `demo1234` |
| Operations | `ops@corgi.demo` | `demo1234` |

**Plaid sandbox bank** (Cash → Fund from → *Plaid bank · live*): in Plaid Link choose
**Continue without phone number**, pick any bank, then sign in with username **`custom_alex`**
(any password). Its owner is Alex Rivera, matching the Alpaca account holder, so Alpaca approves it.
Without that saved user, use username `user_custom` and paste this as the password:

```
{"override_accounts":[{"type":"depository","subtype":"checking","starting_balance":25000,"meta":{"name":"Demo Checking"},"identity":{"names":["Alex Rivera"]}}]}
```

`user_good` / `pass_good` also works, but its owner isn't Alex Rivera, so Alpaca rejects the bank and
the app falls back to Alpaca's test bank automatically.

## Try the scenario (late dividend)

0. **The demo is shared.** If October already shows a revised return, sign in as ops and click **Reset demo data**
   (top bar) first. A reset also unlinks the Plaid bank, so link `custom_alex` again before trying the bank webhooks.
1. **Customer → Statements:** October 2026 return **2.57%**, already seen by the customer.
2. **Ops → Events:** a late BND dividend (ex-date 2026-10-30, paid 2026-11-05) is already waiting for review.
   To introduce another one yourself, use **Report a custodian dividend…**, e.g. VTI, ex-date 2026-10-28, paid 2026-11-02, 0.85 per share.
3. **Ops → Reconciliation:** cash differs from the custodian by the dividend ($10.17), flagged as missing in our ledger.
4. **Ops → Events:** review the report, enter a reason, confirm. This creates a correction and two journals (ex-date and pay date).
5. **Customer (or Ops) → Statements:** the original **2.57%** stays next to the revised **2.68%**, with the reason and links to the supporting records. Open **How was this calculated?** for the full Modified Dietz breakdown, and click any journal id to see it in the ledger.

Core workflow: **Cash** (link a bank, deposit, see pending vs available) → **Invest** (pick one of five
model portfolios, invest, follow each order to its fill) → **Portfolio** (value, contributions and gain shown
separately) → **Activity** and **Statements**.
Ops also has **Corrections** (audit trail: who, when, why), **Ledger** and **Integrations**. Every event waiting
for review can be applied, settled at the custodian's figures, or dismissed, and any journal can be reversed
from the Ledger, always with a reason. Reconciliation links each unexplained line to the event that resolves it.
**Integrations** shows every external call and webhook, exports them, and can ask the Plaid sandbox to break the
bank login so you can watch the webhook arrive and the customer's **Reconnect bank** button appear.
**Reset demo data** (ops top bar) restores the seeded story.

## Live vs simulated

| Piece | Status |
|---|---|
| Alpaca: customer account opening, ACH bank link, deposits, notional orders, fills, cash/positions for reconciliation | **Live sandbox** (Broker API) |
| Plaid: Link, real-time balance check before each deposit, processor token funding Alpaca | **Live sandbox** |
| Plaid: bank-connection webhooks (login required, access revoked, repaired), signature-verified | **Live sandbox**, confirmed on the deployed app: a signed `ITEM: ERROR` webhook was verified and processed (row 1857 in the [evidence](evidence/sandbox-evidence.json)). Fire one from ops → Integrations after linking a Plaid bank. |
| Seeded October history (deposits, fills, statement v1) | **Simulated**: the sandbox can't backdate activity |
| Late dividend from the custodian | **Simulated**: the sandbox can't produce dividends |
| Prices used for valuation | **Simulated**: fixed, documented price table |
| "Simulated bank" funding option | **Simulated custodian**; pick *Plaid bank · live* to go through the sandboxes |

The UI labels every record: **Live · Alpaca/Plaid sandbox** or **Simulated**.

## Assumptions

- **Scope:** USD only, five model portfolios over the same three funds (Conservative VTI 20 / BND 70 / VXUS 10 · Moderate 40/50/10 · **Balanced 60/30/10**, the default and the debrief's · Growth 65/15/20 · Aggressive 70/10/20). Switching models on the Invest page changes new investments only. No fees, no tax, no withdrawals or rebalancing.
- **Prices:** a fixed, documented table (Oct 6, Oct 23, Oct 31, Nov 18, 2026). Valuation uses the latest close on or before the date.
- **Settlement:** a deposit is pending until the custodian settles it. Pending money isn't investable and isn't in account value. Simulated deposits settle in ~30 s and Alpaca sandbox ACH in ~5 min. Trades post on the fill date (T+1 isn't modeled). Live orders fill only in market hours (9:30–4:00 ET).
- **Business dates** are US Eastern (markets and ACH run on New York time); timestamps are stored in UTC. No holiday calendar or cutoff times.
- **Money:** exact decimals everywhere (never floats), rounded half-up to the cent only when posting cash. Share quantities have 9 decimals.
- **Returns:** monthly Modified Dietz. Deposits are weighted cash flows that count from the end of their settlement day, `w = (days in month − day) / days in month`, so they never count as gains.
- **Dividends** are income on the **ex-date** (accrued until paid). A dividend counts the shares held before the ex-date. If it lands in a month the customer already has a statement for, ops must review it, and applying it creates a new statement version; the original stays.
- **Limits:** minimum investment $10 (every order ≥ $1, Alpaca's minimum), maximum deposit $50,000.

## How it's built

React + Vite + Tailwind/shadcn frontend and a FastAPI (Python 3.12) backend, deployed as **one Vercel
project** (same domain, so the HttpOnly login cookie is first-party), on **Postgres (Supabase)**.

- **Double-entry, append-only ledger:** every journal sums to zero per unit (USD and each ticker), checked by the posting function before anything is stored and covered by tests. The database itself enforces the five ledger accounts and whole-cent USD amounts (a zero-sum trigger is on the cut list). Fixes are reversals or new journals, never edits.
- **Every balance comes from the ledger:** cash, holdings and contributions are sums of entries.
- **Ingestion:** external events are deduplicated on (source, external id); polling the same status twice changes nothing.
- **Concurrency:** a per-account Postgres lock serializes polling and money movement, and a unique index allows one fill journal per order.
- **Idempotency keys** on deposits, investments and corrections: a retried request replays the stored response instead of moving money twice. For orders, the key is also Alpaca's `client_order_id`.
- **Reconciliation** compares our ledger with the custodians' own records (cash, positions, each transaction). Differences are resolved through corrections that record who, when and why.
- **Tests:** backend tests on a real Postgres (`make test`), covering zero-sum journals, Modified Dietz against hand-computed values, dedupe, the late-dividend flow, ops corrections and reversals (and the statements pages after them), Plaid webhook signatures, concurrency, idempotency and a database that's behind the code. No network in tests.
- **Deploys don't migrate:** run `cd backend && uv run alembic upgrade head` against Supabase before pushing a schema change. Until then `/api/health` returns 503 and pages say the database needs a migration instead of failing with a bare error.

## Known gaps

- **No month-end close.** Statements are frozen by the seed (October only), and nothing freezes November or later. November hasn't ended (and the price table stops at Nov 18), so there's nothing honest to close yet. In production a Vercel Cron call on the 1st (or freezing a month on its first read after it ends) would create v1 with the same `freeze_month` that corrections use for new versions.
- **Deposits at Alpaca aren't idempotent end to end:** its transfers API takes no client id. A crash right after Alpaca accepts a deposit leaves an orphan transfer. Reconciliation flags it, ops imports it for review and records it with a reason.
- **Live fills are valued at the documented price table.** Alpaca sandbox orders fill at real market prices, so a live buy can show a small gain or loss that comes from the price table, not the market. Kept on purpose: the seeded history and the debrief figures need fixed, reproducible prices, and real closes would have to replace the whole table at once (mixing them would revalue the seeded shares).
- **No holiday calendar or cutoff times.** In production, dates would come from the custodian and a market calendar.
- **TWR isn't computed** (Modified Dietz needs no daily valuations). There are no database triggers for append-only. Alpaca status is polled when a page loads, at most once every 5 seconds per account (Alpaca has no webhooks, and its event streams need an always-on worker); Plaid uses webhooks.
- **"Reset demo data"** (ops only) wipes our database and empties the Alpaca sandbox account as best it can: open orders and in-flight deposits are canceled, positions are sold (only fills in market hours) and leftover cash moves to the firm account. The sandbox keeps past transfers and fills forever, so reconciliation ignores Alpaca activity created before the last reset. A position that couldn't be sold yet (market closed) still shows until its sale fills.
- **Sandbox-only:** Plaid access tokens are stored as-is (production would encrypt them), and Alpaca uses legacy API keys.

## Run locally

```bash
# backend
cd backend && cp .env.example .env     # fill in Supabase + sandbox keys
uv sync && uv run alembic upgrade head
uv run python -m backend.integrations.alpaca_setup   # once: opens the demo Alpaca account
uv run backend                                       # API on :8000, seeds an empty database

# frontend (proxies /api to :8000)
cd frontend && npm install && npm run dev

# tests (local Postgres, never Supabase)
docker run -d --name corgi-test-db -e POSTGRES_PASSWORD=test -e POSTGRES_DB=corgi_test -p 54329:5432 postgres:17-alpine
cd backend && uv run pytest

# from the repo root
make format   # ruff (backend) + Prettier (frontend)
make check    # formatting, lint and types for both, without changing files
make test     # backend tests
```

More detail: [backend/README.md](backend/README.md) · [frontend/README.md](frontend/README.md) · [AGENTS.md](AGENTS.md)
