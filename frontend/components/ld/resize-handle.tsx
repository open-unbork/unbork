"use client"

import { useRef } from "react"

/**
 * A column's resize handle (C-076), on the edge it shares with the page:
 * drag to resize, double-click or Enter for the default, arrow keys in
 * steps, Home and End for the limits. A `separator` with its value, as in
 * the WAI-ARIA window splitter pattern, so a screen reader announces it.
 *
 * `edge` is where the handle sits on its column: "right" for a column on
 * the left of the page (dragging right widens it), "left" for one on the
 * right. The parent must be `position: relative`.
 */
export function ResizeHandle({
  label,
  value,
  min,
  max,
  defaultValue,
  onChange,
  edge = "right",
  step = 16,
  className = "",
}: {
  label: string
  value: number
  min: number
  max: number
  defaultValue: number
  onChange: (width: number) => void
  edge?: "left" | "right"
  step?: number
  className?: string
}) {
  const drag = useRef<{ x: number; w: number } | null>(null)
  const dir = edge === "right" ? 1 : -1
  const clamp = (w: number) => Math.round(Math.min(max, Math.max(min, w)))

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={Math.round(value)}
      aria-valuemin={min}
      aria-valuemax={max}
      tabIndex={0}
      title={`${label}: drag, or double-click for the default`}
      className={`resize-handle absolute bottom-0 top-0 z-10 w-[7px] cursor-col-resize touch-none outline-none ${edge === "right" ? "-right-[4px]" : "-left-[4px]"} ${className}`}
      onPointerDown={(e) => {
        if (e.button !== 0) return
        e.preventDefault()
        e.currentTarget.setPointerCapture(e.pointerId)
        drag.current = { x: e.clientX, w: value }
      }}
      onPointerMove={(e) => {
        if (!drag.current) return
        onChange(clamp(drag.current.w + dir * (e.clientX - drag.current.x)))
      }}
      onPointerUp={(e) => {
        drag.current = null
        e.currentTarget.releasePointerCapture(e.pointerId)
      }}
      onPointerCancel={() => {
        drag.current = null
      }}
      onDoubleClick={() => onChange(defaultValue)}
      onKeyDown={(e) => {
        let next: number | null = null
        if (e.key === "ArrowRight") next = value + dir * step
        else if (e.key === "ArrowLeft") next = value - dir * step
        else if (e.key === "Home") next = min
        else if (e.key === "End") next = max
        else if (e.key === "Enter") next = defaultValue
        if (next === null) return
        e.preventDefault()
        onChange(clamp(next))
      }}
    />
  )
}
