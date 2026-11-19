# AGENTS.md — Corgi Work Trial (Track 2: Investment App)

Guidance for AI coding agents working in this repo. Read this first, then the
`AGENTS.md` in whichever subfolder you are touching (`backend/`, `frontend/`).

## What we are building

A 48-hour work-trial investing platform. Graded on: understanding of the financial
problem (30), working app (25), sandbox integrations (20), live debrief (15),
engineering judgment (10). **Correct, explainable money beats feature count.**

**Roles**
- **Customer**: links a bank, deposits, invests in one model portfolio, views portfolio,
  performance, transaction history and monthly statements.
- **Operations reviewer**: reviews events, reconciles our ledger against the custodian
  (Alpaca), applies corrections with a reason, sees impact and audit trail.

**Core workflow (from the brief)**
1. Open account → record deposit → show when money becomes *available to invest*.
2. Invest in the model portfolio → track each order to completion → update cash + holdings.
3. Value holdings; show **balance, contributions, and investment performance separately**.
   Deposits must never appear as investment earnings.
4. Transaction history + a monthly account view a customer can understand.
5. Ops compares cash/holdings/transactions with external records, finds discrepancies,
   and every correction is traceable to its source and the person who applied it.

**The debrief scenario (must work flawlessly)**
A customer has already seen their monthly return. The custodian then reports a dividend
whose ex-date falls in that month. Ops applies it → ledger and figures update → the
**originally seen return stays visible next to the revised one**, with links to the
supporting records. We will be asked to show *how the app arrived at a particular amount*.

## Repo layout

```
/AGENTS.md          ← you are here (global rules)
/NOTES.md           ← dated decision log (graded deliverable, owned by the human)
/initial-system-design.svg
/backend/           ← API (see backend/AGENTS.md)
/frontend/          ← web app (see frontend/AGENTS.md)
```

## Architecture in one paragraph

One FastAPI monolith serves both roles. Auth is a **JWT in an HttpOnly cookie**, and every
route checks the role. A shared core holds three pieces: a **double-entry, append-only
ledger**, a **versioned returns engine** (Modified Dietz, monthly), and an **ingestion
layer** that normalizes and dedupes external events. Integrations are Alpaca Broker API
(sandbox) for accounts, transfers, orders, positions and activities, and Plaid (sandbox)
for bank linking and balance checks. PostgreSQL (Supabase) is the single source of truth.

**Deployment:** frontend on Vercel, API on Render. Vercel proxies `/api/*` to Render, so the
browser only ever talks to one site: the auth cookie is first-party and production needs no
CORS. The Vite dev server proxies `/api` the same way, so local matches production.

## Non-negotiable financial invariants

Any change that would violate one of these is wrong, even if tests pass.

1. **No floats for money, quantities, prices or rates.** Postgres `NUMERIC`, Python
   `Decimal`, JSON as **strings**. The frontend never does money arithmetic.
