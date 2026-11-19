import { useState, type FormEvent } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { useDeposit, usePortfolio } from "@/api/hooks"
import { LinkBankButton } from "@/components/LinkBankButton"
import { Async, Figure, PageTitle, SkeletonFigure, SkeletonTable, SourceBadge } from "@/components/shared"
import { date, money } from "@/lib/format"

export default function Cash() {
  const q = usePortfolio()
  const deposit = useDeposit()
  const [amount, setAmount] = useState("")

  const submit = (e: FormEvent) => {
    e.preventDefault()
    deposit.mutate(amount, { onSuccess: () => setAmount("") })
  }

  return (
    <>
      <PageTitle>Cash</PageTitle>
      <Async
        q={q}
        skeleton={
          <>
            <SkeletonFigure large />
            <SkeletonTable rows={2} />
          </>
        }
      >
      {(p) => (
        <>
          <div>
            <Figure label="Available to invest" value={money(p.available_cash)} large />
            {Number(p.reserved_cash) !== 0 && (
              <p className="text-sm text-muted-foreground">{money(p.reserved_cash)} reserved for open orders</p>
            )}
          </div>

          {p.pending_deposits.length > 0 && (
            <section className="space-y-2">
              <h2 className="font-medium">On the way</h2>
              {p.pending_deposits.map((t) => (
                <div key={t.id} className="flex justify-between border-b py-2 text-sm tabular-nums">
                  <span>{money(t.amount)}</span>
                  <span className="text-muted-foreground">Available {date(t.available_from)}</span>
                </div>
              ))}
            </section>
          )}

          <section className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 font-medium">
                Deposit from {p.bank.account_name} ••{p.bank.mask} <SourceBadge source={p.bank.source} />
              </h2>
              <LinkBankButton label={p.bank.source === "plaid" ? "Change bank" : "Link bank with Plaid"} />
            </div>
            {p.bank.funding === "plaid_processor_pending" && (
              <p className="text-xs text-muted-foreground">Waiting for the custodian to approve this bank, usually under a minute.</p>
            )}
            {p.bank.funding === "alpaca_test_bank" && p.bank.source === "plaid" && (
              <p className="text-xs text-muted-foreground">
                The custodian didn't accept this bank, so deposits use Alpaca's test bank (sandbox fallback).
              </p>
            )}
            <form onSubmit={submit} className="flex max-w-sm gap-2">
              <Input placeholder="0.00" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
              <Button type="submit" disabled={deposit.isPending}>Deposit</Button>
            </form>
            {deposit.isError && <p className="text-sm text-destructive">{deposit.error.message}</p>}
            {deposit.data && (
              <p className="text-sm text-muted-foreground">
                {money(deposit.data.amount)} is on the way. Available {date(deposit.data.available_from)}.
              </p>
            )}
          </section>
        </>
      )}
      </Async>
    </>
  )
}
