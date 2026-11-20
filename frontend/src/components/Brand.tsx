import { Link } from "react-router"

/** Square green mark with a simple corgi head (big upright ears, pointed muzzle). Same shape as public/favicon.svg. */
export function CorgiMark({ className = "size-8" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden>
      <rect width="32" height="32" rx="7" className="fill-primary" />
      <path
        d="M5 4.5 13.5 12q2.5-.7 5 0L27 4.5l-.4 11.5Q26 22.5 16 27 6 22.5 5.4 16Z"
        className="fill-primary-foreground"
      />
      <circle cx="12" cy="17.4" r="1.3" className="fill-primary" />
      <circle cx="20" cy="17.4" r="1.3" className="fill-primary" />
      <path d="M14.3 21.2h3.4L16 23.2Z" className="fill-primary" />
    </svg>
  )
}

/** Mark + "Corgi Invest" wordmark. */
export function BrandLogo({ to, sub }: { to?: string; sub?: string }) {
  const body = (
    <span className="flex items-center gap-2.5">
      <CorgiMark />
      <span className="leading-tight">
        <span className="block text-lg font-medium tracking-tight text-primary">Corgi Invest</span>
        {sub && <span className="block text-[0.6875rem] text-muted-foreground">{sub}</span>}
      </span>
    </span>
  )
  return to ? (
    <Link to={to} className="shrink-0">
      {body}
    </Link>
  ) : (
    body
  )
}
