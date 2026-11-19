import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createBrowserRouter, Navigate, NavLink, Outlet, RouterProvider, useNavigate } from "react-router"
import { useLogout, useMe, useResetDemo } from "@/api/hooks"
import { ApiError } from "@/api/http"
import type { Role } from "@/api/types"
import { homeFor } from "@/lib/roles"
import { DataSourcesLegend } from "@/components/shared"
import Login from "@/pages/Login"
import Portfolio from "@/pages/customer/Portfolio"
import Cash from "@/pages/customer/Cash"
import Invest from "@/pages/customer/Invest"
import Activity from "@/pages/customer/Activity"
import Statements from "@/pages/customer/Statements"
import Events from "@/pages/ops/Events"
import Corrections from "@/pages/ops/Corrections"
import Reconciliation from "@/pages/ops/Reconciliation"
import LedgerPage from "@/pages/ops/Ledger"
import Integrations from "@/pages/ops/Integrations"
import OpsStatements from "@/pages/ops/Statements"
import { RefLinksContext } from "@/lib/refs"
import { useScrollToHash } from "@/lib/useScrollToHash"

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false, staleTime: 5_000 } },
  queryCache: new QueryCache({
    // Session expired mid-use: drop cached user so the role guard sends us to /login.
    onError: (error, query) => {
      if (error instanceof ApiError && error.status === 401 && query.queryKey[0] !== "me") {
        queryClient.resetQueries({ queryKey: ["me"] })
      }
    },
  }),
})

const NAV: Record<Role, { to: string; label: string }[]> = {
  customer: [
    { to: "/app", label: "Portfolio" },
    { to: "/app/cash", label: "Cash" },
    { to: "/app/invest", label: "Invest" },
    { to: "/app/activity", label: "Activity" },
    { to: "/app/statements", label: "Statements" },
  ],
  ops: [
    { to: "/ops", label: "Events" },
    { to: "/ops/corrections", label: "Corrections" },
    { to: "/ops/statements", label: "Statements" },
    { to: "/ops/reconciliation", label: "Reconciliation" },
    { to: "/ops/ledger", label: "Ledger" },
    { to: "/ops/integrations", label: "Integrations" },
  ],
}

/** Role guard (UX only; the backend enforces access) + sidebar layout. */
function Shell({ role }: { role: Role }) {
  const me = useMe()
  const logout = useLogout()
  const reset = useResetDemo()
  const navigate = useNavigate()
  useScrollToHash()

  if (me.isPending) return null
  if (me.isError) return <Navigate to="/login" replace />
  if (me.data.role !== role) return <Navigate to={homeFor(me.data.role)} replace />

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col gap-4 border-b p-4 md:sticky md:top-0 md:h-screen md:w-56 md:gap-6 md:border-r md:border-b-0">
        <div>
          <p className="font-semibold">Corgi Invest</p>
          <p className="text-xs text-muted-foreground">{role === "ops" ? "Operations" : me.data.name}</p>
        </div>
        <nav className="flex gap-1 overflow-x-auto md:flex-col">
          {NAV[role].map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end
              className={({ isActive }) =>
                `rounded-md px-3 py-1.5 text-sm whitespace-nowrap ${isActive ? "bg-muted font-medium" : "text-muted-foreground hover:text-foreground"}`
              }
            >
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="hidden md:mt-auto md:block">
          <DataSourcesLegend />
        </div>
        <div className="flex gap-4 text-xs text-muted-foreground md:block md:space-y-1">
          <p className="hidden truncate md:block">{me.data.email}</p>
          <button
            className="block hover:text-foreground"
            onClick={() => logout.mutate(undefined, { onSuccess: () => navigate("/login") })}
          >
            Log out
          </button>
          {role === "ops" && (
            <button
              className="block hover:text-foreground"
              disabled={reset.isPending}
              onClick={() => {
                if (window.confirm("Reset all demo data? This also empties the live Alpaca sandbox account."))
                  reset.mutate()
              }}
            >
              Reset demo data
            </button>
          )}
        </div>
      </aside>
      <main className="w-full min-w-0 max-w-5xl space-y-8 p-4 md:p-10">
        <RefLinksContext.Provider value={role === "ops"}>
          <Outlet />
        </RefLinksContext.Provider>
      </main>
    </div>
  )
}

const router = createBrowserRouter([
  { path: "/login", element: <Login /> },
  {
    path: "/app",
    element: <Shell role="customer" />,
    children: [
      { index: true, element: <Portfolio /> },
      { path: "cash", element: <Cash /> },
      { path: "invest", element: <Invest /> },
      { path: "activity", element: <Activity /> },
      { path: "statements", element: <Statements /> },
    ],
  },
  {
    path: "/ops",
    element: <Shell role="ops" />,
    children: [
      { index: true, element: <Events /> },
      { path: "corrections", element: <Corrections /> },
      { path: "reconciliation", element: <Reconciliation /> },
      { path: "ledger", element: <LedgerPage /> },
      { path: "statements", element: <OpsStatements /> },
      { path: "integrations", element: <Integrations /> },
    ],
  },
  { path: "*", element: <Navigate to="/login" replace /> },
])

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  )
}
