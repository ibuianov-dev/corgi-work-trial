import { Badge } from "@/components/ui/badge"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useLedger } from "@/api/hooks"
import { Async, PageTitle, Ref } from "@/components/shared"
import { date, dateTime } from "@/lib/format"

export default function LedgerPage() {
  const q = useLedger()
  return (
    <>
      <PageTitle>Ledger</PageTitle>
      <Async q={q}>
        {(l) => (
          <>
            <section className="space-y-2">
              <h2 className="font-medium">Balances</h2>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Account</TableHead>
                    <TableHead>Unit</TableHead>
                    <TableHead className="text-right">Balance</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody className="tabular-nums">
                  {l.balances.map((b) => (
                    <TableRow key={`${b.account}-${b.unit}`}>
                      <TableCell className="font-mono text-xs">{b.account}</TableCell>
                      <TableCell>{b.unit}</TableCell>
                      <TableCell className="text-right">{b.amount}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </section>

            <section className="space-y-3">
              <h2 className="font-medium">Journals</h2>
              {l.journals.map((j) => (
                <div key={j.id} id={j.id} className="rounded-lg border p-3 text-sm">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-medium">{j.id}</span>
                    <Badge variant="outline">{j.kind}</Badge>
                    {j.zero_sum && <Badge variant="secondary">balanced</Badge>}
                    <span className="text-xs text-muted-foreground">
                      effective {date(j.effective_date)} · posted {dateTime(j.posted_at)}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {j.origin_type} <Ref id={j.origin_id} /> · {j.created_by}
                    {j.reason && ` · ${j.reason}`}
                    {j.reverses_journal_id && (
                      <>
                        {" · reverses "}
                        <Ref id={j.reverses_journal_id} />
                      </>
                    )}
                  </p>
                  <Table className="mt-2">
                    <TableBody className="tabular-nums">
                      {j.entries.map((e, i) => (
                        <TableRow key={i}>
                          <TableCell className="font-mono text-xs">{e.account}</TableCell>
                          <TableCell>{e.unit}</TableCell>
                          <TableCell className="text-right">{e.amount}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              ))}
            </section>
          </>
        )}
      </Async>
    </>
  )
}
