import { useEffect } from "react"
import { useLocation } from "react-router"

const HIGHLIGHT = ["ring-2", "ring-primary/40", "bg-muted/60"]

/** Scroll to `#id` after navigation (rows render once their data loads) and flash it. */
export function useScrollToHash() {
  const { pathname, hash } = useLocation()
  useEffect(() => {
    if (!hash) return
    const id = decodeURIComponent(hash.slice(1))
    let tries = 0
    let clear: number | undefined
    const timer = window.setInterval(() => {
      const el = document.getElementById(id)
      if (!el && ++tries < 50) return
      window.clearInterval(timer)
      if (!el) return
      el.scrollIntoView({ behavior: "smooth", block: "center" })
      el.classList.add(...HIGHLIGHT)
      clear = window.setTimeout(() => el.classList.remove(...HIGHLIGHT), 2000)
    }, 100)
    return () => {
      window.clearInterval(timer)
      window.clearTimeout(clear)
    }
  }, [pathname, hash])
}
