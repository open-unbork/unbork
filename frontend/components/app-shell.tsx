"use client"

import { Suspense, useCallback, useEffect, useState } from "react"
import { usePathname, useSearchParams } from "next/navigation"
import { useTheme } from "next-themes"
import { can, useAuth } from "@/lib/auth"
import { useViewportWidth } from "@/hooks/use-viewport"
import { MobileRail, Rail, ThemeToggle } from "@/components/shell/rail"
import { PANE_STRIP_W, PANE_W, RAIL_W, RAIL_W_EXPANDED } from "@/components/shell/widths"
import { fitWidth, roomFor, useRailLayout } from "@/lib/rail-layout"
import { Pane } from "@/components/shell/pane"
import { Palette } from "@/components/shell/palette"
import { AccountMenu } from "@/components/shell/account-menu"
import { ForcedPasswordChange } from "@/components/shell/forced-password-change"
import { useShellCounts } from "@/components/shell/use-shell-counts"
import { isExtPath, zoneDef, zoneForPath, type ZoneKey } from "@/components/shell/zones"
import { isAuthPage as isAuthPath } from "@/lib/auth-pages"

/** Below this the pane overlays the content instead of sitting beside it. */
const NARROW = 1180
/** Below this the rail moves to the bottom edge and the pane goes away. */
const MOBILE = 640

/**
 * Pattern A: icon rail (four zones, fixed cost) + contextual pane +
 * content. At 1024 the pane becomes an overlay; at 390 the rail is a
 * bottom tab bar. Keyboard: ⌘K palette, `[` toggles the pane, `]`
 * expands or collapses the rail (icons only ↔ icons with names), `t`
 * toggles the theme.
 */
