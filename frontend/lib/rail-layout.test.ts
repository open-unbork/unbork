import { describe, expect, it } from "vitest"
import { COLLAPSED_STRIP_W, COLUMN_LIMITS, CONTENT_MIN_W, RAIL_W, RAIL_W_EXPANDED } from "@/components/shell/widths"
import { DEFAULT_LAYOUT, clampWidth, fitWidth, layoutKey, parseLayout, roomFor, shellWidth } from "./rail-layout"

describe("rail layout", () => {
  it("is keyed per user, with a key for nobody signed in", () => {
    expect(layoutKey(7)).toBe("unbork.layout.7")
    expect(layoutKey(8)).not.toBe(layoutKey(7))
    expect(layoutKey(null)).toBe("unbork.layout.anon")
  })

  it("clamps a width to the column's limits", () => {
    const { min, max } = COLUMN_LIMITS.pane
    expect(clampWidth("pane", 10)).toBe(min)
    expect(clampWidth("pane", 10_000)).toBe(max)
    expect(clampWidth("pane", 200.4)).toBe(200)
  })

  it("uses the default until a width is stored", () => {
    expect(fitWidth("sessions", undefined)).toBe(COLUMN_LIMITS.sessions.def)
  })

  it("gives way to the page in a narrow window, never below the minimum", () => {
    // 1300 px window, 50 px rail: 1300 - 50 - 480 = 770 px of room.
    expect(fitWidth("pane", 320, roomFor(1300, 50))).toBe(320)
    // 900 px: 370 px of room, so a 320 px pane keeps its width ...
    expect(fitWidth("pane", 320, roomFor(900, 50))).toBe(320)
    // ... 800 px: 270 px.
    expect(fitWidth("pane", 320, roomFor(800, 50))).toBe(270)
    expect(fitWidth("pane", 320, roomFor(600, 50))).toBe(COLUMN_LIMITS.pane.min)
    expect(roomFor(1000, 100)).toBe(1000 - 100 - CONTENT_MIN_W)
  })

  it("reads defaults from nothing or from junk", () => {
    expect(parseLayout(null, null)).toEqual({ rail: { expanded: false }, cols: {} })
    expect(parseLayout("{not json", null)).toEqual({ rail: { expanded: false }, cols: {} })
  })

  it("carries the old per-browser rail preference over once", () => {
    expect(parseLayout(null, JSON.stringify({ expanded: true })).rail.expanded).toBe(true)
    // A layout of its own wins over the old key.
    expect(parseLayout(JSON.stringify({ rail: { expanded: false } }), JSON.stringify({ expanded: true })).rail.expanded).toBe(false)
  })

  it("keeps what is valid and clamps stored widths", () => {
    const got = parseLayout(
      JSON.stringify({ rail: { expanded: true }, cols: { pane: { width: 9999, collapsed: true }, sessions: { width: "wide" }, bogus: { width: 1 } } }),
      null,
    )
    expect(got).toEqual({ rail: { expanded: true }, cols: { pane: { width: COLUMN_LIMITS.pane.max, collapsed: true }, sessions: {} } })
  })
})

describe("shellWidth", () => {
  it("counts the rail and the pane as the operator left them", () => {
    expect(shellWidth(DEFAULT_LAYOUT)).toBe(RAIL_W + COLUMN_LIMITS.pane.def)
    expect(shellWidth({ rail: { expanded: true }, cols: { pane: { width: 320 } } })).toBe(RAIL_W_EXPANDED + 320)
    expect(shellWidth({ rail: { expanded: false }, cols: { pane: { width: 320, collapsed: true } } })).toBe(RAIL_W + COLLAPSED_STRIP_W)
  })
})
