import { describe, expect, it, vi } from "vitest"

// A replacement `extensions.ts` written before the navigation, page and
// panel lists existed: it exports only the first two.
vi.mock("@/lib/extensions", () => ({
  settingsSections: [{ key: "sso", label: "Sign-in", Component: () => null }],
  userPanels: [],
}))

import { findPage, groupPanels, hostPanels, navItems, pages, settingsSections, userPanels } from "./extension-lists"

describe("extension lists from an older seam", () => {
  it("keeps the lists it has", () => {
    expect(settingsSections.map((s) => s.key)).toEqual(["sso"])
    expect(userPanels).toEqual([])
  })

  it("reads every list it lacks as empty", () => {
    expect(navItems).toEqual([])
    expect(pages).toEqual([])
    expect(hostPanels).toEqual([])
    expect(groupPanels).toEqual([])
    expect(findPage("windows")).toBeUndefined()
    expect(findPage(null)).toBeUndefined()
  })
})
