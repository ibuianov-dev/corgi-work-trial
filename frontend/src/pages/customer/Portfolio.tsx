import { Link } from "react-router"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { usePortfolio } from "@/api/hooks"
import { Async, Figure, PageTitle, SkeletonFigure, SkeletonTable, SourceBadge } from "@/components/shared"
import { date, money, pct, signedMoney } from "@/lib/format"

export default function Portfolio() {
  const q = usePortfolio()
  return (
    <>
      <PageTitle>Portfolio</PageTitle>
      <Async
        q={q}
        skeleton={
          <>
            <SkeletonFigure large />
            <div className="grid grid-cols-2 gap-6 sm:grid-cols-3">
              <SkeletonFigure />
              <SkeletonFigure />
              <SkeletonFigure />
            </div>
            <SkeletonTable rows={3} />
          </>
        }
      >
        {(p) => (
          <>
            <Figure label="Account value" value={money(p.account_value)} large />

            <div className="grid grid-cols-2 gap-6 border-y py-5 sm:grid-cols-3 sm:gap-0 sm:divide-x sm:*:px-6 sm:*:first:pl-0">
              <Figure label="Contributions" value={money(p.contributions)} />
              <Figure label="Investment gain" value={signedMoney(p.investment_gain)} />
              {p.latest_return && (
                <div>
                  <Figure label={`${p.latest_return.label} return`} value={pct(p.latest_return.value)} />
                  {p.latest_return.revised && (
                    <Link to="/app/statements" className="text-xs text-muted-foreground underline">
                      Revised · see details
                    </Link>
                  )}
                </div>
              )}
            </div>

            <section className="space-y-2">
              <h2 className="font-medium">Holdings</h2>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Fund</TableHead>
                    <TableHead className="text-right">Shares</TableHead>
                    <TableHead className="text-right">Price</TableHead>
                    <TableHead className="text-right">Value</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody className="tabular-nums">
                  {p.holdings.map((h) => (
                    <TableRow key={h.symbol}>
                      <TableCell className="font-medium">{h.symbol}</TableCell>
                      <TableCell className="text-right">{h.quantity}</TableCell>
                      <TableCell className="text-right">{money(h.price)}</TableCell>
                      <TableCell className="text-right">{money(h.market_value)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <p className="flex items-center gap-2 text-xs text-muted-foreground">
                Prices as of {date(p.as_of)} <SourceBadge source="simulated:price_table" />
              </p>
            </section>
          </>
        )}
      </Async>
    </>
  )
}
