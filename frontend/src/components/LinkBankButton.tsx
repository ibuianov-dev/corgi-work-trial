import { useEffect, useState } from "react"
import { usePlaidLink } from "react-plaid-link"
import { Button } from "@/components/ui/button"
import { useCreateLinkToken, useLinkBank } from "@/api/hooks"

/** Opens Plaid Link (sandbox). The browser only handles the short-lived link and public
 *  tokens; the backend exchanges them and keeps the access token. */
export function LinkBankButton({
  label,
  variant = "outline",
  onStart,
}: {
  label: string
  variant?: "default" | "outline" | "ghost"
  onStart?: () => void
}) {
  const linkToken = useCreateLinkToken()
  const linkBank = useLinkBank()
  const [token, setToken] = useState<string | null>(null)

  const { open, ready } = usePlaidLink({
    token,
    onSuccess: (publicToken, metadata) => {
      setToken(null)
      const account = metadata.accounts[0]
      if (publicToken && account) linkBank.mutate({ publicToken, accountId: account.id })
    },
    onExit: () => setToken(null),
  })

  useEffect(() => {
    if (token && ready) open()
  }, [token, ready, open])

  const busy = linkToken.isPending || linkBank.isPending || (token !== null && !ready)
  const error = linkToken.error ?? linkBank.error

  return (
    <div className="space-y-1">
      <Button
        variant={variant}
        size="sm"
        disabled={busy}
        onClick={() => {
          onStart?.()
          linkToken.mutate(undefined, { onSuccess: (d) => setToken(d.link_token) })
        }}
      >
        {linkBank.isPending ? "Linking…" : label}
      </Button>
      {error && <p className="text-sm text-destructive">{error.message}</p>}
    </div>
  )
}
