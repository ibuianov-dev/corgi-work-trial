import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useTransactions } from "@/api/hooks"
import { Async, PageTitle, SourceBadge, StatusBadge } from "@/components/shared"
import { date, signedMoney } from "@/lib/format"

export default function Activity() {
  const tx = useTransactions()
  return (
    <>
      <PageTitle>Activity</PageTitle>
      <Async q={tx} empty={(d) => d.length === 0}>
        {(rows) => (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Date</TableHead>
                <TableHead>Description</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Cash</TableHead>
                <TableHead>Record</TableHead>
                <TableHead>Source</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody className="tabular-nums">
              {rows.map((r) => (
                <TableRow key={r.id}>
                  <TableCell>{date(r.date)}</TableCell>
                  <TableCell className="whitespace-normal">
                    {r.description}
                    {r.available_from && (
                      <div className="text-xs text-muted-foreground">Available {date(r.available_from)}</div>
                    )}
                  </TableCell>
                  <TableCell>
                    <StatusBadge status={r.status} />
                  </TableCell>
                  <TableCell className="text-right">{signedMoney(r.amount)}</TableCell>
                  <TableCell className="font-mono text-xs">{r.journal_id ?? "—"}</TableCell>
                  <TableCell>
                    <SourceBadge source={r.source} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Async>
    </>
  )
}
