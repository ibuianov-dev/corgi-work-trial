import { useState, type FormEvent } from "react"
import { Link } from "react-router"
import { useIdempotencyKey } from "@/lib/useIdempotencyKey"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useInvest, useOrders, usePortfolio } from "@/api/hooks"
import { Async, PageTitle, SkeletonFigure, SourceBadge, StatusBadge } from "@/components/shared"
import { date, money, pct } from "@/lib/format"

export default function Invest() {
  const portfolio = usePortfolio()
  const orders = useOrders()
  const invest = useInvest()
  const [amount, setAmount] = useState("")
  const [key, rotateKey] = useIdempotencyKey()

  const submit = (e: FormEvent) => {
    e.preventDefault()
    invest.mutate(
      { amount, key },
      {
        onSuccess: () => {
          setAmount("")
          rotateKey()
        },
      },
    )
  }

  return (
    <>
      <PageTitle>Invest</PageTitle>
      <Async q={portfolio} skeleton={<SkeletonFigure />}>
        {(p) => (
          <section className="space-y-3">
            <div>
              <h2 className="font-medium">Model portfolio</h2>
              <p className="text-sm text-muted-foreground">
                {p.holdings.map((h) => `${h.symbol} ${pct(h.target_weight, 0).slice(1)}`).join(" · ")}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span className="text-muted-foreground">Orders go to</span>
              {p.funding_mode === "live" ? (
                <>
                  <SourceBadge source="alpaca" />
                  <span className="text-muted-foreground">fills during market hours (9:30–4:00 ET)</span>
                </>
              ) : (
                <>
                  <SourceBadge source="simulated:alpaca" />
                  <span className="text-muted-foreground">fills in a few seconds</span>
                </>
              )}
              <Link to="/app/cash" className="text-muted-foreground underline underline-offset-2 hover:text-foreground">
                change
              </Link>
            </div>
            <form onSubmit={submit} className="flex max-w-sm gap-2">
              <Input
                placeholder="0.00"
                inputMode="decimal"
                value={amount}
                onChange={(e) => {
                  setAmount(e.target.value)
                  rotateKey()
                }}
              />
              <Button type="submit" disabled={invest.isPending}>
                Invest
              </Button>
            </form>
            <p className="text-sm text-muted-foreground">
              {p.funding_mode === "live" && p.live_available_cash !== null
                ? `${money(p.live_available_cash)} available at Alpaca`
                : `${money(p.available_cash)} available`}
            </p>
            {invest.isError && <p className="text-sm text-destructive">{invest.error.message}</p>}
          </section>
        )}
      </Async>

      <section className="space-y-2">
        <h2 className="flex items-center gap-2 font-medium">Orders</h2>
        <Async q={orders} empty={(d) => d.length === 0}>
          {(list) => (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Date</TableHead>
                  <TableHead>Fund</TableHead>
                  <TableHead className="text-right">Amount</TableHead>
                  <TableHead className="text-right">Filled</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Source</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody className="tabular-nums">
                {list.map((o) => (
                  <TableRow key={o.id}>
                    <TableCell>{date(o.submitted_at)}</TableCell>
                    <TableCell className="font-medium">{o.symbol}</TableCell>
                    <TableCell className="text-right">{money(o.notional)}</TableCell>
                    <TableCell className="text-right">
                      {o.filled_qty ? `${o.filled_qty} @ ${money(o.filled_avg_price!)}` : "—"}
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={o.status} />
                    </TableCell>
                    <TableCell>
                      <SourceBadge source={o.source} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Async>
      </section>
    </>
  )
}
