import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useEvents, useResolveEvent } from "@/api/hooks"
import { ReportDividendCard } from "@/pages/ops/ReportDividendCard"
import { useIdempotencyKey } from "@/lib/useIdempotencyKey"
import type { ExternalEvent, ResolveAction } from "@/api/types"
import { Async, PageTitle, Refs, SourceBadge, StatusBadge } from "@/components/shared"
import { dateTime, money } from "@/lib/format"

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
              .filter((e) => e.status === "pending_review" && e.actions.length > 0)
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

/** What each action does, in words ops can check before confirming. */
function describe(e: ExternalEvent, action: ResolveAction): { label: string; effect: string } {
  const amount = money(e.payload.amount ?? "0")
  if (action === "apply")
    return {
      label: "Apply dividend",
      effect: `Posts the dividend on its ex-date (${e.payload.ex_date}) and pay date (${e.payload.pay_date}) and creates a new version of every affected statement. The customer keeps seeing the original next to the revision.`,
    }
  if (action === "accept_custodian" && e.type === "dividend.reported")
    return {
      label: `Accept custodian's ${amount}`,
      effect:
        "Posts the custodian's amount (the cash that actually moves) and keeps our expected amount next to it on the journals. Affected statements get a new version.",
    }
  if (action === "accept_custodian")
    return {
      label: `Record ${amount} deposit`,
      effect:
        "Records the deposit as the custodian settled it: a deposit journal (a contribution, never a gain) and, if we had no record, a transfer. Affected statements get a new version.",
    }
  return {
    label: "Dismiss",
    effect: "Closes the event without posting anything. The reason is kept on the correction.",
  }
}

function ReviewPanel({ e }: { e: ExternalEvent }) {
  const resolve = useResolveEvent()
  const [reason, setReason] = useState("")
  const [key, rotateKey] = useIdempotencyKey() // one per decision; a retried click replays it
  const [chosen, setChosen] = useState<ResolveAction | null>(null)

  return (
    <Card id={`review-${e.id}`}>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          Needs review <SourceBadge source={e.source} />
          <span className="font-mono text-xs font-normal text-muted-foreground">{e.id}</span>
        </CardTitle>
        <CardDescription>{e.summary}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {e.review_note && <p>{e.review_note}</p>}
        <Input
          value={reason}
          onChange={(ev) => {
            setReason(ev.target.value)
            setChosen(null)
            rotateKey()
          }}
          placeholder="Reason (required)"
          className="max-w-md"
        />
        {resolve.isError && <p className="text-destructive">{resolve.error.message}</p>}
        {chosen === null ? (
          <div className="flex flex-wrap gap-2">
            {e.actions.map((a) => (
              <Button
                key={a}
                variant={a === "dismiss" ? "outline" : "default"}
                disabled={!reason.trim()}
                onClick={() => {
                  setChosen(a)
                  rotateKey()
                }}
              >
                {describe(e, a).label}
              </Button>
            ))}
          </div>
        ) : (
          <div className="space-y-2">
            <p className="text-muted-foreground">{describe(e, chosen).effect}</p>
            <div className="flex gap-2">
              <Button
                disabled={resolve.isPending}
                onClick={() => resolve.mutate({ eventId: e.id, action: chosen, reason, key })}
              >
                Confirm: {describe(e, chosen).label}
              </Button>
              <Button variant="ghost" onClick={() => setChosen(null)}>
                Cancel
              </Button>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
