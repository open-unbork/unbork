import { test, expect } from "./fixtures"

// C-076: the pane's width is the operator's, and it outlives a reload.
test.describe("Resizable side rails", () => {
  test.use({ viewport: { width: 1440, height: 900 } })

  test("a dragged pane width survives a reload, and Reset layout restores it", async ({ page }) => {
    await page.goto("/runs")
    const pane = page.getByRole("complementary", { name: "Operations navigation" })
    const handle = page.getByRole("separator", { name: "Resize pane" })
    await expect(handle).toHaveAttribute("aria-valuenow", "168")

    const box = (await handle.boundingBox())!
    await page.mouse.move(box.x + box.width / 2, box.y + 200)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width / 2 + 80, box.y + 200, { steps: 8 })
    await page.mouse.up()
    await expect(handle).toHaveAttribute("aria-valuenow", "248")

    await page.reload()
    await expect(page.getByRole("separator", { name: "Resize pane" })).toHaveAttribute("aria-valuenow", "248")
    expect(Math.round((await pane.boundingBox())!.width)).toBe(248)

    await page.getByRole("button", { name: "Account menu" }).click()
    await page.getByRole("menuitem", { name: "Reset layout" }).click()
    await expect(page.getByRole("separator", { name: "Resize pane" })).toHaveAttribute("aria-valuenow", "168")
  })

  test("the keyboard resizes the pane", async ({ page }) => {
    await page.goto("/runs")
    const handle = page.getByRole("separator", { name: "Resize pane" })
    await handle.focus()
    await page.keyboard.press("ArrowRight")
    await expect(handle).toHaveAttribute("aria-valuenow", "184")
    await page.keyboard.press("Enter")
    await expect(handle).toHaveAttribute("aria-valuenow", "168")
  })
})
