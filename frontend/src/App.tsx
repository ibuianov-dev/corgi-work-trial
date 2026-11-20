import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createBrowserRouter, Navigate, NavLink, Outlet, RouterProvider, useNavigate } from "react-router"
import { useLogout, useMe, useResetDemo } from "@/api/hooks"
import { ApiError } from "@/api/http"
import type { Role } from "@/api/types"
import { homeFor } from "@/lib/roles"
import { DataSourcesLegend } from "@/components/shared"
import { BrandLogo } from "@/components/Brand"
import { Button } from "@/components/ui/button"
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

/** Role guard (UX only; the backend enforces access) + top-bar layout. */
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
    <div className="min-h-screen">
      <header className="sticky top-0 z-30 border-b bg-background/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-10 px-4 md:px-8">
          <div className="flex h-16 items-center">
            <BrandLogo to={homeFor(role)} sub={role === "ops" ? "Operations" : undefined} />
          </div>
          <nav className="order-last -mx-4 flex w-[calc(100%+2rem)] gap-6 overflow-x-auto border-t px-4 md:order-none md:mx-0 md:w-auto md:self-stretch md:border-t-0 md:px-0">
            {NAV[role].map((n) => (
              <NavLink
                key={n.to}
                to={n.to}
                end
                className={({ isActive }) =>
                  `flex items-center border-b-2 py-3 text-sm whitespace-nowrap transition-colors ${isActive ? "border-primary text-foreground" : "border-transparent text-muted-foreground hover:text-foreground"}`
                }
              >
                {n.label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-2 text-sm">
            <span className="mr-2 hidden text-right leading-tight lg:block">
              <span className="block">{role === "ops" ? "Operations" : me.data.name}</span>
              <span className="block text-xs text-muted-foreground">{me.data.email}</span>
            </span>
            {role === "ops" && (
              <Button
                variant="ghost"
                size="sm"
                disabled={reset.isPending}
                onClick={() => {
                  if (window.confirm("Reset all demo data? This also empties the live Alpaca sandbox account."))
                    reset.mutate()
                }}
              >
                Reset demo data
              </Button>
            )}
            <Button
              variant="outline"
              size="sm"
              onClick={() => logout.mutate(undefined, { onSuccess: () => navigate("/login") })}
            >
              Log out
            </Button>
          </div>
        </div>
        <div className="border-t bg-card px-4 py-2">
          <DataSourcesLegend />
        </div>
      </header>
      <main className="mx-auto w-full min-w-0 max-w-6xl space-y-8 px-4 py-8 md:px-8 md:py-12">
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
