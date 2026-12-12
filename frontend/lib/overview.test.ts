import { describe, expect, it } from "vitest"
import { durationLabel } from "@/lib/overview"

describe("durationLabel", () => {
  const sec = (n: number) => durationLabel(n * 1000)
  it("gives the two largest units", () => {
    expect(sec(0)).toBe("0s")
    expect(sec(59)).toBe("59s")
    expect(sec(872)).toBe("14m")
    expect(sec(332)).toBe("5m 32s")
    expect(sec(7322)).toBe("2h 2m")
    expect(sec(3 * 86400 + 4 * 3600)).toBe("3d 4h")
    expect(sec(2 * 86400)).toBe("2d")
  })
})
