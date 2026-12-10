import { describe, expect, it } from "vitest"
import { classifyResetError, LINK_INVALID } from "./auth-errors"

describe("classifyResetError", () => {
  it("reads a used or bad link as expired", () => {
    expect(classifyResetError(400, "RESET_PASSWORD_BAD_TOKEN")).toMatchObject({ kind: "reset", body: LINK_INVALID, fieldLevel: false })
  })

  it("shows the password policy's own sentence on the field", () => {
    expect(classifyResetError(400, { code: "RESET_PASSWORD_INVALID_PASSWORD", reason: "Too short." })).toMatchObject({
      body: "Too short.",
      fieldLevel: true,
    })
  })

  it("tells a rate limit, a server error and no answer apart", () => {
    expect(classifyResetError(429, null).title).toBe("Too many attempts")
    expect(classifyResetError(500, null)).toMatchObject({ kind: "server", body: "The server answered 500. Try again in a moment." })
    expect(classifyResetError(null, null).kind).toBe("network")
  })
})
