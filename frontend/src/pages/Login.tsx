import { useState, type FormEvent } from "react"
import { Navigate, useNavigate } from "react-router"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { BrandLogo } from "@/components/Brand"
import { useLogin, useMe } from "@/api/hooks"
import { homeFor } from "@/lib/roles"

export default function Login() {
  const me = useMe()
  const login = useLogin()
  const navigate = useNavigate()
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")

  if (me.data) return <Navigate to={homeFor(me.data.role)} replace />

  const submit = (e: FormEvent) => {
    e.preventDefault()
    login.mutate({ email, password }, { onSuccess: (u) => navigate(homeFor(u.role)) })
  }

  return (
    <div className="flex min-h-screen flex-col">
      <header className="border-b">
        <div className="mx-auto flex h-16 max-w-6xl items-center px-4 md:px-8">
          <BrandLogo />
        </div>
      </header>
      <main className="mx-auto grid w-full max-w-6xl flex-1 items-center gap-12 px-4 py-12 md:grid-cols-[1fr_24rem] md:px-8">
        <section className="space-y-8">
          <h1 className="max-w-xl text-4xl font-medium tracking-tight md:text-6xl">
            Invest simply. See how every number is made.
          </h1>
          <p className="max-w-lg text-muted-foreground">
            Pick a model portfolio, fund it from your bank, and follow every deposit, order and monthly return back to
            the records behind it.
          </p>
          <dl className="grid max-w-xl grid-cols-3 border-y">
            {[
              ["Model portfolios", "5"],
              ["Funds", "VTI · BND · VXUS"],
              ["Monthly return", "Modified Dietz"],
            ].map(([k, v], i) => (
              <div key={k} className={`space-y-2 py-4 ${i > 0 ? "border-l pl-4" : "pr-4"}`}>
                <dt className="eyebrow">{k}</dt>
                <dd className="text-base font-medium tracking-tight md:text-lg">{v}</dd>
              </div>
            ))}
          </dl>
        </section>

        <Card className="w-full">
          <CardHeader>
            <CardTitle>Sign in</CardTitle>
            <CardDescription>
              Sign in as a customer or operations reviewer. Demo credentials are in the README.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={submit} className="space-y-4">
              <div className="space-y-1.5">
                <Label htmlFor="email">Email</Label>
                <Input id="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="password">Password</Label>
                <Input
                  id="password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              </div>
              {login.isError && <p className="text-sm text-destructive">{login.error.message}</p>}
              <Button type="submit" size="lg" className="w-full" disabled={login.isPending}>
                {login.isPending ? "Signing in…" : "Sign in"}
              </Button>
            </form>
            <p className="mt-5 border-t pt-4 text-xs text-muted-foreground">
              Sandbox demo: deposits, orders and bank linking run live on Alpaca and Plaid sandboxes; the October
              history, dividends and prices are simulated and labelled.
            </p>
          </CardContent>
        </Card>
      </main>
    </div>
  )
}
