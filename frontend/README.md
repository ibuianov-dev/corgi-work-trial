# Frontend

React + TypeScript + Vite SPA for the customer and ops roles. See `AGENTS.md` for
conventions and the repo root `AGENTS.md` for the financial rules.

```bash
npm install
npm run dev     # Vite dev server
npm run build   # type check + production build
npm run lint
npm run format  # Prettier; `npm run format:check` only checks
```

## Backend

All data comes from the FastAPI service in `../backend` through `src/api/http.ts`. Requests
go to the same-origin `/api`, which Vite proxies to `http://localhost:8000` (start the API
first: `cd ../backend && uv run backend`). The **Reset demo data** button (ops only, top bar) re-seeds the API.

## Pages

- **Customer:** Portfolio (account value, contributions and investment gain kept separate, holdings
  against the model's target weights) · Cash (link a bank with Plaid, deposit, pending vs available,
  Reconnect bank when Plaid reports a broken login) · Invest (choose one of five model portfolios,
  invest, follow each order to its fill) · Activity · Statements (original next to revised, with
  "How was this calculated?").
- **Ops:** Events (review, apply, accept the custodian's figure or dismiss, always with a reason) ·
  Corrections (who, when, why) · Statements · Reconciliation (our ledger vs the custodians, with a
  link to the event that resolves each line) · Ledger (every journal; reverse any of them) ·
  Integrations (every Alpaca/Plaid call and Plaid webhook, export, sandbox webhook triggers).
- Every record carries a **Live · Alpaca/Plaid sandbox** or **Simulated** badge. The money is
  formatted here but never calculated here: amounts arrive as strings from the API.
- Look: top navigation, the Corgi mark (`components/Brand.tsx`, `public/favicon.svg`), a stone and
  deep-green palette and the Inter font (`index.css`).

Demo logins: `customer@corgi.demo` / `demo1234`, `ops@corgi.demo` / `demo1234`.

Demo flow: sign in as the customer → see the October return (v1, 2.57%) → log out → sign in
as ops → Reconciliation shows a $10.17 cash mismatch → Events: apply the late BND dividend
with a reason → sign back in as the customer → Statements shows the original 2.57% next to
the revised 2.68%, with the full Modified Dietz breakdown.
