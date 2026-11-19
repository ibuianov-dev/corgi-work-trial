import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Link, useNavigate } from "react-router"
import { useImportActivity, useReconciliation } from "@/api/hooks"
import { Async, PageTitle, StatusBadge } from "@/components/shared"
import { dateTime, money } from "@/lib/format"

const fmt = (kind: "money" | "qty", v: string | null) => (v === null ? "—" : kind === "money" ? money(v) : v)

export default function Reconciliation() {
  const q = useReconciliation()
  const importing = useImportActivity()
  const navigate = useNavigate()
  return (
    <>
      <div className="flex items-center justify-between gap-4">
        <PageTitle>Reconciliation</PageTitle>
        <Button variant="outline" size="sm" onClick={() => q.refetch()} disabled={q.isFetching}>
          {q.isFetching ? "Running…" : "Run again"}
        </Button>
      </div>
      <Async q={q}>
        {(r) => (
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">Our ledger vs Alpaca, as of {dateTime(r.as_of)}</p>
            {importing.isError && <p className="text-sm text-destructive">{importing.error.message}</p>}
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Item</TableHead>
                  <TableHead className="text-right">Ledger</TableHead>
                  <TableHead className="text-right">Custodian</TableHead>
                  <TableHead className="text-right">Difference</TableHead>
                  <TableHead>Status</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody className="tabular-nums">
                {r.items.map((i) => (
                  <TableRow key={i.key}>
                    <TableCell>
                      {i.label}
                      {i.note && <div className="whitespace-normal text-xs text-muted-foreground">{i.note}</div>}
                    </TableCell>
                    <TableCell className="text-right">{fmt(i.kind, i.ledger)}</TableCell>
                    <TableCell className="text-right">{fmt(i.kind, i.custodian)}</TableCell>
                    <TableCell className="text-right">{fmt(i.kind, i.difference)}</TableCell>
                    <TableCell>
                      <StatusBadge status={i.status} />
                      {i.event_id && (
                        <div className="mt-1 text-xs">
                          <Link
                            to={`/ops#review-${i.event_id}`}
                            className="underline decoration-dotted underline-offset-2"
                          >
                            Resolve {i.event_id} →
                          </Link>
                        </div>
                      )}
                      {i.importable && (
                        <Button
                          variant="outline"
                          size="sm"
                          className="mt-1 h-7 px-2 text-xs"
                          disabled={importing.isPending}
                          onClick={() =>
                            importing.mutate(i.key, { onSuccess: (ev) => navigate(`/ops#review-${ev.id}`) })
                          }
                        >
                          Import for review
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </Async>
    </>
  )
}
