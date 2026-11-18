// MOCK BACKEND. A stand-in for the FastAPI service until it exists.
//
// It tells one fixed demo story (all figures were computed offline with Python Decimal):
//   Oct 5   $10,000 deposit settles
//   Oct 6   invest $9,000 → VTI 60% / BND 30% / VXUS 10%, all filled
//   Oct 22  $2,000 deposit settles (left as cash)
//   Nov 1   October statement v1 frozen (return 2.06%); customer views it Nov 3
//   Nov 16  $500 deposit initiated (pending, available Nov 19)
//   Nov 17  custodian reports a BND dividend, ex-date Oct 30, paid Nov 5, $7.63
//   ops applies it → October statement v2 (2.15%), v1 kept alongside.
//
// The only "math" here is integer-cent allocation for new invest orders. Everything else
// is precomputed. Replace this file with real fetch("/api/...") calls later; the function
// names and return types are the contract.

import type {
  Correction,
  ExternalEvent,
  Journal,
  Ledger,
  Money,
  Order,
  Portfolio,
  Reconciliation,
  Statement,
  StatementInputs,
  StatementVersion,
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

// ---------------------------------------------------------------- state (session only)

interface State {
  userId: string | null
  dividendApplied: { at: string; by: string; reason: string } | null
  transfers: Transfer[]
  orders: Order[]
  seq: number
}

const KEY = "corgi-mock-state"
const initial: State = { userId: null, dividendApplied: null, transfers: [], orders: [], seq: 1 }

function load(): State {
  try {
    const raw = sessionStorage.getItem(KEY)
    return raw ? { ...initial, ...JSON.parse(raw) } : { ...initial }
  } catch {
    return { ...initial }
  }
}
const S: State = load()
function save() {
  try {
    sessionStorage.setItem(KEY, JSON.stringify(S))
  } catch {
    /* ignore */
  }
}

const respond = <T,>(value: T) =>
  new Promise<T>((resolve) => setTimeout(() => resolve(structuredClone(value)), 150))
const fail = (status: number, code: string, message: string) =>
  new Promise<never>((_, reject) => setTimeout(() => reject(new ApiError(status, code, message)), 150))

// ---------------------------------------------------------------- integer-cent helpers (mock only)

const MONEY_RE = /^\d+(\.\d{1,2})?$/
function toCents(m: Money): bigint {
  const neg = m.startsWith("-")
  const [i, f = ""] = m.replace("-", "").split(".")
  const c = BigInt(i) * 100n + BigInt((f + "00").slice(0, 2))
  return neg ? -c : c
}
function fromCents(c: bigint): Money {
  const neg = c < 0n
  const a = neg ? -c : c
  return `${neg ? "-" : ""}${a / 100n}.${String(a % 100n).padStart(2, "0")}`
}

// ---------------------------------------------------------------- users

const USERS: (User & { password: string })[] = [
  { id: "U-1", email: "customer@corgi.demo", name: "Alex Rivera", role: "customer", password: "demo1234" },
  { id: "U-2", email: "ops@corgi.demo", name: "Sam Ortiz", role: "ops", password: "demo1234" },
]
const publicUser = (u: User): User => ({ id: u.id, email: u.email, name: u.name, role: u.role })
function currentUser(): User | null {
  const u = USERS.find((x) => x.id === S.userId)
  return u ? publicUser(u) : null
}

// ---------------------------------------------------------------- fixtures

const TODAY = "2026-11-18"
const DIV = { symbol: "BND", ex_date: "2026-10-30", pay_date: "2026-11-05", rate: "0.205000", qty: "37.241379310", amount: "7.63" }

const BANK = { institution: "First Platypus Bank", account_name: "Plaid Checking", mask: "0000", source: "plaid" }

const BASE_TRANSFERS: Transfer[] = [
  { id: "T-1", external_id: "trf_8f2c41", amount: "10000.00", status: "settled", initiated_at: "2026-10-02T14:03:00Z", settled_at: "2026-10-05T13:00:00Z", available_from: "2026-10-05", source: "alpaca" },
  { id: "T-2", external_id: "trf_a71d09", amount: "2000.00", status: "settled", initiated_at: "2026-10-20T16:41:00Z", settled_at: "2026-10-22T13:00:00Z", available_from: "2026-10-22", source: "alpaca" },
  { id: "T-3", external_id: "trf_c0e5b2", amount: "500.00", status: "pending", initiated_at: "2026-11-16T10:12:00Z", settled_at: null, available_from: "2026-11-19", source: "alpaca" },
]

const BASE_ORDERS: Order[] = [
  { id: "O-1", client_order_id: "co_20261006_vti", alpaca_order_id: "5c1e9f0a-vti", symbol: "VTI", notional: "5400.00", status: "filled", filled_qty: "18.750000000", filled_avg_price: "288.000000", submitted_at: "2026-10-06T14:31:00Z", filled_at: "2026-10-06T14:31:04Z", journal_id: "J-1002", source: "alpaca" },
  { id: "O-2", client_order_id: "co_20261006_bnd", alpaca_order_id: "5c1e9f0b-bnd", symbol: "BND", notional: "2700.00", status: "filled", filled_qty: "37.241379310", filled_avg_price: "72.500000", submitted_at: "2026-10-06T14:31:00Z", filled_at: "2026-10-06T14:31:05Z", journal_id: "J-1003", source: "alpaca" },
  { id: "O-3", client_order_id: "co_20261006_vxus", alpaca_order_id: "5c1e9f0c-vxus", symbol: "VXUS", notional: "900.00", status: "filled", filled_qty: "14.285714286", filled_avg_price: "63.000000", submitted_at: "2026-10-06T14:31:00Z", filled_at: "2026-10-06T14:31:05Z", journal_id: "J-1004", source: "alpaca" },
]

const WEIGHTS = [
  { symbol: "VTI", weight: "0.60", pct: 60n },
  { symbol: "BND", weight: "0.30", pct: 30n },
  { symbol: "VXUS", weight: "0.10", pct: 10n },
]
const QTY: Record<string, string> = { VTI: "18.750000000", BND: "37.241379310", VXUS: "14.285714286" }

// Documented (simulated) price table.
const PRICES_OCT31 = { VTI: "295.800000", BND: "73.400000", VXUS: "63.360000" }
const PRICES_NOW = { VTI: "298.000000", BND: "73.500000", VXUS: "64.500000" }
const MV_OCT31 = { VTI: "5546.250000000", BND: "2733.517241354", VXUS: "905.142857161" }
const MV_NOW = { VTI: "5587.500000000", BND: "2737.241379285", VXUS: "921.428571447" }

const BASE_JOURNALS: Journal[] = [
  {
    id: "J-1001", kind: "deposit_settled", effective_date: "2026-10-05", posted_at: "2026-10-05T13:02:11Z",
    origin_type: "external_event", origin_id: "E-1", created_by: "system", reason: null, reverses_journal_id: null, zero_sum: true,
    entries: [{ account: "customer_cash", unit: "USD", amount: "10000.00" }, { account: "deposits", unit: "USD", amount: "-10000.00" }],
  },
  ...(["VTI", "BND", "VXUS"] as const).map((sym, i): Journal => ({
    id: `J-100${i + 2}`, kind: "buy_fill", effective_date: "2026-10-06", posted_at: "2026-10-06T14:31:20Z",
    origin_type: "order_fill", origin_id: `O-${i + 1}`, created_by: "system", reason: null, reverses_journal_id: null, zero_sum: true,
    entries: [
      { account: "customer_holdings", unit: sym, amount: QTY[sym] },
      { account: "custodian_clearing", unit: sym, amount: `-${QTY[sym]}` },
      { account: "custodian_clearing", unit: "USD", amount: BASE_ORDERS[i].notional },
      { account: "customer_cash", unit: "USD", amount: `-${BASE_ORDERS[i].notional}` },
    ],
  })),
  {
    id: "J-1005", kind: "deposit_settled", effective_date: "2026-10-22", posted_at: "2026-10-22T13:01:48Z",
    origin_type: "external_event", origin_id: "E-5", created_by: "system", reason: null, reverses_journal_id: null, zero_sum: true,
    entries: [{ account: "customer_cash", unit: "USD", amount: "2000.00" }, { account: "deposits", unit: "USD", amount: "-2000.00" }],
  },
]

function dividendJournals(): Journal[] {
  const a = S.dividendApplied
  if (!a) return []
  const common = { origin_type: "correction" as const, origin_id: "C-1", created_by: a.by, reason: a.reason, reverses_journal_id: null, zero_sum: true, posted_at: a.at }
  return [
    { ...common, id: "J-1006", kind: "dividend_ex_date", effective_date: DIV.ex_date,
      entries: [{ account: "custodian_clearing", unit: "USD", amount: DIV.amount }, { account: "dividend_income", unit: "USD", amount: `-${DIV.amount}` }] },
    { ...common, id: "J-1007", kind: "dividend_paid", effective_date: DIV.pay_date,
      entries: [{ account: "customer_cash", unit: "USD", amount: DIV.amount }, { account: "custodian_clearing", unit: "USD", amount: `-${DIV.amount}` }] },
  ]
}

// ---------------------------------------------------------------- statements

const OCT_BASE: Omit<StatementInputs, "dividends" | "accrued_dividends" | "emv" | "gain" | "journal_ids"> = {
  days_in_month: 31,
  bmv: "0.00",
  bmv_date: "2026-09-30",
  emv_date: "2026-10-31",
  cash: "3000.00",
  holdings: (["VTI", "BND", "VXUS"] as const).map((s) => ({ symbol: s, quantity: QTY[s], price: PRICES_OCT31[s], value: MV_OCT31[s] })),
  market_value: "9184.910098515",
  flows: [
    { date: "2026-10-05", amount: "10000.00", weight: "26/31", weight_ratio: "0.838709677", weighted: "8387.096774194", journal_id: "J-1001" },
    { date: "2026-10-22", amount: "2000.00", weight: "9/31", weight_ratio: "0.290322581", weighted: "580.645161290", journal_id: "J-1005" },
  ],
  net_flows: "12000.00",
  denominator: "8967.741935484",
}

const OCT_V1: StatementVersion = {
  id: "ST-2026-10-v1", version: 1, return: "0.02061947",
  computed_at: "2026-11-01T06:00:00Z", first_viewed_at: "2026-11-03T15:12:00Z", supersedes_id: null, correction: null,
  inputs: { ...OCT_BASE, dividends: [], accrued_dividends: "0.00", emv: "12184.910098515", gain: "184.910098515",
    journal_ids: ["J-1001", "J-1002", "J-1003", "J-1004", "J-1005"] },
}

function octV2(): StatementVersion | null {
  const a = S.dividendApplied
  if (!a) return null
  return {
    id: "ST-2026-10-v2", version: 2, return: "0.02147030",
    computed_at: a.at, first_viewed_at: null, supersedes_id: OCT_V1.id,
    correction: { id: "C-1", event_id: "E-8", created_by: a.by, created_at: a.at, reason: a.reason },
    inputs: { ...OCT_BASE,
      dividends: [{ symbol: DIV.symbol, ex_date: DIV.ex_date, pay_date: DIV.pay_date, amount: DIV.amount, journal_id: "J-1006" }],
      accrued_dividends: DIV.amount, emv: "12192.540098515", gain: "192.540098515",
      journal_ids: [...OCT_V1.inputs.journal_ids, "J-1006"] },
  }
}

function statements(): Statement[] {
  const v2 = octV2()
  return [{ period: "2026-10", label: "October 2026", versions: v2 ? [OCT_V1, v2] : [OCT_V1] }]
}

// ---------------------------------------------------------------- derived views

const OPEN: Order["status"][] = ["new", "accepted", "partially_filled"]
const allTransfers = () => [...BASE_TRANSFERS, ...S.transfers]
const allOrders = () => [...BASE_ORDERS, ...S.orders]

function cashFigures() {
  const cash = S.dividendApplied ? "3007.63" : "3000.00"
  const reserved = allOrders().filter((o) => OPEN.includes(o.status)).reduce((s, o) => s + toCents(o.notional), 0n)
  return { cash, reserved: fromCents(reserved), available: fromCents(toCents(cash) - reserved) }
}

function portfolio(): Portfolio {
  const d = !!S.dividendApplied
  const { cash, reserved, available } = cashFigures()
  const accountValue = d ? "12253.799950732" : "12246.169950732"
  const gain = d ? "253.799950732" : "246.169950732"
  const pending = allTransfers().filter((t) => t.status === "pending")
  const st = statements()[0]
  const latest = st.versions[st.versions.length - 1]

  return {
    as_of: TODAY,
    account_value: accountValue,
    contributions: "12000.00",
    investment_gain: gain,
    cash,
    reserved_cash: reserved,
    available_cash: available,
    accrued_dividends: "0.00",
    market_value: "9246.169950732",
    pending_deposits: pending,
    holdings: WEIGHTS.map(({ symbol, weight }) => ({
      symbol, target_weight: weight, quantity: QTY[symbol],
      price: PRICES_NOW[symbol as keyof typeof PRICES_NOW], price_date: TODAY,
      market_value: MV_NOW[symbol as keyof typeof MV_NOW],
    })),
    bank: BANK,
    latest_return: { period: st.period, label: st.label, value: latest.return!, version: latest.version, revised: latest.version > 1 },
  }
}

function transactions(): Transaction[] {
  const rows: Transaction[] = []
  for (const t of allTransfers()) {
    rows.push({
      id: t.id, date: (t.settled_at ?? t.initiated_at).slice(0, 10), kind: "deposit",
      description: `Deposit from ${BANK.account_name} ••${BANK.mask}`, amount: t.amount,
      status: t.status, available_from: t.status === "pending" ? t.available_from : undefined,
      journal_id: t.id === "T-1" ? "J-1001" : t.id === "T-2" ? "J-1005" : null, source: t.source,
    })
  }
  for (const o of BASE_ORDERS) {
    rows.push({
      id: o.id, date: o.filled_at!.slice(0, 10), kind: "buy",
      description: `Buy ${o.symbol} · ${o.filled_qty} sh @ $${o.filled_avg_price}`, amount: `-${o.notional}`,
      status: "filled", journal_id: o.journal_id, source: o.source,
    })
  }
  if (S.dividendApplied) {
    rows.push(
      { id: "J-1006", date: DIV.ex_date, kind: "dividend_earned", description: `Dividend earned · BND ${DIV.qty} sh × $${DIV.rate} (paid ${DIV.pay_date})`, amount: "0.00", status: "earned", journal_id: "J-1006", source: "simulated:custodian_report" },
      { id: "J-1007", date: DIV.pay_date, kind: "dividend_paid", description: "Dividend paid · BND", amount: DIV.amount, status: "paid", journal_id: "J-1007", source: "simulated:custodian_report" },
    )
  }
  return rows.sort((a, b) => b.date.localeCompare(a.date))
}

function events(): ExternalEvent[] {
  const a = S.dividendApplied
  const list: ExternalEvent[] = [
    { id: "E-1", source: "alpaca", external_id: "trf_8f2c41:SETTLED", type: "transfer.settled", summary: "ACH deposit $10,000.00 settled", occurred_at: "2026-10-05T13:00:00Z", received_at: "2026-10-05T13:02:11Z", status: "processed", deliveries: 1, journal_ids: ["J-1001"], payload: {} },
    ...BASE_ORDERS.map((o, i): ExternalEvent => ({
      id: `E-${i + 2}`, source: "alpaca", external_id: `${o.alpaca_order_id}:fill`, type: "order.fill",
      summary: `Buy ${o.symbol} ${o.filled_qty} sh @ $${o.filled_avg_price} ($${o.notional})`, occurred_at: o.filled_at!, received_at: "2026-10-06T14:31:20Z",
      status: "processed", deliveries: 1, journal_ids: [o.journal_id!], payload: {},
    })),
    { id: "E-5", source: "alpaca", external_id: "trf_a71d09:SETTLED", type: "transfer.settled", summary: "ACH deposit $2,000.00 settled (delivered twice, applied once)", occurred_at: "2026-10-22T13:00:00Z", received_at: "2026-10-22T13:01:48Z", status: "processed", deliveries: 2, journal_ids: ["J-1005"], payload: {} },
    { id: "E-6", source: "alpaca", external_id: "trf_c0e5b2:QUEUED", type: "transfer.created", summary: "ACH deposit $500.00 initiated, pending (no journal until settled)", occurred_at: "2026-11-16T10:12:00Z", received_at: "2026-11-16T10:12:02Z", status: "processed", deliveries: 1, journal_ids: [], payload: {} },
    {
      id: "E-8", source: "simulated:custodian_report", external_id: "div:BND:2026-10-30", type: "dividend.reported",
      summary: "Late dividend report: BND, ex-date 2026-10-30, paid 2026-11-05, $7.63",
      occurred_at: "2026-11-17T09:00:00Z", received_at: "2026-11-17T09:00:03Z",
      status: a ? "processed" : "pending_review", deliveries: 1, journal_ids: a ? ["J-1006", "J-1007"] : [],
      payload: { symbol: DIV.symbol, ex_date: DIV.ex_date, pay_date: DIV.pay_date, rate_per_share: DIV.rate, shares_on_ex_date: DIV.qty, amount: DIV.amount },
    },
  ]
  return list.sort((x, y) => y.received_at.localeCompare(x.received_at))
}

function corrections(): Correction[] {
  const a = S.dividendApplied
  if (!a) return []
  return [{
    id: "C-1", type: "late_dividend", event_id: "E-8", created_by: a.by, created_at: a.at, reason: a.reason,
    journal_ids: ["J-1006", "J-1007"],
    statement_changes: [{ period: "2026-10", from_id: OCT_V1.id, to_id: "ST-2026-10-v2", from_return: "0.02061947", to_return: "0.02147030" }],
  }]
}

function reconciliation(): Reconciliation {
  const d = !!S.dividendApplied
  const shares = (["VTI", "BND", "VXUS"] as const).map((s) => ({
    key: s, label: `${s} position`, kind: "qty" as const, ledger: QTY[s], custodian: QTY[s], difference: "0.000000000", status: "matched" as const,
  }))
  return {
    as_of: `${TODAY}T12:00:00Z`,
    items: [
      d
        ? { key: "cash", label: "Cash", kind: "money", ledger: "3007.63", custodian: "3007.63", difference: "0.00", status: "matched" }
        : { key: "cash", label: "Cash", kind: "money", ledger: "3000.00", custodian: "3007.63", difference: "7.63", status: "amount_mismatch",
            note: "Custodian cash is $7.63 higher. Likely the BND dividend paid 2026-11-05 (see event E-8)." },
      ...shares,
      d
        ? { key: "act_div", label: "Activity DIV BND 2026-11-05", kind: "money", ledger: "7.63", custodian: "7.63", difference: "0.00", status: "matched" }
        : { key: "act_div", label: "Activity DIV BND 2026-11-05", kind: "money", ledger: null, custodian: "7.63", difference: "7.63", status: "missing_in_ledger" },
    ],
  }
}

function ledger(): Ledger {
  const d = !!S.dividendApplied
  return {
    balances: [
      { account: "customer_cash", unit: "USD", amount: d ? "3007.63" : "3000.00" },
      { account: "deposits", unit: "USD", amount: "-12000.00" },
      { account: "custodian_clearing", unit: "USD", amount: "9000.00" },
      { account: "dividend_income", unit: "USD", amount: d ? "-7.63" : "0.00" },
      ...(["VTI", "BND", "VXUS"] as const).flatMap((s) => [
        { account: "customer_holdings", unit: s, amount: QTY[s] },
        { account: "custodian_clearing", unit: s, amount: `-${QTY[s]}` },
      ]),
    ],
    journals: [...BASE_JOURNALS, ...dividendJournals()].reverse(),
  }
}

// ---------------------------------------------------------------- API surface

function requireRole(role: User["role"]) {
  const u = currentUser()
  if (!u) throw new ApiError(401, "unauthenticated", "Please log in.")
  if (u.role !== role) throw new ApiError(403, "forbidden", "Not allowed for this role.")
  return u
}

function guarded<T>(role: User["role"], fn: () => T): Promise<T> {
  try {
    requireRole(role)
    return respond(fn())
  } catch (e) {
    const err = e as ApiError
    return fail(err.status, err.code, err.message)
  }
}

export const mockApi = {
  login(email: string, password: string): Promise<User> {
    const u = USERS.find((x) => x.email === email.trim().toLowerCase() && x.password === password)
    if (!u) return fail(401, "invalid_credentials", "Wrong email or password.")
    S.userId = u.id
    save()
    return respond(publicUser(u))
  },
  logout(): Promise<null> {
    S.userId = null
    save()
    return respond(null)
  },
  me(): Promise<User> {
    const u = currentUser()
    return u ? respond(u) : fail(401, "unauthenticated", "Please log in.")
  },

  // customer
  portfolio: () => guarded("customer", portfolio),
  orders: () => guarded("customer", () => [...allOrders()].sort((a, b) => b.submitted_at.localeCompare(a.submitted_at))),
  transactions: () => guarded("customer", transactions),
  statements: () => guarded("customer", statements),

  deposit(amount: string): Promise<Transfer> {
    try { requireRole("customer") } catch (e) { const r = e as ApiError; return fail(r.status, r.code, r.message) }
    if (!MONEY_RE.test(amount) || toCents(amount) <= 0n) return fail(422, "invalid_amount", "Enter an amount like 250.00.")
    const n = S.seq++
    const t: Transfer = {
      id: `T-mock-${n}`, external_id: null, amount: fromCents(toCents(amount)), status: "pending",
      initiated_at: new Date().toISOString(), settled_at: null, available_from: "2026-11-23", source: "alpaca",
    }
    S.transfers.push(t)
    save()
    return respond(t)
  },

  invest(amount: string): Promise<Order[]> {
    try { requireRole("customer") } catch (e) { const r = e as ApiError; return fail(r.status, r.code, r.message) }
    if (!MONEY_RE.test(amount)) return fail(422, "invalid_amount", "Enter an amount like 500.00.")
    const total = toCents(amount)
    if (total < 1000n) return fail(422, "below_minimum", "Minimum investment is $10.00 (each order must be at least $1.00).")
    if (total > toCents(cashFigures().available)) return fail(422, "insufficient_cash", "Amount is more than your available cash.")
    // Half-up to the cent per leg; the largest leg (VTI) absorbs the remainder so legs sum exactly.
    const legs = WEIGHTS.map((w) => ({ symbol: w.symbol, cents: (total * w.pct + 50n) / 100n }))
    legs[0].cents = total - legs.slice(1).reduce((s, l) => s + l.cents, 0n)
    const n = S.seq++
    const now = new Date().toISOString()
    const orders: Order[] = legs.map((l) => ({
      id: `O-mock-${n}-${l.symbol}`, client_order_id: `co_mock_${n}_${l.symbol.toLowerCase()}`, alpaca_order_id: null,
      symbol: l.symbol, notional: fromCents(l.cents), status: "new", filled_qty: null, filled_avg_price: null,
      submitted_at: now, filled_at: null, journal_id: null, source: "simulated:mock",
    }))
    S.orders.push(...orders)
    save()
    return respond(orders)
  },

  // ops
  events: () => guarded("ops", events),
  corrections: () => guarded("ops", corrections),
  reconciliation: () => guarded("ops", reconciliation),
  ledger: () => guarded("ops", ledger),

  applyDividend(eventId: string, reason: string): Promise<Correction> {
    let u: User
    try { u = requireRole("ops") } catch (e) { const r = e as ApiError; return fail(r.status, r.code, r.message) }
    if (eventId !== "E-8") return fail(404, "not_found", "Event not found.")
    if (!reason.trim()) return fail(422, "reason_required", "A reason is required.")
    if (S.dividendApplied) return fail(409, "already_processed", "This event was already applied (dedupe on source + external_id).")
    S.dividendApplied = { at: new Date().toISOString(), by: u.email, reason: reason.trim() }
    save()
    return respond(corrections()[0])
  },

  resetDemo(): Promise<null> {
    const userId = S.userId
    Object.assign(S, structuredClone(initial), { userId })
    save()
    return respond(null)
  },
}
