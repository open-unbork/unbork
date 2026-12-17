"use client"

import { useCallback, useMemo, useSyncExternalStore } from "react"
import { useAuth } from "@/lib/auth"
import { COLLAPSED_STRIP_W, COLUMN_LIMITS, CONTENT_MIN_W, RAIL_W, RAIL_W_EXPANDED, type ResizableColumn } from "@/components/shell/widths"

/**
 * The shell's layout as an operator left it (C-076): the rail expanded or
 * not, and each resizable column's width and collapsed state. Remembered
 * in this browser, per signed-in user (`unbork.layout.<user id>`), so two
 * people sharing a browser each get their own. Like `useLocalPref`, it is a
 * viewer convenience: nothing on the server reads it, and storage that
 * throws only means the defaults.
 *
 * Several components read it at once (the shell, the Assistant's list,
 * the plan review, the account menu's Reset layout), so it is one small
 * store per key that all of them subscribe to.
 */
export interface ColumnState {
  width?: number
  collapsed?: boolean
}

export interface RailLayout {
  rail: { expanded: boolean }
  cols: Partial<Record<ResizableColumn, ColumnState>>
}

export const DEFAULT_LAYOUT: RailLayout = { rail: { expanded: false }, cols: {} }

/** The per-browser rail preference from before C-076, carried over once. */
export const LEGACY_RAIL_KEY = "unbork.rail"

export function layoutKey(userId: number | null | undefined): string {
  return `unbork.layout.${userId ?? "anon"}`
}

/** A width inside the column's limits. */
export function clampWidth(col: ResizableColumn, width: number): number {
  const { min, max } = COLUMN_LIMITS[col]
  return Math.round(Math.min(max, Math.max(min, width)))
}

/**
 * The width to draw: the stored one (or the default), clamped to the
 * column's limits and to `room`, the px the window has left for it once
 * the page keeps `CONTENT_MIN_W`. Never below the column's minimum.
 */
export function fitWidth(col: ResizableColumn, stored: number | undefined, room?: number): number {
  const w = clampWidth(col, stored ?? COLUMN_LIMITS[col].def)
  if (room === undefined) return w
  return Math.max(COLUMN_LIMITS[col].min, Math.min(w, Math.floor(room)))
}

/** The px the rail and a docked pane take in this layout, as drawn at
 *  most (the shell may narrow the pane further on a small window). */
export function shellWidth(layout: RailLayout): number {
  const rail = layout.rail.expanded ? RAIL_W_EXPANDED : RAIL_W
  const pane = layout.cols.pane?.collapsed ? COLLAPSED_STRIP_W : fitWidth("pane", layout.cols.pane?.width)
  return rail + pane
}

/** `room` for a column beside `others` px of other columns in a window `viewport` wide. */
export function roomFor(viewport: number, others: number): number {
  return viewport - others - CONTENT_MIN_W
}

/** Parse what is stored; unreadable or missing parts read as defaults. */
export function parseLayout(raw: string | null, legacyRail: string | null): RailLayout {
  let stored: Partial<RailLayout> | null = null
  try {
    stored = raw ? (JSON.parse(raw) as Partial<RailLayout>) : null
  } catch {
    stored = null
  }
  if (!stored || typeof stored !== "object") {
    let expanded = false
    try {
      expanded = !!(legacyRail && (JSON.parse(legacyRail) as { expanded?: boolean }).expanded)
    } catch {
      expanded = false
    }
    return { rail: { expanded }, cols: {} }
  }
  const cols: RailLayout["cols"] = {}
  for (const col of Object.keys(COLUMN_LIMITS) as ResizableColumn[]) {
    const c = stored.cols?.[col]
    if (!c || typeof c !== "object") continue
    cols[col] = {
      ...(typeof c.width === "number" && Number.isFinite(c.width) ? { width: clampWidth(col, c.width) } : {}),
      ...(typeof c.collapsed === "boolean" ? { collapsed: c.collapsed } : {}),
    }
  }
  return { rail: { expanded: !!stored.rail?.expanded }, cols }
}

// ── the store ────────────────────────────────────────────────────────────

const cache = new Map<string, RailLayout>()
const listeners = new Set<() => void>()

function read(key: string): RailLayout {
  const hit = cache.get(key)
  if (hit) return hit
  let raw: string | null = null
  let legacy: string | null = null
  try {
    raw = window.localStorage.getItem(key)
    legacy = window.localStorage.getItem(LEGACY_RAIL_KEY)
  } catch {
    /* unreadable: defaults */
  }
  const layout = parseLayout(raw, legacy)
  cache.set(key, layout)
  return layout
}

// Storage writes wait for a quiet moment: a drag calls write() on every
// pointer move, and setItem is synchronous.
const STORE_DELAY_MS = 150
const pending = new Map<string, RailLayout>()
let storeTimer: ReturnType<typeof setTimeout> | null = null

/** Write the layouts still waiting to be stored (also run on pagehide). */
export function flushRailLayout(): void {
  if (storeTimer) clearTimeout(storeTimer)
  storeTimer = null
  pending.forEach((layout, key) => {
    try {
      window.localStorage.setItem(key, JSON.stringify(layout))
    } catch {
      /* unwritable: the change still applies to this page */
    }
  })
  pending.clear()
}

if (typeof window !== "undefined") window.addEventListener("pagehide", flushRailLayout)

function write(key: string, layout: RailLayout | null): void {
  // Reset stores an explicit default, so the legacy key is not read again.
  const next = layout ?? DEFAULT_LAYOUT
  cache.set(key, next)
  pending.set(key, next)
  if (!storeTimer) storeTimer = setTimeout(flushRailLayout, STORE_DELAY_MS)
  listeners.forEach((l) => l())
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** For tests: forget what was read. */
export function resetRailLayoutCache(): void {
  cache.clear()
  pending.clear()
  if (storeTimer) clearTimeout(storeTimer)
  storeTimer = null
}

export interface RailLayoutApi {
  layout: RailLayout
  setWidth: (col: ResizableColumn, width: number) => void
  setCollapsed: (col: ResizableColumn, collapsed: boolean) => void
  setRailExpanded: (expanded: boolean) => void
  /** Every column and the rail back to the default. */
  reset: () => void
}

export function useRailLayout(): RailLayoutApi {
  const { user } = useAuth()
  const key = layoutKey(user?.id)
  // The server (static export) and the first client render use the
  // defaults; the stored layout applies once hydrated.
  const layout = useSyncExternalStore(
    subscribe,
    () => read(key),
    () => DEFAULT_LAYOUT,
  )
  const patchCol = useCallback(
    (col: ResizableColumn, patch: ColumnState) => {
      const cur = read(key)
      const prev = cur.cols[col]
      if (Object.entries(patch).every(([k, v]) => prev?.[k as keyof ColumnState] === v)) return // clamped, or no change
      write(key, { ...cur, cols: { ...cur.cols, [col]: { ...cur.cols[col], ...patch } } })
    },
    [key],
  )
  const setWidth = useCallback((col: ResizableColumn, width: number) => patchCol(col, { width: clampWidth(col, width) }), [patchCol])
  const setCollapsed = useCallback((col: ResizableColumn, collapsed: boolean) => patchCol(col, { collapsed }), [patchCol])
  const setRailExpanded = useCallback((expanded: boolean) => write(key, { ...read(key), rail: { expanded } }), [key])
  const reset = useCallback(() => write(key, null), [key])
  return useMemo(() => ({ layout, setWidth, setCollapsed, setRailExpanded, reset }), [layout, setWidth, setCollapsed, setRailExpanded, reset])
}
