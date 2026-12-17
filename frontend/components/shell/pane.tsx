"use client"

import Link from "next/link"
import { usePathname, useSearchParams } from "next/navigation"
import { useAuth } from "@/lib/auth"
import { ResizeHandle } from "@/components/ld/resize-handle"
import { COLUMN_LIMITS, PANE_W } from "./widths"
import { itemIsActive, zoneDef, type ShellCounts, type ZoneKey } from "./zones"

/**
 * The contextual pane: one zone's destinations, sized for the next five
 * features rather than the current ones. Objects (a host, a group) are
 * never listed here — they are one keystroke away in the palette.
 */
export function Pane({
  zone,
  counts,
  overlay,
  left,
  width = PANE_W,
  onResize,
  onClose,
}: {
  zone: ZoneKey
  counts: ShellCounts
  overlay: boolean
  /** Where an overlay pane starts: the rail's current width. */
  left: number
  /** The pane's width; the operator's when docked (C-076). */
  width?: number
  /** Given when the pane may be resized (docked only). */
  onResize?: (width: number) => void
  onClose: () => void
}) {
  const { user } = useAuth()
  const z = zoneDef(zone, user)
  const pathname = usePathname()
  const search = useSearchParams()

  if (z.items.length === 0) return null

  return (
    <aside
      aria-label={`${z.label} navigation`}
      className={`pane-enter flex shrink-0 flex-col border-r border-line bg-surface ${overlay ? "absolute bottom-0 top-0 z-30 shadow-ld" : "relative"}`}
      style={overlay ? { width, left } : { width }}
    >
      {onResize && (
        <ResizeHandle
          label="Resize pane"
          value={width}
          min={COLUMN_LIMITS.pane.min}
          max={COLUMN_LIMITS.pane.max}
          defaultValue={COLUMN_LIMITS.pane.def}
          onChange={onResize}
        />
      )}
      <header className="flex items-center gap-2 pb-[9px] pl-[17px] pr-2 pt-[11px]">
        <span className="text-[12.5px] font-semibold">{z.label}</span>
        <button
          type="button"
          onClick={onClose}
          className="btn btn-sm btn-ghost ml-auto"
          style={{ padding: "2px 5px" }}
          title={overlay ? "Close" : "Collapse pane — ["}
          aria-label={overlay ? "Close pane" : "Collapse pane"}
        >
          <span className="mono text-[10px] text-text-faint">{overlay ? "✕" : "‹"}</span>
        </button>
      </header>
      <div className="scroll flex flex-1 flex-col gap-px px-2 pb-2">
        {z.items.map((it) => {
          const on = itemIsActive(it, pathname, search, z.items)
          const n = it.n?.(counts)
          const badge = it.badge?.(counts)
          return (
            <Link
              key={it.href}
              href={it.href}
              onClick={() => overlay && onClose()}
              aria-current={on ? "page" : undefined}
              className="flex items-center gap-2 rounded-r px-[9px] py-1.5 text-left text-[12.3px] hover:no-underline"
              style={{
                background: on ? "var(--surface-3)" : "transparent",
                color: on ? "var(--text)" : "var(--text-2)",
                fontWeight: on ? 600 : 400,
              }}
            >
              <span
                className="trunc flex-1"
                // A label too long for the pane (an extension's) shows in full on hover.
                onMouseEnter={(e) => {
                  const s = e.currentTarget
                  s.title = s.scrollWidth > s.clientWidth ? it.label : ""
                }}
              >
                {it.label}
              </span>
              {n != null && <span className="mono num text-[10px] text-text-faint">{n}</span>}
              {badge != null && (
                <span className="mono num grid h-[15px] min-w-[15px] place-items-center rounded-lg bg-hold-soft px-[3px] text-[9.5px] font-bold text-hold">
                  {badge}
                </span>
              )}
            </Link>
          )
        })}
      </div>
    </aside>
  )
}
