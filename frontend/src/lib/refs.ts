import { createContext } from "react"

/** True inside the ops app: record ids (J-…, E-…, C-…) become links to the supporting record. */
export const RefLinksContext = createContext(false)

export function hrefForRef(id: string): string | null {
  if (id.startsWith("J-")) return `/ops/ledger#${id}`
  if (id.startsWith("E-")) return `/ops#${id}`
  if (id.startsWith("C-")) return `/ops/corrections#${id}`
  return null
}
