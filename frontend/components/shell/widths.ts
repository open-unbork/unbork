/**
 * Every side column's width, in px, in one place (C-075).
 *
 * How a width was chosen: measure the widest thing the column must hold in
 * the app's own font (Atkinson Hyperlegible Next, self-hosted, so it is the
 * same on every platform), add the column's padding, and leave a few px of
 * slack. A column that lists navigation must hold its longest label in
 * bold (the active row) with the widest count or badge it can show; a
 * label longer than that truncates, with its full text as a tooltip.
 * A column of content (session titles, plan details) is sized for
 * reading, not for one string, and wraps or truncates inside.
 *
 * C-076 reads its defaults from here.
 */

/**
 * The zone rail, icons only and with names. The expanded width fits the
 * widest row (Overview with a "99+" badge, a few px wider than Operations)
 * with a little slack. Widen it if a longer zone name is added.
 */
export const RAIL_W = 50
export const RAIL_W_EXPANDED = 150

/**
 * The zone pane, one width for every zone so the content edge does not
 * jump when switching zones. Measured: "Upcoming" in bold with a four-digit
 * count is the widest Community row (90 px), "Fleet state" the longest
 * label (61 px), the "Operations" header with its close button 115 px in
 * all; the row adds 35 px of padding and border. 168 holds every
 * Community label and the longest extension label known when it was set,
 * with slack, and gives the page 40 px back from the old 208.
 */
export const PANE_W = 168

/** The strip that reopens a collapsed pane. */
export const PANE_STRIP_W = 13

/** A group's Config tab: the module list beside the editor (md and up). */
export const MODULE_LIST_W = 180

/** The Assistant's session list (lg and up): a title, its host and state. */
export const SESSION_LIST_W = 260

/** The Assistant's session settings (lg and up), on the right. */
export const SESSION_ASIDE_W = 268

/** The plan review step's summary, on the right. */
export const PLAN_REVIEW_ASIDE_W = 288

/**
 * How far an operator may resize a column (C-076), and the least the page
 * beside them keeps when the window is too narrow for a stored width.
 */
export const COLUMN_LIMITS = {
  pane: { def: PANE_W, min: 140, max: 320 },
  sessions: { def: SESSION_LIST_W, min: 200, max: 480 },
  review: { def: PLAN_REVIEW_ASIDE_W, min: 240, max: 480 },
} as const

export type ResizableColumn = keyof typeof COLUMN_LIMITS

/** The page content never gets narrower than this because of a column. */
export const CONTENT_MIN_W = 480

/** A collapsed column's strip, the same as the pane's. */
export const COLLAPSED_STRIP_W = PANE_STRIP_W
