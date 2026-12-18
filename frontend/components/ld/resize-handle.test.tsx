// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import { ResizeHandle } from "./resize-handle"

function setup(edge: "left" | "right" = "right", value = 200) {
  const onChange = vi.fn()
  render(<ResizeHandle label="Resize pane" value={value} min={140} max={320} defaultValue={168} onChange={onChange} edge={edge} />)
  return { onChange, handle: screen.getByRole("separator", { name: "Resize pane" }) }
}

describe("ResizeHandle", () => {
  it("is a focusable separator that announces its value", () => {
    const { handle } = setup()
    expect(handle.getAttribute("aria-valuenow")).toBe("200")
    expect(handle.getAttribute("aria-valuemin")).toBe("140")
    expect(handle.getAttribute("aria-valuemax")).toBe("320")
    expect(handle.getAttribute("aria-orientation")).toBe("vertical")
    expect(handle.tabIndex).toBe(0)
  })

  it("steps with the arrow keys, toward the page widening it", () => {
    const { handle, onChange } = setup("right")
    fireEvent.keyDown(handle, { key: "ArrowRight" })
    fireEvent.keyDown(handle, { key: "ArrowLeft" })
    expect(onChange.mock.calls).toEqual([[216], [184]])
  })

  it("reverses for a column on the right", () => {
    const { handle, onChange } = setup("left")
    fireEvent.keyDown(handle, { key: "ArrowLeft" })
    expect(onChange).toHaveBeenCalledWith(216)
  })

  it("resets with Enter or a double-click, and stays in its limits", () => {
    const { handle, onChange } = setup("right", 316)
    fireEvent.keyDown(handle, { key: "Enter" })
    fireEvent.doubleClick(handle)
    fireEvent.keyDown(handle, { key: "ArrowRight" })
    fireEvent.keyDown(handle, { key: "Home" })
    expect(onChange.mock.calls).toEqual([[168], [168], [320], [140]])
  })

  it("ignores other keys", () => {
    const { handle, onChange } = setup()
    fireEvent.keyDown(handle, { key: "a" })
    expect(onChange).not.toHaveBeenCalled()
  })
})
