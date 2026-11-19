import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useCorrections } from "@/api/hooks"
import { Link } from "react-router"
import { Async, PageTitle, Ref, Refs } from "@/components/shared"
import { dateTime, pct } from "@/lib/format"

export default function Corrections() {
  const q = useCorrections()
  return (
    <>
      <PageTitle>Corrections</PageTitle>
      <Async q={q} empty={(d) => d.length === 0}>
        {(list) => (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>ID</TableHead>
                <TableHead>Applied</TableHead>
                <TableHead>By</TableHead>
                <TableHead>Reason</TableHead>
                <TableHead>Source</TableHead>
                <TableHead>Journals</TableHead>
                <TableHead>Statement change</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {list.map((c) => (
                <TableRow key={c.id} id={c.id}>
                  <TableCell className="font-mono text-xs">{c.id}</TableCell>
                  <TableCell className="whitespace-nowrap">{dateTime(c.created_at)}</TableCell>
                  <TableCell>{c.created_by}</TableCell>
                  <TableCell className="whitespace-normal">
                    {c.reason}
                    <div className="text-xs text-muted-foreground">{c.type.replaceAll("_", " ")}</div>
                  </TableCell>
                  <TableCell>
                    {c.event_id ? <Ref id={c.event_id} /> : <span className="text-xs">ledger</span>}
                  </TableCell>
                  <TableCell>
                    <Refs ids={c.journal_ids} />
                  </TableCell>
                  <TableCell className="tabular-nums">
                    {c.statement_changes.map((s) => (
                      <div key={s.to_id}>
                        <Link to="/ops/statements" className="underline decoration-dotted underline-offset-2">
                          {s.period}: {pct(s.from_return)} → {pct(s.to_return)}
                        </Link>
                      </div>
                    ))}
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
