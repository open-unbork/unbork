/**
 * The seam Enterprise pages plug into. Community ships it empty.
 *
 * The Enterprise frontend build copies this frontend, adds its own files
 * and replaces this one module with a copy that fills the lists below
 * (`unbork-enterprise/frontend/lib/extensions.ts`). Nothing else in
 * Community changes, and with empty lists every page looks as it always did.
 *
 * The types are in `lib/extension-types.ts` and re-exported here. Change
 * them only additively: an Enterprise build made for an older Community
 * still has to type-check against them.
 *
 * Pages never import these lists by name: they read them through
 * `lib/extension-lists.ts`, which treats a missing export as an empty list.
 * A replacement module written for an older Community lacks the newer
 * lists, and a named import of one would fail its type-check.
 */
import type {
  GroupPanelExtension,
  HostPanelExtension,
  NavItemExtension,
  PageExtension,
  SettingsSectionExtension,
  UserPanelExtension,
} from "@/lib/extension-types"

export type {
  ExtensionZone,
  GroupPanelExtension,
  HostPanelExtension,
  NavItemExtension,
  PageExtension,
  SettingsSectionExtension,
  UserPanelExtension,
} from "@/lib/extension-types"

export const settingsSections: SettingsSectionExtension[] = []
export const userPanels: UserPanelExtension[] = []
export const navItems: NavItemExtension[] = []
export const pages: PageExtension[] = []
export const hostPanels: HostPanelExtension[] = []
export const groupPanels: GroupPanelExtension[] = []
