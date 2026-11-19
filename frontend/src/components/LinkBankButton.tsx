import { useEffect, useState } from "react"
import { usePlaidLink } from "react-plaid-link"
import { Button } from "@/components/ui/button"
import { useCreateLinkToken, useLinkBank, useReconnected } from "@/api/hooks"

/** Opens Plaid Link (sandbox). The browser only handles the short-lived link and public
 *  tokens; the backend exchanges them and keeps the access token.
 *  `reconnect` opens Link in update mode for the current bank (same access token, no exchange). */
export function LinkBankButton({
  label,
  variant = "outline",
  onStart,
  reconnect = false,
}: {
  label: string
  variant?: "default" | "outline" | "ghost"
  onStart?: () => void
  reconnect?: boolean
}) {
  const linkToken = useCreateLinkToken()
  const linkBank = useLinkBank()
  const reconnected = useReconnected()
  const [token, setToken] = useState<string | null>(null)

  const { open, ready } = usePlaidLink({
    token,
    onSuccess: (publicToken, metadata) => {
      setToken(null)
      if (reconnect) {
        reconnected.mutate()
        return
      }
      const account = metadata.accounts[0]
      if (publicToken && account) linkBank.mutate({ publicToken, accountId: account.id })
    },
    onExit: () => setToken(null),
  })

  useEffect(() => {
    if (token && ready) open()
  }, [token, ready, open])

  const saving = linkBank.isPending || reconnected.isPending
  const busy = linkToken.isPending || saving || (token !== null && !ready)
  const error = linkToken.error ?? linkBank.error ?? reconnected.error

  return (
    <div className="space-y-1">
      <Button
        variant={variant}
        size="sm"
        disabled={busy}
        onClick={() => {
          onStart?.()
          linkToken.mutate(reconnect, { onSuccess: (d) => setToken(d.link_token) })
        }}
      >
        {saving ? (reconnect ? "Reconnecting…" : "Linking…") : label}
      </Button>
      {error && <p className="text-sm text-destructive">{error.message}</p>}
    </div>
  )
}