export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname()
  const isAuthPage = isAuthPath(pathname)
  const { user } = useAuth()
  const { resolvedTheme, setTheme } = useTheme()
  const w = useViewportWidth()
  const mobile = w < MOBILE
  const narrow = w < NARROW
  // An extension page (`/ext?page=`) names its zone in the query, which
  // only a Suspense-wrapped child may read in a static export.
  const onExtPage = isExtPath(pathname)
  const [extZone, setExtZone] = useState<ZoneKey | null>(null)
  const zone = onExtPage ? (extZone ?? "overview") : zoneForPath(pathname)
  const hasPane = zoneDef(zone, user).items.length > 0

  // The layout the operator left (C-076), per user in this browser.
  const { layout, setWidth, setCollapsed, setRailExpanded } = useRailLayout()

  // A docked pane is open unless the operator collapsed it, which is
  // remembered. An overlay pane (narrow windows) starts closed, and the
  // operator's toggle only lasts until the next navigation: it is keyed
  // by the path, so it needs no effect to reset.
  const docked = !narrow
  const paneCollapsed = !!layout.cols.pane?.collapsed
  const overlayKey = `overlay:${pathname}`
  const [overlayOpen, setOverlayOpen] = useState<{ key: string; open: boolean } | null>(null)
  const paneOpen = docked ? !paneCollapsed : overlayOpen?.key === overlayKey && overlayOpen.open
  const setPaneOpen = useCallback(
    (v: boolean | ((prev: boolean) => boolean)) => {
      if (docked) {
        const next = typeof v === "function" ? v(!paneCollapsed) : v
        setCollapsed("pane", !next)
        return
      }
      setOverlayOpen((o) => {
        const prev = o?.key === overlayKey && o.open
        return { key: overlayKey, open: typeof v === "function" ? v(prev) : v }
      })
    },
    [docked, paneCollapsed, setCollapsed, overlayKey],
  )
  const [palette, setPalette] = useState(false)
  // Expanded or icon-only rail: part of the remembered layout.
  const railExpanded = layout.rail.expanded
  const toggleRail = useCallback(() => setRailExpanded(!railExpanded), [setRailExpanded, railExpanded])
  const railW = railExpanded ? RAIL_W_EXPANDED : RAIL_W
  // A docked pane's width, kept clear of the page's minimum; an overlay
  // pane uses the default.
  const paneW = docked ? fitWidth("pane", layout.cols.pane?.width, roomFor(w, railW)) : PANE_W
  // Shell queries only run once someone is signed in and off the auth pages,
  // and not while a forced password change refuses every one of them.
  const signedIn = !isAuthPage && !!user && !user.must_change_password
  const counts = useShellCounts(signedIn, can(user, "ai.use"))

  const toggleTheme = useCallback(
    () => setTheme(resolvedTheme === "light" ? "dark" : "light"),
    [resolvedTheme, setTheme],
  )

  useEffect(() => {
    if (isAuthPage) return
    const h = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      const typing = !!t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)
      if ((e.key === "k" || e.key === "K") && (e.metaKey || e.ctrlKey)) {
        e.preventDefault()
        setPalette((p) => !p)
        return
      }
      if (typing || e.metaKey || e.ctrlKey || e.altKey) return
      if (e.key === "[") setPaneOpen((p) => !p)
      if (e.key === "]") toggleRail()
      if (e.key === "t") toggleTheme()
    }
    window.addEventListener("keydown", h)
    return () => window.removeEventListener("keydown", h)
  }, [isAuthPage, toggleTheme, setPaneOpen, toggleRail])

  if (isAuthPage) {
    return <>{children}</>
  }

  const showPane = !mobile && hasPane && paneOpen

  return (
    <div className={`relative flex h-full overflow-hidden ${mobile ? "flex-col" : "flex-row"}`}>
      {!mobile && (
        <Rail
          zone={zone}
          counts={counts}
          onPalette={() => setPalette(true)}
          expanded={railExpanded}
          onToggleExpanded={toggleRail}
        />
      )}

      {showPane && (
        <Pane
          zone={zone}
          counts={counts}
          overlay={narrow}
          left={railW}
          width={paneW}
          onResize={docked ? (px) => setWidth("pane", px) : undefined}
          onClose={() => setPaneOpen(false)}
        />
      )}
      {showPane && narrow && (
        <div className="absolute inset-0 z-20" style={{ left: railW, background: "var(--scrim)" }} onClick={() => setPaneOpen(false)} aria-hidden />
      )}
      {!mobile && hasPane && !paneOpen && (
        <button
          type="button"
          onClick={() => setPaneOpen(true)}
          title="Open pane — ["
          aria-label="Open pane"
          className="shrink-0 border-0 border-r border-line bg-surface text-[9px] text-text-faint"
          style={{ width: PANE_STRIP_W }}
        >
          ›
        </button>
      )}

      <div className="flex min-h-0 min-w-0 flex-1 flex-col bg-bg">
        {mobile && (
          <header className="flex shrink-0 items-center gap-[9px] border-b border-line bg-surface px-3 py-[9px]">
            {/* eslint-disable-next-line @next/next/no-img-element -- static svg, no optimisation needed */}
            <img src="/logo.svg" alt="unbork" width={22} height={22} className="block" />
            <span className="text-[12.5px] font-semibold">{zoneDef(zone, user).label}</span>
            <button type="button" className="btn btn-sm btn-ghost ml-auto" onClick={() => setPalette(true)} aria-label="Search">
              search
            </button>
            <ThemeToggle compact />
            <AccountMenu compact />
          </header>
        )}
        {/* Every screen owns its header and scroll region (PageHead + a
            `.scroll` body), so the shell hands over the whole column. */}
        {/* Nothing behind the forced password change would load: every API
            call is refused until it is done. */}
        <main className="flex min-h-0 min-w-0 flex-1 flex-col">{user?.must_change_password ? null : children}</main>
        <ForcedPasswordChange />
      </div>

      {mobile && <MobileRail zone={zone} counts={counts} />}
      {onExtPage && (
        <Suspense fallback={null}>
          <ExtZoneProbe pathname={pathname} onZone={setExtZone} />
        </Suspense>
      )}
      <Palette open={palette} onClose={() => setPalette(false)} />
    </div>
  )
}

/** Reports the zone of the extension page in `?page=` to the shell. */
function ExtZoneProbe({ pathname, onZone }: { pathname: string; onZone: (z: ZoneKey) => void }) {
  const search = useSearchParams()
  const zone = zoneForPath(pathname, search.toString())
  useEffect(() => onZone(zone), [zone, onZone])
  return null
}
