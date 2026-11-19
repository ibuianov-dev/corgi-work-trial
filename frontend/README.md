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
first: `cd ../backend && uv run backend`). The **Reset demo data** link (ops only) re-seeds the API.

Demo logins: `customer@corgi.demo` / `demo1234`, `ops@corgi.demo` / `demo1234`.

Demo flow: sign in as the customer → see the October return (v1, 2.57%) → log out → sign in
as ops → Reconciliation shows a $10.17 cash mismatch → Events: apply the late BND dividend
with a reason → sign back in as the customer → Statements shows the original 2.57% next to
the revised 2.68%, with the full Modified Dietz breakdown.
