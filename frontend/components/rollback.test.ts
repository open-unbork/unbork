import { describe, expect, it } from "vitest"
import { formatDuration } from "./rollback"
import { hostRunTone, hostRunWord } from "@/lib/host-overview"

describe("formatDuration", () => {
  it("gives hours and minutes", () => {
    expect(formatDuration(0)).toBe("0s")
    expect(formatDuration(59)).toBe("59s")
    expect(formatDuration(872)).toBe("14m32s")
    expect(formatDuration(7322)).toBe("2h02m")
    expect(formatDuration(3 * 86400 + 4 * 3600)).toBe("3d4h")
  })
})

describe("a host run awaiting rollback confirmation", () => {
  const r = { status: "failed", rolled_back: false, rollback_state: "awaiting_confirmation" as const }
  it("is its own state, not plain failed", () => {
    expect(hostRunWord(r)).toBe("awaiting rollback confirmation")
    expect(hostRunTone(r)).toBe("warn")
  })
  it("leaves the others alone", () => {
    expect(hostRunWord({ status: "failed", rolled_back: true })).toBe("rolled back")
    expect(hostRunTone({ status: "failed", rolled_back: false })).toBe("danger")
  })
})
