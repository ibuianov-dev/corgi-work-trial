import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useIntegrationLog } from "@/api/hooks"
import type { IntegrationLogEntry } from "@/api/types"
import { Async, PageTitle, SourceBadge } from "@/components/shared"
import { dateTime } from "@/lib/format"
import { PlaidWebhooksCard } from "@/pages/ops/PlaidWebhooksCard"

function download(rows: IntegrationLogEntry[]) {
  const blob = new Blob([JSON.stringify(rows, null, 2)], { type: "application/json" })
  const url = URL.createObjectURL(blob)
  const a = Object.assign(document.createElement("a"), { href: url, download: "sandbox-evidence.json" })
  a.click()
  URL.revokeObjectURL(url)
}

export default function Integrations() {
  const q = useIntegrationLog()
  return (
    <>
      <div className="flex items-center justify-between gap-4">
        <PageTitle>Integrations</PageTitle>
        <Button variant="outline" size="sm" disabled={!q.data?.length} onClick={() => q.data && download(q.data)}>
          Export JSON
        </Button>
      </div>
      <PlaidWebhooksCard />
      <p className="text-sm text-muted-foreground">
        Every call to the Alpaca and Plaid sandboxes (→ out) and every webhook Plaid sent us (← in), newest first.
        Personal data, tokens and bank numbers are masked.
      </p>
      <Async q={q} empty={(d) => d.length === 0}>
        {(rows) => (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Time</TableHead>
                <TableHead>Service</TableHead>
                <TableHead>Request</TableHead>
                <TableHead className="text-right">Status</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.id} className="align-top">
                  <TableCell className="whitespace-nowrap">{dateTime(r.at)}</TableCell>
                  <TableCell>
                    <SourceBadge source={r.service} />
                  </TableCell>
                  <TableCell className="max-w-xl whitespace-normal">
                    <details>
                      <summary className="cursor-pointer font-mono text-xs break-all">
                        <span title={r.direction === "in" ? "Webhook received" : "Call we made"}>
                          {r.direction === "in" ? "← in" : "→ out"}
                        </span>{" "}
                        {r.endpoint}
                      </summary>
                      <pre className="mt-2 max-h-64 overflow-auto rounded-md bg-muted p-2 text-xs">
                        {JSON.stringify(r.body, null, 2)}
                      </pre>
                    </details>
                  </TableCell>
                  <TableCell
                    className={`text-right tabular-nums ${r.status && r.status >= 400 ? "text-destructive" : ""}`}
                  >
                    {r.status ?? "—"}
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
