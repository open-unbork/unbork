/**
 * The types of the extension seam (`lib/extensions.ts`). They live here, not
 * in the module an extension build replaces, so `lib/extension-lists.ts`
 * can name every list's type even when the replacement module was written
 * for an older Community and lacks some of them. Change them only
 * additively.
 */
import type { ComponentType } from "react"
import type { AdminUser, Host, HostGroup } from "@/lib/types"

/** The rail zones an extension can add to. Settings has `settingsSections`. */
export type ExtensionZone = "overview" | "fleet" | "ops" | "assistant"

/** One more tab under Settings, shown after Community's own. */
export interface SettingsSectionExtension {
  /** The `?section=` value. Must not clash with Community's sections. */
  key: string
  label: string
  /** Hidden from users who lack it. The API enforces it either way. */
  permission?: string
  Component: ComponentType
}

/** A panel in the Users page's edit dialog, under the role picker. */
export interface UserPanelExtension {
  key: string
  permission?: string
  Component: ComponentType<{ user: AdminUser }>
}

/** One more entry in a zone's navigation pane, after Community's own. */
export interface NavItemExtension {
  zone: ExtensionZone
  label: string
  /** Usually an extension page: `/ext?page=<key>`. */
  href: string
  /** Hidden from users who hold it nowhere (`canAnywhere`). */
  permission?: string
}

/** A full page, served at `/ext?page=<key>` under `zone` in the rail. */
export interface PageExtension {
  /** Matches `^[a-z0-9-]{1,40}$`. */
  key: string
  title: string
  zone: ExtensionZone | "settings"
  /** Without it anywhere (`canAnywhere`) the page says "Page not found". */
  permission?: string
  Component: ComponentType
}

/** A section at the foot of a host's Overview tab. */
export interface HostPanelExtension {
  key: string
  label: string
  /** Checked on this host (`useCan`), so scoped rights count. */
  permission?: string
  Component: ComponentType<{ host: Host }>
}

/** A section at the foot of a group's Overview tab. */
export interface GroupPanelExtension {
  key: string
  label: string
  /** Checked on this group (`useCan`), so scoped rights count. */
  permission?: string
  Component: ComponentType<{ group: HostGroup }>
}
