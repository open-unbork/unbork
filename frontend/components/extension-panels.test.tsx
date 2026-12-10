// @vitest-environment jsdom
import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import { AuthContext, PermissionScopeContext, type User } from "@/lib/auth"
import type { Host, HostGroup } from "@/lib/types"

vi.mock("@/lib/extensions", () => ({
  settingsSections: [],
  userPanels: [],
  navItems: [],
  pages: [],
  hostPanels: [
    { key: "window", label: "maintenance window", Component: ({ host }: { host: Host }) => <p>window for {host.hostname}</p> },
    { key: "ldap", label: "directory", permission: "directory.view", Component: () => <p>directory entry</p> },
    {
      key: "broken",
      label: "broken",
      Component: () => {
        throw new Error("boom")
      },
    },
  ],
  groupPanels: [],
}))

import { GroupExtensionPanels, HostExtensionPanels } from "./extension-panels"

const host = { id: 3, hostname: "web-1" } as Host
const group = { id: 4, name: "web" } as HostGroup
const viewer = { id: 1, permissions: ["hosts.view"], permissions_anywhere: ["hosts.view"] } as unknown as User

function renderAs(ui: React.ReactNode, scoped: string[] | null = null) {
  return render(
    <AuthContext.Provider value={{ user: viewer } as React.ContextType<typeof AuthContext>}>
      <PermissionScopeContext.Provider value={scoped}>{ui}</PermissionScopeContext.Provider>
    </AuthContext.Provider>,
  )
}

describe("extension panels", () => {
  it("render on a host's Overview with the host", () => {
    vi.spyOn(console, "error").mockImplementation(() => {})
    renderAs(<HostExtensionPanels host={host} />)
    expect(screen.getByText("maintenance window")).toBeTruthy()
    expect(screen.getByText("window for web-1")).toBeTruthy()
  })

  it("hide a panel whose permission the user lacks on this host", () => {
    vi.spyOn(console, "error").mockImplementation(() => {})
    renderAs(<HostExtensionPanels host={host} />)
    expect(screen.queryByText("directory entry")).toBeNull()
  })

  it("show it where the user holds the permission on this host only", () => {
    vi.spyOn(console, "error").mockImplementation(() => {})
    renderAs(<HostExtensionPanels host={host} />, ["directory.view"])
    expect(screen.getByText("directory entry")).toBeTruthy()
  })

  it("let a failing panel fail alone", () => {
    vi.spyOn(console, "error").mockImplementation(() => {})
    renderAs(<HostExtensionPanels host={host} />)
    expect(screen.getByText("This panel failed to load.")).toBeTruthy()
    expect(screen.getByText("window for web-1")).toBeTruthy()
  })

  it("render nothing for an empty list", () => {
    const { container } = renderAs(<GroupExtensionPanels group={group} />)
    expect(container.innerHTML).toBe("")
  })
})
