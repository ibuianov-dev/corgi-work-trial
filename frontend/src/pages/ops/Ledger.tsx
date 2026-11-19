import { useState } from "react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useLedger, useReverseJournal } from "@/api/hooks"
import { Async, PageTitle, Ref } from "@/components/shared"
import { useIdempotencyKey } from "@/lib/useIdempotencyKey"
import { date, dateTime } from "@/lib/format"

/** Undo a wrong journal: appends its negation on the same effective date (never an edit). */
function ReverseControl({ journalId }: { journalId: string }) {
  const reverse = useReverseJournal()
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState("")
  const [confirming, setConfirming] = useState(false)
  const [key, rotateKey] = useIdempotencyKey()

  if (!open)
    return (
      <Button variant="ghost" size="sm" className="mt-1 h-7 px-2 text-xs" onClick={() => setOpen(true)}>
        Reverse…
      </Button>
    )
  return (
    <div className="mt-2 space-y-2 rounded-md bg-muted/50 p-2 text-xs">
      <p className="text-muted-foreground">
        Posts the exact opposite of {journalId} on its effective date. Any statement for that month or later gets a new
        version; the original stays visible.
      </p>
      <Input
        value={reason}
        onChange={(ev) => {
          setReason(ev.target.value)
          setConfirming(false)
          rotateKey()
        }}
        placeholder="Reason (required)"
        className="h-8 max-w-md text-xs"
      />
      {reverse.isError && <p className="text-destructive">{reverse.error.message}</p>}
      <div className="flex gap-2">
        {!confirming ? (
          <Button size="sm" disabled={!reason.trim()} onClick={() => setConfirming(true)}>
            Reverse {journalId}
          </Button>
        ) : (
          <Button
            size="sm"
            variant="destructive"
            disabled={reverse.isPending}
            onClick={() => reverse.mutate({ journalId, reason, key })}
          >
            Confirm reversal
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
    </div>
  )
}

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
                    {j.reversed_by && (
                      <>
                        {" · reversed by "}
                        <Ref id={j.reversed_by} />
                      </>
                    )}
                  </p>
                  {j.reversible && <ReverseControl journalId={j.id} />}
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
