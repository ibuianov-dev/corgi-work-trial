# Frontend

React + TypeScript + Vite SPA for the customer and ops roles. See `AGENTS.md` for
conventions and the repo root `AGENTS.md` for the financial rules.

```bash
npm install
npm run dev     # Vite dev server
npm run build   # type check + production build
npm run lint
```

## Mock backend (temporary)

Until the FastAPI service exists, all data comes from `src/api/mock.ts`, an in-browser fake
API with the same function names and response types (`src/api/types.ts`) the real `/api`
client will have. To switch over, replace `mockApi` in `src/api/hooks.ts`. Mock state lives
in `sessionStorage`; the **Reset demo** button in the header restores the starting story.

Demo logins (mock): `customer@corgi.demo` / `demo1234`, `ops@corgi.demo` / `demo1234`.

Demo flow: sign in as the customer → see the October return (v1, 2.06%) → log out → sign in
as ops → Reconciliation shows a $7.63 cash mismatch → Events: apply the late BND dividend
with a reason → sign back in as the customer → Statements shows the original 2.06% next to
the revised 2.15%, with the full Modified Dietz breakdown.