2. **Double-entry, zero-sum per unit.** Every journal sums to zero separately for USD and
   for each ticker (shares aren't dollars). Enforced by the posting function inside the DB
   transaction and covered by a test.
3. **Ledger is append-only.** Never `UPDATE` or `DELETE` ledger rows. Mistakes are fixed
   with new, linked journals (reversal + replacement).
4. **Every balance is derivable from the ledger.** Cash, holdings and contributions must be
   reproducible by summing entries. Stored balances are caches, not truth.
5. **Idempotent ingestion.** External events are unique on `(source, external_id)`. The
   same event delivered twice changes balances once.
6. **Returns are versioned, never overwritten.** A statement the customer saw is a frozen
   snapshot. A correction creates a new version that points to the old one, the
   triggering event, the ops user, and a reason.
7. **External flows are not performance.** Deposits are weighted cash flows in the Modified
   Dietz formula, never gains.
8. **Traceability.** Every journal links to its origin (external event, order fill, or
   correction + `created_by` + `reason`).
9. **Dividends are attributed by ex-date.** Income is recognized on the ex-date (owed by
   the custodian until paid); cash arrives on the pay date.

## Ledger accounts (keep it this small)

`customer_cash`, `customer_holdings`, `custodian_clearing`, `dividend_income`, `deposits`.
Postings and enforcement are specified in `backend/AGENTS.md`. Ask before adding an account.

## Glossary (use these terms consistently in code and UI)

| Term | Meaning |
|---|---|
| Contribution | Settled deposits (withdrawals are out of scope). Never counted as gain. |
| Pending deposit | Initiated, not yet settled. Not investable, not in account value yet. |
| Available cash | `customer_cash` minus cash reserved by open orders. Investable. |
| Market value | Σ (quantity × price) for holdings, using the documented price table. |
| Accrued dividend | Ex-date has passed, not yet paid. Part of account value. |
| Account value | Customer cash + market value + accrued dividends. |
| Investment gain | Change in account value minus net contributions over the period. |
| Modified Dietz return | `(EMV − BMV − CF) / (BMV + Σ wᵢ·CFᵢ)` for one calendar month. |
| Ex-date / pay date | Dividend entitlement date / cash payment date. |
| Statement version | Frozen monthly figures. v1 = what the customer saw; v2+ = revisions. |
| Discrepancy | A difference between our ledger and the custodian's records. |

## Decisions made (each must have a dated entry in `NOTES.md`)

| Decision | Choice | Why |
|---|---|---|
| Return method | **Modified Dietz, monthly** | Weights each deposit by how long it was invested, so deposits aren't earnings. Needs only start/end values and cash flows, with no daily pricing. A late dividend changes the period's ending value, so we store a new return version. TWR is more accurate but needs daily valuations, which is too much for 48 hours. |
| Rounding | **ROUND_HALF_UP to the cent, only when posting cash** | Never round in intermediate math. |
| Precision | Cash `NUMERIC(18,2)`, quantities `NUMERIC(18,9)`, prices `NUMERIC(18,6)`, returns as a ratio (shown as %) | Check Alpaca's fractional-share precision before locking the 9. |
| Model portfolio | **VTI 60% / BND 30% / VXUS 10%** | BND pays monthly, so a late monthly dividend is realistic. |
| Ledger | Double-entry, 5 accounts, zero-sum per unit | Answers "where did the money go?" straight from the ledger. |
| Auth | JWT in an HttpOnly cookie | The JWT is the signed credential; the cookie is how the browser stores and sends it. |
| Deployment | Vercel proxies `/api/*` to Render | Safari blocks third-party cookies, and `vercel.app` / `onrender.com` are always different sites, so a cross-site cookie could lock reviewers out. Fallback: FastAPI serves the built frontend as one deploy. |
| Status updates | Polling Alpaca | Simple and predictable in a demo. SSE is on the cut list. |
| Funding | Plaid → Alpaca processor token, timeboxed to 1–2h | Riskiest integration. Fallback is in the live/simulated table. |

## Still open (ask the human, don't decide silently)

- Modified Dietz cash-flow timing convention (proposal in `backend/AGENTS.md`).
- The documented price table: which dates and values are used for valuation.
- Settlement assumptions shown to the customer (deposit settlement time; trades posted at fill).

## Build order (vertical slice first; don't build in breadth)

1. Scaffold, auth, seed data, and a **deployed skeleton** with the `/api` proxy working.
   Deploy early, not at hour 46.
2. Ledger + posting function with the per-unit zero-sum check and its test.
3. Deposit → pending → available cash (Plaid → Alpaca, or the fallback once the timebox ends).
4. Invest → orders → fills (polling) → holdings.
5. Valuation, Modified Dietz, statement v1.
6. Late dividend → correction → v2 next to v1, with the "how was this calculated?"
   breakdown. **The core slice is now complete: record the demo video here.**
7. Reconciliation (on-demand diff) and the ops event feed.
8. Polish, sandbox evidence export, README.

Don't start a step until the previous one works end to end. If the schedule slips, cut
from the list below before touching steps 1–6.

## Cut list (cut in this order)

1. SSE event streams → polling only.
2. Recomputing any version from the ledger via a `knowledge_cutoff` → the input snapshot
   stored on each statement version already preserves v1.
3. Database triggers (zero-sum, append-only) → the posting-function check and its test.
4. Persisted reconciliation runs/items → compute the diff on demand.
5. A separate `audit_log` table → corrections and journals already record who, when, and why.

**Never cut:** Decimal money, the zero-sum check, event dedupe, v1 kept next to v2, the
"how was this calculated?" breakdown, and an accurate live/simulated table.

## Live vs simulated (keep this table accurate; it goes in the README)

| Piece | Status |
|---|---|
| Alpaca: customer account opening (`alpaca_setup`, fictional KYC) + ACH bank link (test bank) | **Live sandbox** |
| Alpaca: deposits (ACH transfers), status by polling | **Live sandbox** |
| Alpaca: notional market orders, fills/partials/cancels by polling | **Live sandbox** (fills during market hours only) |
| Alpaca: cash, positions, completed transfers and fills for reconciliation | **Live sandbox** |
| Seeded October history (deposits, fills, statement v1) | **Simulated**: the sandbox can't backdate |
| Late dividend from the custodian | **Simulated**: ops-submitted custodian report (sandbox can't produce dividends) |
| Asset prices for valuation | **Simulated**: fixed, documented price table |
| Plaid: bank linking (Link) + real-time balance check before every deposit | **Live sandbox** |
| Plaid → Alpaca processor token → ACH relationship | **Live sandbox**. Alpaca checks the bank owner's name: link the "Alex Rivera" sandbox user. Other users (e.g. `user_good`) are rejected, and the app falls back to Alpaca's test bank automatically |

Update this table whenever something moves between live and simulated.

## Working rules for agents

- **Scope discipline.** One model portfolio, USD only, no fees, no tax, no withdrawals or
  rebalancing unless the human asks. Don't add services, queues, or microservices.
- **Ask before** changing the ledger accounts, the data model of journals, statements, or
  events, or anything under "Still open".
- **Decision log.** When you make an assumption that affects the build, tell the human and
  propose a one-to-three sentence dated entry. Don't edit `NOTES.md` unless asked.
- **Secrets.** Never commit keys. Use `.env` (gitignored) and keep `.env.example` current.
  Sandbox credentials only. Never call production Alpaca/Plaid endpoints.
- **Data.** Fictional customers only. Seed data must be reproducible.
- **Explainability.** Any number shown to a user should be traceable to rows an ops user
  can open. Prefer designs that make "how did we get this amount?" a single click.
- **Integration evidence.** Log external requests/events (sanitized) so we can export
  sandbox evidence for the submission.
- Keep diffs small and focused. Write tests for anything touching money.
