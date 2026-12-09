import { test, expect } from "./fixtures"

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"

test.describe("Hosts page", () => {
  test("hosts list page loads", async ({ page }) => {
    await page.goto("/hosts")
    await expect(page.getByRole("heading", { name: "Hosts" })).toBeVisible()
    await expect(page.getByRole("link", { name: /Add Host/i })).toBeVisible()
  })

  test("add host link navigates to /hosts/new", async ({ page }) => {
    await page.goto("/hosts")
    await page.getByRole("link", { name: /Add Host/i }).click()
    await expect(page).toHaveURL(/\/hosts\/new/)
  })

  test("new host form renders correctly", async ({ page }) => {
    await page.goto("/hosts/new")
    await expect(page.getByRole("heading", { name: "Add Host" })).toBeVisible()
    await expect(page.locator("#hostname")).toBeVisible()
    await expect(page.locator("#ip_address")).toBeVisible()
    await expect(page.locator("#ssh_port")).toBeVisible()
    await expect(page.locator("#ssh_key")).toBeVisible()
    await expect(page.getByRole("button", { name: "Add Host" })).toBeVisible()
  })

  test("cancel button on new host form returns to hosts list", async ({ page }) => {
    await page.goto("/hosts/new")
    await page.getByRole("button", { name: "Cancel" }).click()
    await expect(page).toHaveURL(/\/hosts\/?$/)
  })

  test("add host with SSH key and group", async ({ request, page }) => {
    // Create prerequisite SSH key
    const keyRes = await request.post(`${API_BASE}/api/ssh-keys`, {
      data: {
        name: `e2e-key-${Date.now()}`,
        private_key: "-----BEGIN OPENSSH PRIVATE KEY-----\nfakekey\n-----END OPENSSH PRIVATE KEY-----",
        is_default: false,
      },
    })
    const sshKey = await keyRes.json()

    // Create prerequisite group
    const groupRes = await request.post(`${API_BASE}/api/groups`, {
      data: { name: `e2e-host-group-${Date.now()}`, description: null, priority: 997 },
    })
    const group = await groupRes.json()

    const hostname = `e2e-host-${Date.now()}`

    await page.goto("/hosts/new")
    await page.locator("#hostname").fill(hostname)
    await page.locator("#ip_address").fill("192.168.1.100")
    await page.locator("#ssh_port").fill("22")

    // Select SSH key from native select
    await page.locator("#ssh_key").selectOption({ value: String(sshKey.id) })

    // GroupMultiSelect is an always-visible checkbox list — no dropdown to open
    await page.getByLabel(group.name).check()

    await page.getByRole("button", { name: "Add Host" }).click()

    await page.waitForURL(/\/hosts\/?$/)
    await expect(page).toHaveURL(/\/hosts\/?$/)
    await expect(page.getByText(hostname)).toBeVisible()
  })

  test("host detail page shows host info", async ({ request, page }) => {
    const keyRes = await request.post(`${API_BASE}/api/ssh-keys`, {
      data: {
        name: `e2e-detail-key-${Date.now()}`,
        private_key: "-----BEGIN OPENSSH PRIVATE KEY-----\nfakekey\n-----END OPENSSH PRIVATE KEY-----",
        is_default: false,
      },
    })
    const sshKey = await keyRes.json()

    const hostRes = await request.post(`${API_BASE}/api/hosts`, {
      data: {
        hostname: `e2e-detail-host-${Date.now()}`,
        ip_address: "10.0.0.1",
        ssh_port: 22,
        ssh_key_id: sshKey.id,
        group_ids: [],
      },
    })
    const host = await hostRes.json()

    await page.goto(`/hosts/${host.id}`)
    await expect(page.getByText(host.hostname).first()).toBeVisible()
    // The header offers what the tabs don't: Run action… opens the action
    // picker; the terminal is its own tab, not a header button.
    await expect(page.getByRole("button", { name: "Run action…" })).toBeVisible()
    await expect(page.getByRole("tab", { name: "Terminal" })).toBeVisible()
  })

  test("metrics tab explains a missing metrics backend", async ({ request, page }) => {
    // This backend has no Mimir instance. The tab used to render an empty
    // panel; it must say why and link to where one is added.
    const hostRes = await request.post(`${API_BASE}/api/hosts`, {
      data: { hostname: `e2e-metrics-host-${Date.now()}`, ip_address: "10.0.0.2", ssh_port: 22, group_ids: [] },
    })
    const host = await hostRes.json()

    await page.goto(`/hosts/${host.id}`)
    await page.getByRole("tab", { name: "Metrics" }).click()
    await expect(page.getByText("No metrics backend")).toBeVisible()
    await expect(page.getByRole("link", { name: "Add a Mimir instance…" })).toHaveAttribute("href", /^\/grafana\/?$/)
  })

  test("mark a host stateful, then clear it", async ({ request, page }) => {
    const hostRes = await request.post(`${API_BASE}/api/hosts`, {
      data: { hostname: `e2e-stateful-${Date.now()}`, ip_address: "10.0.0.7", ssh_port: 22, group_ids: [] },
    })
    const host = await hostRes.json()

    await page.goto(`/hosts/${host.id}`)
    await expect(page.getByText("stateful", { exact: true })).toHaveCount(0)

    await page.getByRole("button", { name: "edit", exact: true }).click()
    const dialog = page.getByRole("dialog")
    await dialog.locator("#edit-stateful").check()
    await expect(dialog.locator("#edit-rollback-mode")).toContainText("Default (Ask first)")
    await dialog.getByRole("button", { name: "Save changes" }).click()
    await expect(dialog).toBeHidden()
    await expect(page.getByText("stateful", { exact: true }).first()).toBeVisible()
    await expect(page.getByTestId("rollback-point")).toContainText("Ask first (default)")

    await page.goto("/hosts")
    const row = page.getByText(host.hostname).locator("..")
    await expect(row.getByText("stateful", { exact: true })).toBeVisible()

    await page.goto(`/hosts/${host.id}`)
    await page.getByRole("button", { name: "edit", exact: true }).click()
    await page.getByRole("dialog").locator("#edit-stateful").uncheck()
    await page.getByRole("dialog").getByRole("button", { name: "Save changes" }).click()
    await expect(page.getByRole("dialog")).toBeHidden()
    await expect(page.getByTestId("rollback-point")).toContainText("Automatic (default)")
  })

  test("protect a host, see it marked, then lift it", async ({ request, page }) => {
    const hostRes = await request.post(`${API_BASE}/api/hosts`, {
      data: { hostname: `e2e-protected-${Date.now()}`, ip_address: "10.0.0.9", ssh_port: 22, group_ids: [] },
    })
    const host = await hostRes.json()

    await page.goto(`/hosts/${host.id}`)
    await page.getByRole("button", { name: "edit", exact: true }).click()
    await page.getByRole("dialog").locator("#edit-protected").check()
    await page.getByRole("dialog").getByRole("button", { name: "Save changes" }).click()
    await expect(page.getByRole("dialog")).toBeHidden()
    await expect(page.getByText("protected", { exact: true }).first()).toBeVisible()
    await expect(page.getByText(/unbork does not write configuration to this host/)).toBeVisible()

    const refused = await request.post(`${API_BASE}/api/sync/hosts/${host.id}/bulk`, { data: { module_filter: null } })
    expect(refused.status()).toBe(409)

    await page.goto("/hosts")
    const row = page.getByText(host.hostname).locator("..")
    await expect(row.getByText("protected", { exact: true })).toBeVisible()

    await page.goto(`/hosts/${host.id}`)
    await page.getByRole("button", { name: "edit", exact: true }).click()
    await page.getByRole("dialog").locator("#edit-protected").uncheck()
    await page.getByRole("dialog").getByRole("button", { name: "Save changes" }).click()
    await expect(page.getByRole("dialog")).toBeHidden()
    await expect(page.getByText(/unbork does not write configuration to this host/)).toHaveCount(0)
  })

  test("the snapshot check names why an unmapped host cannot be snapshotted", async ({ request, page }) => {
    const hostRes = await request.post(`${API_BASE}/api/hosts`, {
      data: { hostname: `e2e-snapcheck-${Date.now()}`, ip_address: "10.0.0.8", ssh_port: 22, group_ids: [] },
    })
    const host = await hostRes.json()

    await page.goto(`/hosts/${host.id}`)
    await page.getByTestId("snapshot-check").click()
    await expect(page.getByTestId("snapshot-check-reasons")).toContainText("host has no VM mapping")
  })
})
