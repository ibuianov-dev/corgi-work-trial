// Display-only formatting. Values stay strings everywhere else; Number() is used here
// purely to render, never to compute a figure that is shown as a result.

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" })

export const money = (v: string) => usd.format(Number(v))

/** "+$1.00" / "−$1.00" — sign comes from the string, not from math. */
export const signedMoney = (v: string) => {
  const neg = v.startsWith("-")
  const body = usd.format(Number(neg ? v.slice(1) : v))
  return Number(v) === 0 ? body : `${neg ? "−" : "+"}${body}`
}

export const pct = (ratio: string | null, dp = 2) => {
  if (ratio === null) return "—"
  const s = (Number(ratio) * 100).toFixed(dp)
  return `${s.startsWith("-") ? "−" + s.slice(1) : "+" + s}%`
}

export const date = (iso: string) =>
  new Date(iso.length === 10 ? `${iso}T00:00:00` : iso).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  })

export const dateTime = (iso: string) =>
  new Date(iso).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  })
