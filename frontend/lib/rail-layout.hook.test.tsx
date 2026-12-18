// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { COLUMN_LIMITS } from "@/components/shell/widths"

const auth = vi.hoisted(() => ({ user: { id: 1 } as { id: number } | null }))
vi.mock("@/lib/auth", () => ({ useAuth: () => auth }))

import { flushRailLayout, resetRailLayoutCache, useRailLayout } from "./rail-layout"

describe("useRailLayout", () => {
  beforeEach(() => {
    window.localStorage.clear()
    resetRailLayoutCache()
    auth.user = { id: 1 }
  })

  it("remembers a width for this user only", () => {
    const { result } = renderHook(() => useRailLayout())
    act(() => result.current.setWidth("pane", 250))
    expect(result.current.layout.cols.pane?.width).toBe(250)
    flushRailLayout()
    expect(JSON.parse(window.localStorage.getItem("unbork.layout.1")!).cols.pane.width).toBe(250)

    auth.user = { id: 2 }
    const other = renderHook(() => useRailLayout())
    expect(other.result.current.layout.cols.pane).toBeUndefined()
  })

  it("stores a drag once it pauses, and ignores moves that change nothing", () => {
    vi.useFakeTimers()
    try {
      let renders = 0
      const { result } = renderHook(() => {
        renders += 1
        return useRailLayout()
      })
      act(() => result.current.setWidth("pane", 200))
      act(() => result.current.setWidth("pane", 210))
      expect(window.localStorage.getItem("unbork.layout.1")).toBeNull()
      const before = renders
      act(() => result.current.setWidth("pane", 210))
      act(() => result.current.setWidth("pane", 99_999))
      act(() => result.current.setWidth("pane", 99_999))
      expect(renders).toBe(before + 1) // only the move to the maximum
      act(() => vi.advanceTimersByTime(200))
      expect(JSON.parse(window.localStorage.getItem("unbork.layout.1")!).cols.pane.width).toBe(COLUMN_LIMITS.pane.max)
    } finally {
      vi.useRealTimers()
    }
  })

  it("survives a reload", () => {
    window.localStorage.setItem("unbork.layout.1", JSON.stringify({ rail: { expanded: true }, cols: { review: { collapsed: true } } }))
    const { result } = renderHook(() => useRailLayout())
    expect(result.current.layout.rail.expanded).toBe(true)
    expect(result.current.layout.cols.review?.collapsed).toBe(true)
  })

  it("takes the old rail preference, and Reset puts everything back", () => {
    window.localStorage.setItem("unbork.rail", JSON.stringify({ expanded: true }))
    const { result } = renderHook(() => useRailLayout())
    expect(result.current.layout.rail.expanded).toBe(true)
    act(() => result.current.setWidth("sessions", 9999))
    expect(result.current.layout.cols.sessions?.width).toBe(COLUMN_LIMITS.sessions.max)
    act(() => result.current.reset())
    expect(result.current.layout).toEqual({ rail: { expanded: false }, cols: {} })
    // The old key is left in place, and no longer read for this user.
    expect(window.localStorage.getItem("unbork.rail")).not.toBeNull()
    flushRailLayout() // a reload stores first (pagehide)
    resetRailLayoutCache()
    expect(renderHook(() => useRailLayout()).result.current.layout.rail.expanded).toBe(false)
  })

  it("shares one state between components", () => {
    const a = renderHook(() => useRailLayout())
    const b = renderHook(() => useRailLayout())
    act(() => a.result.current.setCollapsed("sessions", true))
    expect(b.result.current.layout.cols.sessions?.collapsed).toBe(true)
  })
})
