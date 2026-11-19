import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ApiError, api } from "./http"
import type { Order, Portfolio } from "./types"

// One hook per endpoint. Mutations invalidate everything: the data set is tiny and
// a single change (e.g. a correction) touches portfolio, history and statements at once.

const OPEN: Order["status"][] = ["new", "accepted", "partially_filled"]
const POLL_MS = 3000

export const useMe = () => useQuery({ queryKey: ["me"], queryFn: api.me, retry: false })

/** Polls while a deposit is pending or orders are open, so status changes show up on their own. */
export const usePortfolio = () =>
  useQuery({
    queryKey: ["portfolio"],
    queryFn: api.portfolio,
    refetchInterval: (q) => {
      const p = q.state.data as Portfolio | undefined
      if (!p) return false
      if (Number(p.reserved_cash) !== 0) return POLL_MS // orders fill in seconds
      if (p.bank.funding.endsWith("_pending")) return POLL_MS * 3 // Alpaca approves bank links in ~a minute
      return p.pending_deposits.length > 0 ? POLL_MS * 5 : false // deposits take longer
    },
  })

export const useOrders = () =>
  useQuery({
    queryKey: ["orders"],
    queryFn: api.orders,
    refetchInterval: (q) => ((q.state.data as Order[] | undefined)?.some((o) => OPEN.includes(o.status)) ? POLL_MS : false),
  })

export const useTransactions = () => useQuery({ queryKey: ["transactions"], queryFn: api.transactions })
export const useStatements = () => useQuery({ queryKey: ["statements"], queryFn: api.statements })
export const useEvents = () => useQuery({ queryKey: ["events"], queryFn: api.events })
export const useCorrections = () => useQuery({ queryKey: ["corrections"], queryFn: api.corrections })
export const useReconciliation = () => useQuery({ queryKey: ["reconciliation"], queryFn: api.reconciliation })
export const useLedger = () => useQuery({ queryKey: ["ledger"], queryFn: api.ledger })
export const useIntegrationLog = () => useQuery({ queryKey: ["integration-log"], queryFn: api.integrationLog })

export function useLogin() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ email, password }: { email: string; password: string }) => api.login(email, password),
    onSuccess: (user) => {
      qc.clear()
      qc.setQueryData(["me"], user)
    },
  })
}

export function useLogout() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.logout, onSuccess: () => qc.clear() })
}

// Money-moving mutations carry an idempotency key in their variables, so TanStack's automatic
// retry (network errors only) resends the SAME key and the server replays instead of repeating.
const retryNetworkErrors = (failures: number, error: Error) =>
  failures < 2 && error instanceof ApiError && error.status === 0

export function useDeposit() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ amount, key }: { amount: string; key: string }) => api.deposit(amount, key),
    retry: retryNetworkErrors,
    onSuccess: () => qc.invalidateQueries(),
  })
}

export function useInvest() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ amount, key }: { amount: string; key: string }) => api.invest(amount, key),
    retry: retryNetworkErrors,
    onSuccess: () => qc.invalidateQueries(),
  })
}

export function useApplyDividend() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ eventId, reason, key }: { eventId: string; reason: string; key: string }) =>
      api.applyDividend(eventId, reason, key),
    retry: retryNetworkErrors,
    onSuccess: () => qc.invalidateQueries(),
  })
}

export function useResetDemo() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.resetDemo, onSuccess: () => qc.invalidateQueries() })
}

export const useCreateLinkToken = () => useMutation({ mutationFn: api.createLinkToken })

export function useLinkBank() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ publicToken, accountId }: { publicToken: string; accountId: string }) =>
      api.linkBank(publicToken, accountId),
    onSuccess: () => qc.invalidateQueries(),
  })
}

export const useOpsStatements = () => useQuery({ queryKey: ["ops-statements"], queryFn: api.opsStatements })

export function useReportDividend() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.reportDividend, onSuccess: () => qc.invalidateQueries() })
}

export function useSimulatedFunding() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.useSimulatedBank, onSuccess: () => qc.invalidateQueries() })
}
