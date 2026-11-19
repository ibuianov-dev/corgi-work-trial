import { useState, type FormEvent } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { useDeposit, usePortfolio, useSimulatedFunding } from "@/api/hooks"
import { LinkBankButton } from "@/components/LinkBankButton"
import { useIdempotencyKey } from "@/lib/useIdempotencyKey"
import { Async, Figure, PageTitle, SkeletonFigure, SkeletonTable, SourceBadge } from "@/components/shared"
import { date, money } from "@/lib/format"

export default function Cash() {
  const q = usePortfolio()
  const deposit = useDeposit()
  const switching = useSimulatedFunding()
  const [amount, setAmount] = useState("")
  const [key, rotateKey] = useIdempotencyKey()

  const submit = (e: FormEvent) => {
    e.preventDefault()
    deposit.mutate(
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
        {(p) => {
          const live = p.funding_mode === "live"
          const plaidBank = p.bank.source === "plaid"
          const disconnected = plaidBank && p.bank.connection !== "ok"
          return (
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

              <section className="space-y-3">
                <div className="space-y-2">
                  <h2 className="font-medium">Fund from</h2>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant={live ? "outline" : "default"}
                      disabled={switching.isPending}
                      onClick={() => {
                        deposit.reset()
                        if (live) switching.mutate()
                      }}
                    >
                      Simulated bank
                    </Button>
                    <LinkBankButton
                      label={live ? "Plaid bank · live (change)" : "Plaid bank · live"}
                      variant={live ? "default" : "outline"}
                      onStart={() => deposit.reset()}
                    />
                  </div>
                  {switching.isError && <p className="text-sm text-destructive">{switching.error.message}</p>}
                  {!live && (
                    <p className="text-xs text-muted-foreground">
                      Plaid sandbox login that Alpaca approves: username <code>user_custom</code> with the Alex Rivera
                      password from the README. <code>user_good</code> works too but falls back to Alpaca's test bank.
                    </p>
                  )}
                </div>

                <div className="space-y-1 text-sm">
                  <p className="flex flex-wrap items-center gap-2">
                    {live ? `${p.bank.institution} · ` : ""}
                    {p.bank.account_name} ••{p.bank.mask} <SourceBadge source={p.bank.source} />
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {!live && "Deposits settle on the simulated custodian in about 30 seconds."}
                    {p.bank.funding === "plaid_processor" &&
                      "Deposits are checked against your bank balance (Plaid) and pulled by Alpaca. Sandbox ACH takes about 5 minutes."}
                    {p.bank.funding === "plaid_processor_pending" &&
                      "Alpaca is checking this bank (about a minute). Deposits unlock once it's approved."}
                    {p.bank.funding === "alpaca_test_bank_pending" &&
                      "Alpaca didn't accept this bank: the owner's name must match the account holder (Alex Rivera). Switching to Alpaca's test bank, about a minute."}
                    {p.bank.funding === "alpaca_test_bank" &&
                      "Alpaca didn't accept this bank (owner's name must match Alex Rivera), so deposits use Alpaca's test bank."}
                  </p>
                </div>

                {disconnected && (
                  <div role="alert" className="max-w-xl space-y-2 rounded-md border border-destructive/40 p-3 text-sm">
                    <p className="font-medium">
                      {p.bank.connection === "revoked"
                        ? "Access to your bank was removed"
                        : "Your bank needs to be reconnected"}
                    </p>
                    <p className="text-muted-foreground">
                      {p.bank.connection === "revoked"
                        ? "Deposits from this bank are paused. Link a bank again to keep depositing."
                        : "Your bank asked you to sign in again. Deposits from it are paused until you do. Nothing already in your account is affected."}
                      {p.bank.connection_error && (
                        <>
                          {" "}
                          (Plaid: <code>{p.bank.connection_error}</code>)
                        </>
                      )}
                    </p>
                    {p.bank.connection === "revoked" ? (
                      <LinkBankButton label="Link a bank" variant="default" onStart={() => deposit.reset()} />
                    ) : (
                      <LinkBankButton
                        label="Reconnect bank"
                        variant="default"
                        reconnect
                        onStart={() => deposit.reset()}
                      />
                    )}
                  </div>
                )}
                {plaidBank && !disconnected && p.bank.disconnect_at && (
                  <div className="max-w-xl space-y-2 rounded-md border p-3 text-sm">
                    <p>
                      Your bank connection ends on {date(p.bank.disconnect_at)}. Reconnect before then to keep
                      depositing.
                    </p>
                    <LinkBankButton label="Reconnect bank" reconnect onStart={() => deposit.reset()} />
                  </div>
                )}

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
                  <Button
                    type="submit"
                    disabled={deposit.isPending || disconnected || p.bank.funding.endsWith("_pending")}
                  >
                    Deposit
                  </Button>
                </form>
                {deposit.isError && <p className="text-sm text-destructive">{deposit.error.message}</p>}
                {deposit.data && (
                  <p className="text-sm text-muted-foreground">
                    {money(deposit.data.amount)} is on the way. Available {date(deposit.data.available_from)}.
                  </p>
                )}
              </section>
            </>
          )
        }}
      </Async>
    </>
  )
}
