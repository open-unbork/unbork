/**
 * The extension seam's lists, each an empty list when the module does not
 * export it. Pages read the seam through here, never `@/lib/extensions`
 * by name: an extension build replaces that module, and a copy written for
 * an older Community has only the lists that existed then.
 */
import * as ext from "@/lib/extensions"
import type {
  GroupPanelExtension,
  HostPanelExtension,
  NavItemExtension,
  PageExtension,
  SettingsSectionExtension,
  UserPanelExtension,
} from "@/lib/extension-types"

type Seam = Partial<{
  settingsSections: SettingsSectionExtension[]
  userPanels: UserPanelExtension[]
  navItems: NavItemExtension[]
  pages: PageExtension[]
  hostPanels: HostPanelExtension[]
  groupPanels: GroupPanelExtension[]
}>

/** One list, or an empty one when the module has no such export. */
function list<K extends keyof Seam>(name: K): NonNullable<Seam[K]> {
  return ((name in ext ? (ext as Seam)[name] : undefined) ?? []) as NonNullable<Seam[K]>
}

export const settingsSections = list("settingsSections")
export const userPanels = list("userPanels")
export const navItems = list("navItems")
/** Only pages whose key is a safe query value; anything else is ignored. */
export const pages = list("pages").filter((p) => /^[a-z0-9-]{1,40}$/.test(p.key))
export const hostPanels = list("hostPanels")
export const groupPanels = list("groupPanels")

/** The extension page served at `/ext?page=<key>`, if there is one. */
export function findPage(key: string | null | undefined): PageExtension | undefined {
  return key ? pages.find((p) => p.key === key) : undefined
}
