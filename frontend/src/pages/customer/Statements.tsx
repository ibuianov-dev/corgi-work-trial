import { useEffect, useRef } from "react"
import { useMarkStatementsSeen, useStatements } from "@/api/hooks"
import { Async, PageTitle } from "@/components/shared"
import { StatementCard } from "@/components/StatementCard"
import { Skeleton } from "@/components/ui/skeleton"

export default function Statements() {
  const q = useStatements()
  const markSeen = useMarkStatementsSeen()
  const reported = useRef(false)
  const unseen = q.data?.some((s) => s.versions.some((v) => v.first_viewed_at === null)) ?? false

  // Reading statements doesn't change them; once they're on screen, record the first view (once per visit).
  useEffect(() => {
    if (unseen && !reported.current) {
      reported.current = true
      markSeen.mutate()
    }
  }, [unseen, markSeen])

  return (
    <>
      <PageTitle>Statements</PageTitle>
      <Async q={q} empty={(d) => d.length === 0} skeleton={<Skeleton className="h-80 w-full rounded-xl" />}>
        {(list) => list.map((s) => <StatementCard key={s.period} s={s} audience="customer" />)}
      </Async>
    </>
  )
}
