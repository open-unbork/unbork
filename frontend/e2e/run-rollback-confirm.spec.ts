import { test, expect } from "./fixtures"
import { mockRun } from "./run-mock"

// A failed destructive run on a host that asks first keeps its snapshot and
// waits (C-004). The run page says how old the snapshot is and offers to
// roll back or keep the current state; someone who may not run actions sees
// the state and no buttons. The run and the confirm call are mocked.

const AWAITING = {
  rollback_state: "awaiting_confirmation",
  snapshot_name: "unbork-9302-1765270000",
  snapshot_taken_at: new Date(Date.now() - 20 * 60_000).toISOString(),
  error_message: "playbook failed. Not rolled back: web1 has rollback_mode=confirm (stateful)",
}

test.describe("Rollback awaiting confirmation", () => {
  test("confirming posts and the row moves to rolled back", async ({ page }) => {
    let state: Record<string, unknown> = AWAITING
    const posted: string[] = []
    const url = await mockRun(page, { id: 9302, log: "fatal: [web1]: FAILED!", status: "failed", hostRun: AWAITING })
    // Serve the run from `state`, so the page sees the change after the POST.
    await page.route(/\/api\/actions\/runs\/9302\/?$/, (r) => {
      const run = {
        id: 9302,
        action_key: "linux-upgrade",
        action_version: "1.0",
        host_id: 8101,
        group_id: null,
        target_kind: "host",
        target_label: "web1",
        scheduled_action_id: null,
        parameters: {},
        parallelism: 1,
        snapshot_enabled: true,
        verify_enabled: true,
        auto_rollback: true,
        status: "failed",
        triggered_by_user_id: null,
        started_at: "2026-10-08T02:00:56Z",
        finished_at: "2026-10-08T02:04:10Z",
        error_message: null,
        pending_reason: null,
        created_at: "2026-10-08T02:00:56Z",
        investigations: [],
        host_runs: [
          {
            id: 930200,
            action_run_id: 9302,
            host_id: 8101,
            hostname: "web1",
            status: "failed",
            started_at: "2026-10-08T02:00:56Z",
            finished_at: "2026-10-08T02:04:10Z",
            exit_code: 2,
            pending_reason: null,
            ...state,
          },
        ],
      }
      return r.fulfill({ json: run })
    })
    await page.route(/\/api\/actions\/runs\/9302\/host-runs\/930200\/rollback$/, (r) => {
      posted.push(r.request().method())
      state = {
        ...AWAITING,
        rollback_state: "rolled_back",
        rolled_back_at: new Date().toISOString(),
        rollback_discarded_seconds: 1232,
      }
      return r.fulfill({ status: 202, json: { ok: true, rollback_state: "rolling_back" } })
    })

    await page.goto(url)
    const banner = page.getByTestId("rollback-awaiting-930200")
    await expect(banner).toContainText("Not rolled back: web1 asks first")
    await expect(banner).toContainText("was taken 20m ago")

    await banner.getByRole("button", { name: "Roll back now" }).click()
    const dialog = page.getByRole("dialog")
    await expect(dialog).toContainText("Roll web1 back?")
    await expect(dialog).toContainText("(20m ago)")
    await dialog.getByRole("button", { name: "Roll back" }).click()

    await expect.poll(() => posted).toEqual(["POST"])
    await expect(page.getByTestId("rollback-done-930200")).toContainText("20m32s of writes discarded")
  })

  test("someone who may not run actions sees no buttons", async ({ page }) => {
    await page.route(/\/api\/users\/me\/?$/, async (r) => {
      const res = await r.fetch()
      const me = await res.json()
      me.permissions = (me.permissions ?? []).filter((p: string) => p !== "actions.run")
      me.permissions_anywhere = (me.permissions_anywhere ?? []).filter((p: string) => p !== "actions.run")
      return r.fulfill({ response: res, json: me })
    })
    await page.goto(await mockRun(page, { id: 9303, log: "fatal: [web1]: FAILED!", status: "failed", hostRun: AWAITING }))

    const banner = page.getByTestId("rollback-awaiting-930300")
    await expect(banner).toContainText("Not rolled back: web1 asks first")
    await expect(banner).toContainText("Someone who may run actions on this host can confirm or decline it.")
    await expect(banner.getByRole("button")).toHaveCount(0)
  })
})
