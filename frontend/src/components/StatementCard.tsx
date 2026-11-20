import type { ReactNode } from "react"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import type { Statement, StatementVersion } from "@/api/types"
import { Ref, Refs, SourceBadge } from "@/components/shared"
import { date, dateTime, money, pct, signedMoney } from "@/lib/format"

/** One month: the original return the customer saw next to the revised one, each with its
 *  full Modified Dietz breakdown. Shared by the customer and ops views. */
export function StatementCard({ s, audience }: { s: Statement; audience: "customer" | "ops" }) {
  const original = s.versions[0]
  const latest = s.versions[s.versions.length - 1]
  const revised = s.versions.length > 1
  const newJournals = latest.inputs.journal_ids.filter((j) => !original.inputs.journal_ids.includes(j))

  return (
    <Card>
      <CardHeader>
        <CardTitle>{s.label}</CardTitle>
        <CardDescription>Monthly return (Modified Dietz)</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {revised && latest.correction && (
          <div className="rounded-md border border-l-4 border-l-brand-orange bg-background p-3 text-sm">
            <p>
              <span className="font-medium">Revised on {date(latest.correction.created_at)}:</span>{" "}
              {latest.correction.reason}
              {audience === "ops" && (
                <span className="text-muted-foreground"> · by {latest.correction.created_by}</span>
              )}
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              Supporting records:{" "}
              {latest.correction.event_id ? (
                <>
                  custodian report <Ref id={latest.correction.event_id} />{" "}
                  {latest.correction.event_source && <SourceBadge source={latest.correction.event_source} />}
                </>
              ) : (
                "ledger reversal by ops (no custodian report)"
              )}{" "}
              · correction <Ref id={latest.correction.id} /> · new ledger entries <Refs ids={newJournals} />
            </p>
          </div>
        )}
        <div className={`grid gap-4 ${revised ? "md:grid-cols-2" : ""}`}>
          <VersionPanel
            v={original}
            title={
              revised
                ? audience === "ops"
                  ? "Original (what the customer saw)"
                  : "Original (what you saw)"
                : "Current"
            }
            muted={revised}
          />
          {revised && <VersionPanel v={latest} title={`Revised (v${latest.version})`} />}
        </div>
      </CardContent>
    </Card>
  )
}

function VersionPanel({ v, title, muted }: { v: StatementVersion; title: string; muted?: boolean }) {
  const i = v.inputs
  return (
    <div className={`rounded-md border p-3 ${muted ? "bg-muted/40" : ""}`}>
      <div className="flex items-center justify-between">
        <p className="font-medium">{title}</p>
        <Badge variant="outline">v{v.version}</Badge>
      </div>
      <p className="text-xs text-muted-foreground">
        Computed {dateTime(v.computed_at)}
        {v.first_viewed_at ? ` · first viewed ${dateTime(v.first_viewed_at)}` : " · not viewed yet"}
      </p>
      <dl className="mt-3 space-y-1 text-sm tabular-nums">
        <Line label={`Starting value (${date(i.bmv_date)})`} value={money(i.bmv)} />
        <Line label="Deposits during the month" value={signedMoney(i.net_flows)} />
        <Line label="Investment gain" value={signedMoney(i.gain)} />
        <Line label={`Ending value (${date(i.emv_date)})`} value={money(i.emv)} />
        <Line label="Monthly return" value={pct(v.return)} strong />
      </dl>

      <details className="mt-3 text-xs">
        <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
          How was this calculated?
        </summary>
        <div className="mt-2 space-y-3 rounded-md bg-muted p-2 tabular-nums">
          <p className="font-medium">R = (EMV − BMV − CF) / (BMV + Σ wᵢ·CFᵢ)</p>

          <Section title={`Ending value (EMV) on ${i.emv_date}`}>
            <Line label="Cash" value={money(i.cash)} />
            {i.holdings.map((h) => (
              <Line
                key={h.symbol}
                label={`${h.symbol}: ${h.quantity} sh × $${h.price}`}
                value={money(h.value)}
                title={h.value}
              />
            ))}
            {i.dividends.map((d) => (
              <Line
                key={d.journal_id}
                label={
                  <>
                    Accrued dividend {d.symbol} (ex {d.ex_date}, paid {d.pay_date}) <Ref id={d.journal_id} />
                  </>
                }
                value={money(d.amount)}
              />
            ))}
            {i.dividends.length === 0 && <Line label="Accrued dividends" value={money(i.accrued_dividends)} />}
            <Line label="EMV" value={money(i.emv)} title={i.emv} strong />
          </Section>

          <Section title="Cash flows (CF): settled deposits, weighted by days invested">
            {i.flows.map((f) => (
              <Line
                key={f.journal_id}
                label={
                  <>
                    {f.date}: {money(f.amount)} × w={f.weight} <Ref id={f.journal_id} />
                  </>
                }
                value={money(f.weighted)}
                title={f.weighted}
              />
            ))}
            <Line label="CF (net deposits)" value={money(i.net_flows)} />
          </Section>

          <Section title="Result">
            <Line label="Numerator: EMV − BMV − CF" value={money(i.gain)} title={i.gain} />
            <Line label="Denominator: BMV + Σ wᵢ·CFᵢ" value={money(i.denominator)} title={i.denominator} />
            <Line label="Return" value={pct(v.return, 4)} title={v.return ?? ""} strong />
          </Section>

          <p className="text-muted-foreground">
            w = (days in month − settlement day) / days in month ({i.days_in_month} days). Prices are from the
            documented price table (simulated). Ledger entries included: <Refs ids={i.journal_ids} />
          </p>
        </div>
      </details>
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <p className="mb-1 font-medium">{title}</p>
      <div className="space-y-0.5">{children}</div>
    </div>
  )
}

function Line({ label, value, strong, title }: { label: ReactNode; value: string; strong?: boolean; title?: string }) {
  return (
    <div className={`flex justify-between gap-4 ${strong ? "font-medium" : ""}`}>
      <span>{label}</span>
      <span title={title}>{value}</span>
    </div>
  )
}
