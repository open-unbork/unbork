import { describe, expect, it } from "vitest"
import { hostRunTone, hostRunWord } from "@/lib/host-overview"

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
