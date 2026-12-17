"use client"

import { COLLAPSED_STRIP_W } from "./widths"

/**
 * What a collapsed column leaves behind (C-076): a thin strip that opens
 * it again, like the pane's. `edge` is the side of the page the column is
 * on, which sets the arrow and the border.
 */
export function CollapsedStrip({
  label,
  edge,
  onOpen,
  title,
  className = "",
}: {
  label: string
  edge: "left" | "right"
  onOpen: () => void
  /** Tooltip, when it should say more than "Open <label>" (a shortcut). */
  title?: string
  className?: string
}) {
  return (
    <button
      type="button"
      onClick={onOpen}
      title={title ?? `Open ${label}`}
      aria-label={`Open ${label}`}
      className={`shrink-0 border-0 border-line bg-surface text-[9px] text-text-faint ${edge === "left" ? "border-r" : "border-l"} ${className}`}
      style={{ width: COLLAPSED_STRIP_W }}
    >
      {edge === "left" ? "›" : "‹"}
    </button>
  )
}
