import { test, expect } from "./fixtures"
import type { Page } from "@playwright/test"
import { mockRun } from "./run-mock"

// "Schedule…" on a finished run opens the schedule dialog filled in from
// the run (C-018). Catalog, run and create call are mocked.

const ACTION = {
  key: "linux-upgrade",
  name: "Linux upgrade",
  description: "apt/dnf upgrade",
  icon: "package",
  version: "1.0",
  estimated_duration: "5m",
  destructive: true,
  supports_group: true,
  supports_host: true,
  supports_fleet: false,
  parameters: [
    { key: "mode", label: "Mode", type: "choice", default: "safe", required: false, choices: ["safe", "full"], help_text: null },
    { key: "report_only", label: "Report only", type: "bool", default: false, required: false, choices: null, help_text: null },
  ],
  pack_name: "unbork-playbooks",
  winning_pack_id: 1,
  unresolved: false,
  overridden_from: [],
  post_run_sync: [],
  post_run_register: {},
  metrics_backend: null,
}

async function mockSchedule(page: Page, { conflict = false } = {}) {
  const bodies: Record<string, unknown>[] = []
  await page.route(/\/api\/actions\/?$/, (r) => r.fulfill({ json: [ACTION] }))
  await page.route(/\/api\/groups\/?$/, (r) => r.fulfill({ json: [{ id: 7101, name: "web", priority: 10, host_count: 3 }] }))
  await page.route(/\/api\/hosts\/?(\?.*)?$/, (r) => r.fulfill({ json: [] }))
  await page.route("**/api/scheduled-actions/validate-cron", (r) =>
    r.fulfill({ json: { valid: true, message: null, next_run_at: ["2026-12-12T03:00:00Z"] } }),
  )
  await page.route(/\/api\/scheduled-actions\/?$/, (r) => {
    if (r.request().method() !== "POST") return r.fallback()
    bodies.push(r.request().postDataJSON())
    if (conflict) {
      return r.fulfill({
        status: 409,
        json: { detail: "A schedule already exists for this target + action_key. Edit the existing schedule instead." },
      })
    }
    return r.fulfill({ status: 201, json: { id: 9901 } })
  })
  return bodies
}

async function walkToReview(page: Page) {
  const dialog = page.getByRole("dialog")
  await dialog.getByRole("button", { name: "Continue" }).click()
  await dialog.getByRole("button", { name: "Continue" }).click()
  await dialog.getByLabel("Cron expression").fill("0 3 * * *")
  await dialog.getByRole("button", { name: "Continue" }).click()
  return dialog
}

test.describe("Save a run as a schedule", () => {
  test("prefills action, target, parameters and flags; warns about a preview", async ({ page }) => {
    const bodies = await mockSchedule(page)
    await page.goto(
      await mockRun(page, {
        log: "ok",
        hosts: 3,
        parallelism: -1,
        parameters: { mode: "full", report_only: true, __dry_run: true, gone: 1 },
        extra: { snapshot_enabled: false, verify_enabled: true, auto_rollback: false },
      }),
    )

    await page.getByTestId("schedule-run").click()
    const dialog = page.getByRole("dialog")
    await expect(dialog.getByTestId("schedule-from-run")).toContainText("From run #9301")
    await expect(dialog.getByTestId("schedule-warn-preview")).toBeVisible()
    await expect(dialog.getByTestId("schedule-warn-report-only")).toBeVisible()
    await expect(dialog).toContainText("no longer takes gone")
    await expect(dialog).toContainText("set to 3")

    await walkToReview(page)
    await dialog.getByTestId("schedule-submit").click()

    await expect.poll(() => bodies.length).toBe(1)
    expect(bodies[0]).toEqual({
      action_key: "linux-upgrade",
      target_kind: "group",
      target_id: 7101,
      parameters: { mode: "full", report_only: true },
      schedule_cron: "0 3 * * *",
      enabled: false,
      snapshot_enabled: false,
      verify_enabled: true,
      auto_rollback: false,
      batch_size: 3,
    })
  })

  test("a schedule that already exists keeps the dialog open with the reason", async ({ page }) => {
    const bodies = await mockSchedule(page, { conflict: true })
    await page.goto(await mockRun(page, { log: "ok", hosts: 2, parallelism: 2, parameters: { mode: "safe" } }))

    await page.getByTestId("schedule-run").click()
    const dialog = await walkToReview(page)
    await expect(dialog.getByTestId("schedule-warn-preview")).toHaveCount(0)
    await dialog.getByTestId("schedule-submit").click()

    await expect(dialog.getByTestId("schedule-error")).toContainText("already exists")
    await expect(dialog.getByRole("link", { name: "Open Scheduled actions" })).toHaveAttribute("href", /\/schedules\/?$/)
    expect(bodies).toHaveLength(1)
  })

  test("warns that a rerun's chosen hosts become the whole group", async ({ page }) => {
    await mockSchedule(page)
    await page.goto(
      await mockRun(page, { log: "ok", hosts: 2, parallelism: 2, parameters: { mode: "safe" }, extra: { target_host_ids: [3, 4] } }),
    )
    await page.getByTestId("schedule-run").click()
    await expect(page.getByRole("dialog").getByTestId("schedule-warn-subset")).toContainText("only 2 hosts of the group")
  })
})
