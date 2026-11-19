import { useState, type FormEvent } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { useReportDividend } from "@/api/hooks"
import { Ref, SourceBadge } from "@/components/shared"

const FUNDS = ["BND", "VTI", "VXUS"]

/** Plays the custodian: reports a dividend (the Alpaca sandbox can't produce them). A report
 *  whose ex-date falls in a month with a statement waits for review below. */
export function ReportDividendCard() {
  const report = useReportDividend()
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({ symbol: "BND", ex_date: "", pay_date: "", rate_per_share: "" })
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value })

  const submit = (e: FormEvent) => {
    e.preventDefault()
    report.mutate(form)
  }

  if (!open) {
    return (
      <div className="flex items-center gap-2">
        <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
          Report a custodian dividend…
        </Button>
        <SourceBadge source="simulated:alpaca" />
      </div>
    )
  }

  return (
    <form onSubmit={submit} className="space-y-3 rounded-lg border p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <p className="flex items-center gap-2 font-medium">
          Custodian dividend report <SourceBadge source="simulated:alpaca" />
        </p>
        <Button type="button" variant="ghost" size="sm" onClick={() => setOpen(false)}>
          Close
        </Button>
      </div>
      <div className="grid gap-3 sm:grid-cols-4">
        <div className="space-y-1">
          <Label htmlFor="div-symbol">Fund</Label>
          <select
            id="div-symbol"
            value={form.symbol}
            onChange={set("symbol")}
            className="h-8 w-full rounded-lg border border-input bg-transparent px-2"
          >
            {FUNDS.map((f) => (
              <option key={f}>{f}</option>
            ))}
          </select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="div-ex">Ex-date</Label>
          <Input id="div-ex" type="date" value={form.ex_date} onChange={set("ex_date")} required />
        </div>
        <div className="space-y-1">
          <Label htmlFor="div-pay">Pay date</Label>
          <Input id="div-pay" type="date" value={form.pay_date} onChange={set("pay_date")} required />
        </div>
        <div className="space-y-1">
          <Label htmlFor="div-rate">Per share (USD)</Label>
          <Input
            id="div-rate"
            inputMode="decimal"
            placeholder="0.205"
            value={form.rate_per_share}
            onChange={set("rate_per_share")}
            required
          />
        </div>
      </div>
      <Button type="submit" size="sm" disabled={report.isPending}>
        {report.isPending ? "Reporting…" : "Send report"}
      </Button>
      {report.isError && <p className="text-destructive">{report.error.message}</p>}
      {report.data && (
        <p className="text-muted-foreground">
          Received as <Ref id={report.data.id} />: {report.data.summary}.{" "}
          {report.data.status === "pending_review"
            ? "Its ex-date falls in a month with a statement, so it needs review below."
            : "Posted automatically (no statement for that month yet)."}
        </p>
      )}
    </form>
  )
}
