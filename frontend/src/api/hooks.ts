import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { mockApi as api } from "./mock"

// One hook per endpoint. Swap `mockApi` for a real fetch("/api/...") client later.

export const useMe = () => useQuery({ queryKey: ["me"], queryFn: api.me, retry: false })
export const usePortfolio = () => useQuery({ queryKey: ["portfolio"], queryFn: api.portfolio })
export const useOrders = () => useQuery({ queryKey: ["orders"], queryFn: api.orders })
export const useTransactions = () => useQuery({ queryKey: ["transactions"], queryFn: api.transactions })
export const useStatements = () => useQuery({ queryKey: ["statements"], queryFn: api.statements })
export const useEvents = () => useQuery({ queryKey: ["events"], queryFn: api.events })
export const useCorrections = () => useQuery({ queryKey: ["corrections"], queryFn: api.corrections })
export const useReconciliation = () => useQuery({ queryKey: ["reconciliation"], queryFn: api.reconciliation })
export const useLedger = () => useQuery({ queryKey: ["ledger"], queryFn: api.ledger })

export function useLogin() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ email, password }: { email: string; password: string }) => api.login(email, password),
    onSuccess: () => qc.invalidateQueries(),
  })
}

export function useLogout() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.logout, onSuccess: () => qc.clear() })
}

export function useDeposit() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.deposit, onSuccess: () => qc.invalidateQueries() })
}

export function useInvest() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.invest, onSuccess: () => qc.invalidateQueries() })
}

export function useApplyDividend() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ eventId, reason }: { eventId: string; reason: string }) => api.applyDividend(eventId, reason),
    onSuccess: () => qc.invalidateQueries(),
  })
}

export function useResetDemo() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: api.resetDemo, onSuccess: () => qc.invalidateQueries() })
}
