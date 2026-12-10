import { describe, expect, it, vi } from "vitest"
import type { User } from "@/lib/auth"

vi.mock("@/lib/extensions", () => ({
  settingsSections: [],
  userPanels: [],
  navItems: [
    { zone: "ops", label: "Windows", href: "/ext?page=windows", permission: "windows.view" },
    { zone: "fleet", label: "Directory", href: "/ext?page=directory" },
  ],
  pages: [
    { key: "windows", title: "Maintenance windows", zone: "ops", Component: () => null },
    { key: "Bad Key", title: "Ignored", zone: "fleet", Component: () => null },
  ],
  hostPanels: [],
  groupPanels: [],
}))

import { itemIsActive, zoneDef, zoneForPath, zonesFor, ZONE_DEFS } from "./zones"

function user(permissions: string[], anywhere: string[] = permissions): User {
  return {
    id: 1, email: "a@example.com", is_active: true, is_superuser: false, is_verified: true,
    role: "operator", display_name: null, last_login_at: null, must_change_password: false,
    permissions, permissions_anywhere: anywhere,
  }
}

const labels = (u: User | null, k: string) => zonesFor(u).find((z) => z.k === k)?.items.map((i) => i.label)

describe("extension navigation entries", () => {
  it("are appended to their zone after Community's own", () => {
    const ops = labels(user(["windows.view"]), "ops")!
    expect(ops.at(-1)).toBe("Windows")
    expect(ops.slice(0, -1)).toEqual(ZONE_DEFS.find((z) => z.k === "ops")!.items.map((i) => i.label))
    expect(labels(user([]), "fleet")!.at(-1)).toBe("Directory")
  })

  it("are hidden from a user without their permission anywhere", () => {
    expect(labels(user([]), "ops")).not.toContain("Windows")
    // Held on one host only is enough to see the entry.
    expect(labels(user([], ["windows.view"]), "ops")).toContain("Windows")
  })

  it("leave Community's zone definitions untouched", () => {
    zonesFor(user(["windows.view"]))
    expect(ZONE_DEFS.find((z) => z.k === "ops")!.items.map((i) => i.label)).not.toContain("Windows")
    expect(zoneDef("ops").items.map((i) => i.label)).not.toContain("Windows")
    expect(zoneDef("ops", user(["windows.view"])).items.map((i) => i.label)).toContain("Windows")
  })
})

describe("extension pages", () => {
  it("belong to the zone they name", () => {
    expect(zoneForPath("/ext", "page=windows")).toBe("ops")
    expect(zoneForPath("/ext/", "?page=windows")).toBe("ops")
  })

  it("fall back to Overview for an unknown or invalid key", () => {
    expect(zoneForPath("/ext", "page=nope")).toBe("overview")
    expect(zoneForPath("/ext", "page=Bad Key")).toBe("overview")
    expect(zoneForPath("/ext")).toBe("overview")
  })

  it("leave other routes as they were", () => {
    expect(zoneForPath("/hosts/3", "page=windows")).toBe("fleet")
  })

  it("mark the entry naming the shown page active", () => {
    const item = { label: "Windows", href: "/ext?page=windows" }
    const other = { label: "Other", href: "/ext?page=other" }
    expect(itemIsActive(item, "/ext/", new URLSearchParams("page=windows"), [item, other])).toBe(true)
    expect(itemIsActive(other, "/ext/", new URLSearchParams("page=windows"), [item, other])).toBe(false)
  })
})
