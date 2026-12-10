"use client"

import { Component, type ComponentType, type ErrorInfo, type ReactNode } from "react"
import { useCanCheck } from "@/lib/auth"
import { groupPanels, hostPanels } from "@/lib/extension-lists"
import type { GroupPanelExtension, HostPanelExtension } from "@/lib/extension-types"
import type { Host, HostGroup } from "@/lib/types"
import { Banner, Panel } from "@/components/ld"

/**
 * Panels an extension adds at the foot of a host's or group's Overview
 * tab (`hostPanels` / `groupPanels` in `lib/extensions.ts`). Community has
 * none, so these render nothing. Each panel's permission is checked on the
 * host or group shown, and a panel that throws fails alone.
 */
export function HostExtensionPanels({ host }: { host: Host }) {
  return <ExtensionPanels list={hostPanels} props={{ host }} />
}

export function GroupExtensionPanels({ group }: { group: HostGroup }) {
  return <ExtensionPanels list={groupPanels} props={{ group }} />
}

function ExtensionPanels<P extends object>({
  list,
  props,
}: {
  list: readonly (Omit<HostPanelExtension | GroupPanelExtension, "Component"> & {
    Component: ComponentType<P>
  })[]
  props: P
}) {
  const allowed = useCanCheck()
  const shown = list.filter((x) => !x.permission || allowed(x.permission))
  if (shown.length === 0) return null
  return (
    <>
      {shown.map(({ key, label, Component: Body }) => (
        <Panel key={key} title={label} pad={11}>
          <PanelBoundary label={label}>
            <Body {...props} />
          </PanelBoundary>
        </Panel>
      ))}
    </>
  )
}

/** Keeps one broken panel from taking the Overview tab down with it. */
class PanelBoundary extends Component<{ label: string; children: ReactNode }, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`extension panel "${this.props.label}" failed`, error, info.componentStack)
  }

  render() {
    return this.state.failed ? <Banner tone="danger">This panel failed to load.</Banner> : this.props.children
  }
}
