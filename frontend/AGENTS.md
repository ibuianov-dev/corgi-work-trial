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
`server.proxy` forwards `/api` to `http://localhost:8000`. In production, a Vercel rewrite
in `vercel.json` forwards `/api/:path*` to the Render API. Never hardcode the Render URL in
client code or call it directly; that would make the cookie third-party, and Safari blocks
those. Only `VITE_*` vars reach the browser, so never put secrets in them.

Routes: `/login`, `/app/*` (customer), `/ops/*` (ops). Redirect after login by role.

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
  reviewers can see what's live.
- Ops mutations require a reason field and a confirm step; show the actor and timestamp
  afterwards.
- Every list has empty, loading, and error states. Keep copy plain; the customer is not a
  finance expert.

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
