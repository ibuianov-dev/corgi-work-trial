import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { useFirePlaidWebhook } from "@/api/hooks"
import type { PlaidSandboxWebhook } from "@/api/types"

const ACTIONS: { code: PlaidSandboxWebhook; label: string; what: string }[] = [
  {
    code: "ITEM_LOGIN_REQUIRED",
    label: "Break bank login",
    what: "Really breaks the login in the sandbox; Plaid sends ITEM: ERROR.",
  },
  {
    code: "LOGIN_REPAIRED",
    label: "Send LOGIN_REPAIRED",
    what: "Webhook only: the re-read still decides, so a broken login stays broken.",
  },
  { code: "USER_PERMISSION_REVOKED", label: "Send permission revoked", what: "Customer must link a bank again." },
  { code: "PENDING_DISCONNECT", label: "Send pending disconnect", what: "Warning only; deposits keep working." },
  { code: "NEW_ACCOUNTS_AVAILABLE", label: "Send a notice", what: "Recorded, no effect." },
]

/** Asks the Plaid sandbox to send a webhook for the customer's bank. Plaid calls our public
 *  receiver (PLAID_WEBHOOK_URL), so the signature check runs for real. */
export function PlaidWebhooksCard() {
  const fire = useFirePlaidWebhook()
  return (
    <Card>
      <CardHeader>
        <CardTitle>Plaid webhooks (sandbox)</CardTitle>
        <CardDescription>
          Plaid sends these to our webhook URL, signed. The result shows up below and on Events a few seconds later.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap gap-2">
          {ACTIONS.map((a) => (
            <Button
              key={a.code}
              size="sm"
              variant="outline"
              title={a.what}
              disabled={fire.isPending}
              onClick={() => fire.mutate(a.code)}
            >
              {a.label}
            </Button>
          ))}
        </div>
        {fire.isError && <p className="text-sm text-destructive">{fire.error.message}</p>}
        {fire.data && (
          <p className="text-sm text-muted-foreground">
            Plaid will send <code>{fire.data.code}</code> to <code>{fire.data.webhook_url}</code>.
          </p>
        )}
      </CardContent>
    </Card>
  )
}
