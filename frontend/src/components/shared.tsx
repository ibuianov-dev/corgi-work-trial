import type { ReactNode } from "react"
import type { UseQueryResult } from "@tanstack/react-query"
import { Badge } from "@/components/ui/badge"
import { Skeleton } from "@/components/ui/skeleton"

export function SourceBadge({ source }: { source: string }) {
  const label = source.startsWith("alpaca")
    ? "Alpaca sandbox"
    : source.startsWith("plaid")
      ? "Plaid sandbox"
      : "Simulated"
  return (
    <Badge variant="outline" className="font-normal text-muted-foreground">
      {label}
    </Badge>
  )
}

const GOOD = ["filled", "settled", "matched", "processed", "paid"]
const BAD = ["failed", "rejected", "canceled", "amount_mismatch", "missing_in_ledger", "missing_at_custodian"]

export function StatusBadge({ status }: { status: string }) {
  const key = status.split(" ")[0]
  const variant = GOOD.includes(key) ? "secondary" : BAD.includes(key) ? "destructive" : "outline"
  return <Badge variant={variant}>{status.replaceAll("_", " ")}</Badge>
}

/** Loading / error / empty states for any query. */
export function Async<T>({
  q,
  empty,
  skeleton,
  children,
}: {
  q: UseQueryResult<T>
  empty?: (d: T) => boolean
  skeleton?: ReactNode
  children: (d: T) => ReactNode
}) {
  if (q.isPending) return <>{skeleton ?? <SkeletonTable />}</>
  if (q.isError) return <p className="text-sm text-destructive">{q.error.message}</p>
  if (empty?.(q.data)) return <p className="text-sm text-muted-foreground">Nothing here yet.</p>
  return <>{children(q.data)}</>
}

export function Refs({ ids }: { ids: string[] }) {
  if (!ids.length) return <span className="text-muted-foreground">—</span>
  return <span className="font-mono text-xs">{ids.join(", ")}</span>
}

export function PageTitle({ children }: { children: ReactNode }) {
  return <h1 className="text-2xl font-semibold tracking-tight">{children}</h1>
}

/** A label above a number. */
export function Figure({ label, value, large }: { label: string; value: string; large?: boolean }) {
  return (
    <div>
      <p className="text-sm text-muted-foreground">{label}</p>
      <p className={`font-semibold tabular-nums ${large ? "text-4xl tracking-tight" : "text-xl"}`}>{value}</p>
    </div>
  )
}

export function SkeletonFigure({ large }: { large?: boolean }) {
  return (
    <div className="space-y-2">
      <Skeleton className="h-4 w-24" />
      <Skeleton className={large ? "h-10 w-56" : "h-7 w-32"} />
    </div>
  )
}

export function SkeletonTable({ rows = 4 }: { rows?: number }) {
  return (
    <div className="space-y-3">
      <Skeleton className="h-6 w-full" />
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-9 w-full" />
      ))}
    </div>
  )
}
