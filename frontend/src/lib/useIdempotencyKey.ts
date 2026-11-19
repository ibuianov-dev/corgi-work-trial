import { useCallback, useState } from "react"

/** One key per user action: kept while the same request is retried, rotated after it succeeds
 *  or when the user changes what they're asking for (e.g. edits the amount). */
export function useIdempotencyKey(): [string, () => void] {
  const [key, setKey] = useState(() => crypto.randomUUID())
  const rotate = useCallback(() => setKey(crypto.randomUUID()), [])
  return [key, rotate]
}
