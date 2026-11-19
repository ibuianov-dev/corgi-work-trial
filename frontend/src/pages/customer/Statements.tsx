import { useStatements } from "@/api/hooks"
import { Async, PageTitle } from "@/components/shared"
import { StatementCard } from "@/components/StatementCard"
import { Skeleton } from "@/components/ui/skeleton"

export default function Statements() {
  const q = useStatements()
  return (
    <>
      <PageTitle>Statements</PageTitle>
      <Async q={q} empty={(d) => d.length === 0} skeleton={<Skeleton className="h-80 w-full rounded-xl" />}>
        {(list) => list.map((s) => <StatementCard key={s.period} s={s} audience="customer" />)}
      </Async>
    </>
  )
}
