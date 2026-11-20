// API response types. Every money/quantity/price/ratio value is a decimal STRING.
// The frontend never does arithmetic on these; it only formats them.

export type Money = string
export type Qty = string
export type Price = string
export type Ratio = string
export type Role = "customer" | "ops"

export interface User {
  id: string
  email: string
  name: string
  role: Role
}

export interface BankLink {
  institution: string
  account_name: string
  mask: string
  source: string
  funding: "plaid_processor" | "plaid_processor_pending" | "alpaca_test_bank" | "alpaca_test_bank_pending" | "simulated"
  connection: "ok" | "needs_reconnect" | "revoked" // set by Plaid webhooks; Plaid deposits need "ok"
  connection_error: string | null // Plaid's error code, e.g. ITEM_LOGIN_REQUIRED
  disconnect_at: string | null // Plaid warned the connection ends then
}

export type PlaidSandboxWebhook =
  "ITEM_LOGIN_REQUIRED" | "LOGIN_REPAIRED" | "USER_PERMISSION_REVOKED" | "PENDING_DISCONNECT" | "NEW_ACCOUNTS_AVAILABLE"

export type TransferStatus = "pending" | "settled" | "failed"

export interface Transfer {
  id: string
  external_id: string | null
  amount: Money
  status: TransferStatus
  initiated_at: string
  settled_at: string | null
  available_from: string
  source: string
}

export interface Holding {
  symbol: string
  target_weight: Ratio
  quantity: Qty
  price: Price
  price_date: string
  market_value: Money
}

/** A model portfolio: the same three funds at different weights. New investments follow the chosen one. */
export interface Model {
  id: string
  name: string
  description: string
  weights: { symbol: string; weight: Ratio }[]
}

export interface Portfolio {
  as_of: string
  account_value: Money
  contributions: Money
  investment_gain: Money
  cash: Money
  reserved_cash: Money
  available_cash: Money
  accrued_dividends: Money
  market_value: Money
  pending_deposits: Transfer[]
  model: Model // the model new investments follow
  holdings: Holding[]
  bank: BankLink
  funding_mode: "simulated" | "live" // where new deposits and orders go
  live_available_cash: Money | null // cash Alpaca actually holds (live mode)
  latest_return: { period: string; label: string; value: Ratio; version: number; revised: boolean } | null
}

export type OrderStatus = "new" | "accepted" | "partially_filled" | "filled" | "canceled" | "rejected"

export interface Order {
  id: string
  client_order_id: string
  alpaca_order_id: string | null
  symbol: string
  notional: Money
  status: OrderStatus
  filled_qty: Qty | null
  filled_avg_price: Price | null
  submitted_at: string
  filled_at: string | null
  journal_id: string | null
  source: string
}

export interface Transaction {
  id: string
  date: string
  kind: "deposit" | "buy" | "dividend_earned" | "dividend_paid" | "correction"
  description: string
  amount: Money // effect on customer cash; "0.00" for an accrual
  status: string
  available_from?: string // pending deposits only
  journal_id: string | null
  source: string
}

export interface StatementInputs {
  days_in_month: number
  bmv: Money
  bmv_date: string
  emv_date: string
  cash: Money
  holdings: { symbol: string; quantity: Qty; price: Price; value: Money }[]
  market_value: Money
  dividends: { symbol: string; ex_date: string; pay_date: string; amount: Money; journal_id: string }[]
  accrued_dividends: Money
  emv: Money
  flows: { date: string; amount: Money; weight: string; weight_ratio: Ratio; weighted: Money; journal_id: string }[]
  net_flows: Money
  denominator: Money
  gain: Money
  journal_ids: string[]
}

export interface StatementVersion {
  id: string
  version: number
  return: Ratio | null
  computed_at: string
  first_viewed_at: string | null
  supersedes_id: string | null
  correction: {
    id: string
    type: string
    event_id: string | null // null for a journal reversal started from the ledger
    event_source: string | null
    created_by: string
    created_at: string
    reason: string
  } | null
  inputs: StatementInputs
}

export interface Statement {
  period: string
  label: string
  versions: StatementVersion[] // ascending; [0] is what the customer originally saw
}

export interface ExternalEvent {
  id: string
  source: string
  external_id: string
  type: string
  summary: string
  occurred_at: string
  received_at: string
  status: "received" | "processed" | "pending_review" | "dismissed"
  deliveries: number
  journal_ids: string[]
  payload: Record<string, string>
  actions: ResolveAction[] // what ops can do while it waits for review
  review_note: string | null // why it's waiting, in plain words
}

export type ResolveAction = "apply" | "accept_custodian" | "dismiss"

export interface Correction {
  id: string
  type: string
  event_id: string | null // null for a journal reversal started from the ledger
  created_by: string
  created_at: string
  reason: string
  journal_ids: string[]
  statement_changes: { period: string; from_id: string; to_id: string; from_return: Ratio; to_return: Ratio }[]
}

export interface ReconItem {
  key: string
  label: string
  kind: "money" | "qty"
  ledger: string | null
  custodian: string | null
  difference: string
  status: "matched" | "amount_mismatch" | "missing_in_ledger" | "missing_at_custodian"
  note?: string
  event_id: string | null // the event waiting for review that explains this line
  importable: boolean // custodian activity we never received: ops can pull it in for review
}

export interface Reconciliation {
  as_of: string
  items: ReconItem[]
}

export interface LedgerEntry {
  account: string
  unit: string
  amount: string
}

export interface Journal {
  id: string
  kind: string
  effective_date: string
  posted_at: string
  origin_type: "external_event" | "order_fill" | "correction"
  origin_id: string
  created_by: string
  reason: string | null
  reverses_journal_id: string | null
  reversed_by: string | null
  reversible: boolean
  zero_sum: boolean
  entries: LedgerEntry[]
}

export interface Ledger {
  balances: LedgerEntry[]
  journals: Journal[]
}

export interface IntegrationLogEntry {
  id: number
  at: string
  direction: string
  service: string
  endpoint: string
  status: number | null
  body: Record<string, unknown> | null
}
