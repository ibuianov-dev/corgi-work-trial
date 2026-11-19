import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useApplyDividend, useEvents } from "@/api/hooks"
import { ReportDividendCard } from "@/pages/ops/ReportDividendCard"
import { useIdempotencyKey } from "@/lib/useIdempotencyKey"
import type { ExternalEvent } from "@/api/types"
import { Async, PageTitle, Refs, SourceBadge, StatusBadge } from "@/components/shared"
import { dateTime } from "@/lib/format"

/** How the event reached us: Plaid pushes webhooks, Alpaca and the simulated custodian are polled. */
function arrivedBy(e: ExternalEvent) {
  if (e.source === "plaid") return "webhook"
  if (e.type === "dividend.reported") return "ops report"
  return "polled"
}

export default function Events() {
  const q = useEvents()
  return (
    <>
      <PageTitle>Events</PageTitle>
      <ReportDividendCard />
      <Async q={q} empty={(d) => d.length === 0}>
        {(list) => (
          <>
            {list
              .filter((e) => e.status === "pending_review" && e.type === "dividend.reported")
              .map((e) => (
                <ReviewPanel key={e.id} e={e} />
              ))}
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>ID</TableHead>
                  <TableHead>Received</TableHead>
                  <TableHead>Event</TableHead>
                  <TableHead>Source</TableHead>
                  <TableHead className="text-right">Deliveries</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Journals</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.map((e) => (
                  <TableRow key={e.id} id={e.id}>
                    <TableCell className="font-mono text-xs">{e.id}</TableCell>
                    <TableCell className="whitespace-nowrap">{dateTime(e.received_at)}</TableCell>
                    <TableCell className="whitespace-normal">
                      {e.summary}
                      <div className="font-mono text-xs text-muted-foreground">{e.external_id}</div>
                    </TableCell>
                    <TableCell>
                      <SourceBadge source={e.source} />
                      <div className="text-xs text-muted-foreground">{arrivedBy(e)}</div>
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{e.deliveries}</TableCell>
                    <TableCell>
                      <StatusBadge status={e.status} />
                    </TableCell>
                    <TableCell>
                      <Refs ids={e.journal_ids} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </>
        )}
      </Async>
    </>
  )
}

function ReviewPanel({ e }: { e: ExternalEvent }) {
  const apply = useApplyDividend()
  const [reason, setReason] = useState("")
  const [key, rotateKey] = useIdempotencyKey() // one per decision; a retried click replays it
  const [confirming, setConfirming] = useState(false)

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          Needs review <SourceBadge source={e.source} />
        </CardTitle>
        <CardDescription>{e.summary}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <p className="text-muted-foreground">
          Posts the dividend on its ex-date ({e.payload.ex_date}) and pay date ({e.payload.pay_date}) and creates a new
          version of every affected statement. The customer keeps seeing the original next to the revision.
        </p>
        <Input
          value={reason}
          onChange={(ev) => {
            setReason(ev.target.value)
            setConfirming(false)
            rotateKey()
          }}
          placeholder="Reason (required)"
          className="max-w-md"
        />
        {apply.isError && <p className="text-destructive">{apply.error.message}</p>}
        {!confirming ? (
          <Button disabled={!reason.trim()} onClick={() => setConfirming(true)}>
            Apply dividend
          </Button>
        ) : (
          <div className="flex gap-2">
            <Button disabled={apply.isPending} onClick={() => apply.mutate({ eventId: e.id, reason, key })}>
              Confirm
            </Button>
            <Button variant="ghost" onClick={() => setConfirming(false)}>
              Cancel
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
