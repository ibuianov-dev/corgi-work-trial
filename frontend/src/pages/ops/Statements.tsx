import { useOpsStatements } from "@/api/hooks"
import { Async, PageTitle } from "@/components/shared"
import { StatementCard } from "@/components/StatementCard"
import { Skeleton } from "@/components/ui/skeleton"

/** What the customer sees, so ops can explain a revised return line by line. */
export default function OpsStatements() {
  const q = useOpsStatements()
  return (
    <>
      <PageTitle>Statements</PageTitle>
      <p className="text-sm text-muted-foreground">
        The customer's monthly statements, original next to revised. Opening them here doesn't mark them as seen.
      </p>
      <Async q={q} empty={(d) => d.length === 0} skeleton={<Skeleton className="h-80 w-full rounded-xl" />}>
        {(list) => list.map((s) => <StatementCard key={s.period} s={s} audience="ops" />)}
      </Async>
    </>
  )
}
