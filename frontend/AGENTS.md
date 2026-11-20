# frontend/AGENTS.md

React SPA for both roles. Read `/AGENTS.md` first. The backend owns all financial logic;
the frontend's job is to make the numbers **understandable and explainable**.

## Stack

- React + TypeScript + Vite
- Tailwind CSS + shadcn/ui (add components with the shadcn CLI, don't hand-copy)
- React Router for routing, TanStack Query for server state
- react-plaid-link for Plaid Link (sandbox)
- `npm` for packages

**API access is always same-origin at the relative path `/api`.** In dev, Vite's
`server.proxy` forwards `/api` to `http://localhost:8000`. In production, the rewrite in
the root `vercel.json` sends `/api/*` to the FastAPI function (`api/index.py`) on the same
domain. Never hardcode an absolute API URL. A different host would make the cookie
third-party, and Safari blocks those. Only `VITE_*` vars reach the browser, so never put
secrets in them.

Routes: `/login`, `/app/*` (customer), `/ops/*` (ops). Redirect after login by role.

## Layout

```
frontend/
  vite.config.ts              `@` → src/, dev proxy /api → :8000
  components.json             shadcn CLI config
  .prettierrc.json            Prettier: no semicolons, double quotes, 120 cols (Markdown excluded)
  src/
    main.tsx                  React root
    App.tsx                   QueryClient (401 → /login), router, role-guarded Shell + top nav bar
    index.css                 Tailwind v4 + shadcn theme tokens (Corgi palette: stone, deep green; Inter)
    api/
      http.ts                 fetch wrapper: same-origin /api, credentials, ApiError, Idempotency-Key
      types.ts                response types (mirror backend api/schemas.py); money is always string
      hooks.ts                one TanStack Query hook per endpoint; all refetch/polling rules live here
    components/
      ui/                     shadcn primitives (added with the shadcn CLI)
      Brand.tsx               Corgi mark + "Corgi Invest" wordmark (favicon: public/favicon.svg)
      shared.tsx              source badges, live/simulated legend, loading/error/empty states
      StatementCard.tsx       original vs revised return + "How was this calculated?" (both roles)
      LinkBankButton.tsx      Plaid Link (sandbox); `reconnect` = update mode for the current bank
    lib/
      format.ts               display-only formatting: currency, percent, signs
      useIdempotencyKey.ts    one key per user action, kept across retries
      refs.ts                 record ids (J-, E-, C-) → links to the supporting record (ops)
      roles.ts                home route per role
      useScrollToHash.ts      scroll to and flash #record after navigation
      utils.ts                cn()
    pages/
      Login.tsx               /login
      customer/               /app/*: Portfolio, Cash, Invest, Activity, Statements
      ops/                    /ops/*: Events, Corrections, Statements, Reconciliation, Ledger,
                              Integrations (+ ReportDividendCard on Events,
                              PlaidWebhooksCard on Integrations)
```


## Money display rules

- The API sends decimals as **strings**. Keep them as strings (`type Money = string`).
  Never `parseFloat` for math, and never sum or subtract in the browser. If a total is
  needed, the API returns it.
- Format with `Intl.NumberFormat("en-US", { style: "currency", currency: "USD" })` only at
  render time.
- Returns arrive as **ratio strings** (`"0.01234567"`); display as a percent with 2 dp
  (`1.23%`). Label them "Monthly return (Modified Dietz)".
- Use tabular numerals (`tabular-nums`) and right-align numeric columns.
- Show signs and colors for gains/losses, but never rely on color alone (use +/− and labels).

## UX rules that map to grading

- **Separate the figures:** account value, contributions, and investment gain/return are
  distinct, labeled cards. A deposit must visibly raise contributions, not gains.
- **Cash states are explicit:** pending deposits vs available cash, with the "available
  from" date.
- **Bank connection is explicit:** when the bank connection is `needs_reconnect` or
  `revoked`, Cash says so in plain words, disables Plaid deposits with the reason, and offers
  **Reconnect bank** (Plaid Link update mode) or **Link a bank** (when revoked). A pending
  disconnect shows "Reconnect before <date>" without blocking anything.
- **Order lifecycle is visible:** status badges (pending / partially filled / filled /
  rejected / canceled) and the resulting cash + holdings change.
- **Revised returns:** a statement shows the **original return the customer saw** and the
  **revised return** side by side, with "Revised on <date>: <reason>" and a link to the
  supporting records. Never hide or replace v1.
- **"How was this calculated?":** every key number (return, balance, contribution, holding
  value) has an expandable breakdown from an API endpoint. For returns that means the
  Modified Dietz inputs (BMV, EMV, each deposit with its weight, accrued dividends, prices
  used) and links to the ledger entries. This is what we demo in the debrief.
- **Source badges:** mark data as `Alpaca sandbox`, `Plaid sandbox`, or `Simulated` so
  reviewers can see what's live. On ops event rows, also show how the event arrived
  (`webhook`, `polled`, or `ops report`).
- Ops mutations require a reason field and a confirm step; show the actor and timestamp
  afterwards.
- Every list has empty, loading, and error states. Keep copy plain; the customer is not a
  finance expert.

## How status reaches the screen

Webhooks update the server, not the browser. A screen learns about a change by refetching.
`hooks.ts` polls only while something is in flight (open orders, pending deposits, a bank
awaiting Alpaca approval), and TanStack refetches on window focus. Don't add websockets or
SSE. Don't add polling for the Plaid bank connection either: it changes rarely and shows up
on the next fetch.

## Auth

- Auth is a **JWT in an HttpOnly cookie** set by the API. Because of the `/api` proxy it is
  a first-party cookie. The frontend never reads, stores, or sends the token itself; the
  browser does.
- All requests use `credentials: "include"`. A 401 response redirects to `/login`.
- Get the current user and role from an API endpoint (e.g. `/me`), not by decoding the JWT.
- Role guards are **UX only**; the backend enforces access.
- Demo credentials live in the root README, not in the code.

## Conventions

- Functional components + hooks; colocate a feature's components, hooks, and types.
- One TanStack Query hook per endpoint; invalidate the affected queries after mutations
  (e.g. a correction invalidates statements, portfolio, and history).
- Type API responses explicitly; money fields are always `string`.
- Use shadcn primitives (Card, Table, Badge, Dialog, Tabs) before writing custom UI.
- Fictional data only; no real names, banks, or account numbers in fixtures.
