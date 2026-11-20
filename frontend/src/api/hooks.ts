import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ApiError, api } from "./http"
import type { Model, Order, Portfolio, ResolveAction } from "./types"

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
    refetchInterval: (q) =>
      (q.state.data as Order[] | undefined)?.some((o) => OPEN.includes(o.status)) ? POLL_MS : false,
  })

export const useModels = () => useQuery({ queryKey: ["models"], queryFn: api.models, staleTime: Infinity })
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
    // The balance check can find the bank disconnected: refetch so Cash shows "Reconnect".
    onError: (e) => {
      if (e instanceof ApiError && e.code === "bank_needs_reconnect") qc.invalidateQueries({ queryKey: ["portfolio"] })
    },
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

/** Ops: apply / accept the custodian's figures / dismiss an event waiting for review. */
export function useResolveEvent() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      eventId,
      action,
      reason,
      key,
    }: {
      eventId: string
      action: ResolveAction
      reason: string
      key: string
    }) => api.resolveEvent(eventId, action, reason, key),
    retry: retryNetworkErrors,
    onSuccess: () => qc.invalidateQueries(),
  })
}

/** Ops: undo a wrong journal by appending its negation. */
export function useReverseJournal() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ journalId, reason, key }: { journalId: string; reason: string; key: string }) =>
      api.reverseJournal(journalId, reason, key),
    retry: retryNetworkErrors,
    onSuccess: () => qc.invalidateQueries(),
  })
}

/** Ops: pull a custodian activity we never received into the event feed for review. */
export function useImportActivity() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.importActivity, onSuccess: () => qc.invalidateQueries() })
}

export function useResetDemo() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.resetDemo, onSuccess: () => qc.invalidateQueries() })
}

export const useCreateLinkToken = () => useMutation({ mutationFn: (update: boolean) => api.createLinkToken(update) })

/** After Link update mode: the server re-reads the bank from Plaid. */
/** Switch the model new investments follow (moves no money, so no idempotency key). */
export function useChooseModel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: api.chooseModel,
    // Optimistic: mark the clicked model current right away (it moves no money), roll back on error.
    onMutate: async (modelId: string) => {
      await qc.cancelQueries({ queryKey: ["portfolio"] })
      const before = qc.getQueryData<Portfolio>(["portfolio"])
      const model = qc.getQueryData<Model[]>(["models"])?.find((m) => m.id === modelId)
      if (before && model) qc.setQueryData<Portfolio>(["portfolio"], { ...before, model })
      return { before }
    },
    onError: (_err, _id, ctx) => {
      if (ctx?.before) qc.setQueryData(["portfolio"], ctx.before)
    },
    onSuccess: (model) => qc.setQueryData<Portfolio>(["portfolio"], (p) => (p ? { ...p, model } : p)),
    // Refresh the rest in the background (that GET polls Alpaca).
    onSettled: () => void qc.invalidateQueries({ queryKey: ["portfolio"] }),
  })
}

/** The customer's statements page reports that it showed every version (the first view is kept). */
export function useMarkStatementsSeen() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: api.markStatementsSeen,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["statements"] }),
  })
}

export function useReconnected() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.reconnected, onSuccess: () => qc.invalidateQueries() })
}

/** Ops (dev): ask the Plaid sandbox to send a webhook. It arrives at the server, not here, so
 *  refetch a few seconds later to show its effect. */
export function useFirePlaidWebhook() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: api.firePlaidWebhook,
    onSuccess: () => setTimeout(() => qc.invalidateQueries(), 4000),
  })
}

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
