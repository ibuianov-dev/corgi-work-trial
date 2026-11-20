// Real API client. Always same-origin `/api` (Vite proxy in dev, Vercel rewrite in prod),
// so the HttpOnly auth cookie stays first-party. The browser sends it; we never touch it.

import type {
  BankLink,
  Correction,
  ExternalEvent,
  IntegrationLogEntry,
  Ledger,
  Model,
  Order,
  PlaidSandboxWebhook,
  Portfolio,
  Reconciliation,
  ResolveAction,
  Statement,
  Transaction,
  Transfer,
  User,
} from "./types"

export class ApiError extends Error {
  status: number
  code: string
  constructor(status: number, code: string, message: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

async function request<T>(method: "GET" | "POST", path: string, body?: unknown, idempotencyKey?: string): Promise<T> {
  let res: Response
  try {
    res = await fetch(`/api${path}`, {
      method,
      credentials: "include",
      headers: {
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, "network_error", "Can't reach the server. Is the API running?")
  }
  if (res.status === 204) return null as T
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    throw new ApiError(
      res.status,
      data?.error?.code ?? "http_error",
      data?.error?.message ?? `Request failed (${res.status}).`,
    )
  }
  return data as T
}

const get = <T>(path: string) => request<T>("GET", path)
const post = <T>(path: string, body?: unknown) => request<T>("POST", path, body)
/** Money-moving POST: the same key on a retry replays the first response instead of moving money twice. */
const postOnce = <T>(path: string, body: unknown, idempotencyKey: string) =>
  request<T>("POST", path, body, idempotencyKey)

export const api = {
  login: (email: string, password: string) => post<User>("/auth/login", { email, password }),
  logout: () => post<null>("/auth/logout"),
  me: () => get<User>("/me"),

  portfolio: () => get<Portfolio>("/portfolio"),
  models: () => get<Model[]>("/models"),
  chooseModel: (modelId: string) => post<Model>("/portfolio/model", { model_id: modelId }),
  orders: () => get<Order[]>("/orders"),
  transactions: () => get<Transaction[]>("/transactions"),
  statements: () => get<Statement[]>("/statements"),
  markStatementsSeen: () => post<null>("/statements/seen"),
  deposit: (amount: string, key: string) => postOnce<Transfer>("/deposits", { amount }, key),
  invest: (amount: string, key: string) => postOnce<Order[]>("/invest", { amount }, key),
  useSimulatedBank: () => post<BankLink>("/bank/simulated"),
  /** `update`: Link's update mode, to reconnect the current bank instead of linking a new one. */
  createLinkToken: (update = false) =>
    post<{ link_token: string; expiration: string }>("/plaid/link-token", update ? { update } : undefined),
  linkBank: (publicToken: string, accountId: string) =>
    post<BankLink>("/plaid/exchange", { public_token: publicToken, account_id: accountId }),
  reconnected: () => post<BankLink>("/plaid/reconnected"),
  firePlaidWebhook: (code: PlaidSandboxWebhook) =>
    post<{ status: string; code: string; webhook_url: string }>("/dev/plaid/webhook", { code }),

  events: () => get<ExternalEvent[]>("/ops/events"),
  corrections: () => get<Correction[]>("/ops/corrections"),
  reconciliation: () => get<Reconciliation>("/ops/reconciliation"),
  ledger: () => get<Ledger>("/ops/ledger"),
  opsStatements: () => get<Statement[]>("/ops/statements"),
  reportDividend: (body: { symbol: string; ex_date: string; pay_date: string; rate_per_share: string }) =>
    post<ExternalEvent>("/ops/custodian/dividends", body),
  integrationLog: () => get<IntegrationLogEntry[]>("/ops/integration-log?limit=500"),
  resolveEvent: (eventId: string, action: ResolveAction, reason: string, key: string) =>
    postOnce<Correction>(`/ops/events/${eventId}/resolve`, { action, reason }, key),
  reverseJournal: (journalId: string, reason: string, key: string) =>
    postOnce<Correction>(`/ops/journals/${journalId}/reverse`, { reason }, key),
  importActivity: (activityId: string) =>
    post<ExternalEvent>(`/ops/reconciliation/${encodeURIComponent(activityId)}/import`),

  resetDemo: () => post<null>("/dev/reset"),
}
