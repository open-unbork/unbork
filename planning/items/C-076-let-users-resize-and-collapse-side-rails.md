# C-076: Let users resize and collapse side rails, remembered per user

| | |
|---|---|
| Edition | community |
| Source | user (Dennis, 2026-12-13, D-61) |
| Tier / score | P2 / 4.0 |
| Stage | 7 |
| Effort | M |
| Autonomy | B |
| Depends on | C-075 |

## Goal
An operator can drag a side rail wider or narrower, collapse it, and get it back the way they left it next time. C-075 sets good defaults; this item lets people with long host names, a small screen or a wide one adjust from there.

## Scope
In scope:
- A resize handle on the inner edge of each resizable column from C-075's inventory: the zone pane, the Assistant session list and the plan review aside. Drag to resize between a minimum and a maximum per column (from C-075's constants); double-click the handle to return to the default.
- Keyboard: the handle is focusable, with arrow keys to resize in steps and Enter to reset, and an `aria-label` and `aria-valuenow` (a `separator` role, as in the WAI-ARIA window splitter pattern).
- Collapse: every resizable column can be collapsed to a thin strip and reopened, like the pane's `[` does today. The zone rail keeps its two states (icons only, icons with names, `]`) and is not made freely resizable.
- Remembered per user: widths and collapsed states are stored together, keyed by the signed-in user's id, so two people sharing a browser each get their own. Today the rail's state is per browser (`useLocalPref("unbork.rail")` in `app-shell.tsx`), and the pane's `[` is not remembered across reloads at all; both move into the same store.
- A "Reset layout" entry in the account menu (`components/shell/account-menu.tsx`) that puts every rail back to its default.
- Widths are clamped when the window is narrower than they allow, so content keeps a minimum width; below `NARROW` the overlay pane uses its default width, and below `MOBILE` nothing changes.

Out of scope:
- Resizing the zone rail freely, or rearranging columns.
- Following the user to another browser or device. That needs a per-account preferences store on the server (there is none today); see Assumptions.
- Table column widths inside pages.

## Context
- `frontend/lib/local-pref.ts` (`useLocalPref`) is the existing browser-side preference store.
- `AppShell` holds the pane override (`paneOverride`) and the rail preference; `Pane` has a fixed width class today, which C-075 replaces with a constant this item turns into a stored value.
- `useAuth()` (`frontend/lib/auth.ts`) gives the user id for the key.

## Dependencies
- C-075 (inventory, defaults and constants).
- Enterprise: none. Extension pages in the pane inherit the pane's width.

## Implementation steps
1. A `useRailLayout()` hook over `useLocalPref`, keyed `unbork.layout.<user id>`, holding `{ [rail]: { width, collapsed } }`, with the rail preference migrated from `unbork.rail` on first read.
2. A `ResizeHandle` kit component (`components/ld/`), pointer and keyboard, clamped to the column's limits; reuse it in the three columns.
3. Collapse and reopen for the session list and the review aside, matching the pane's strip; persist the pane's collapsed state.
4. "Reset layout" in the account menu.
5. Unit tests for the hook (clamping, per-user keys, migration from `unbork.rail`) and the handle (keyboard steps, reset); a Playwright test that resizes the pane, reloads, and finds the same width.

## Acceptance criteria
- Dragging the pane's handle changes its width within the limits; the width survives a reload and a sign-out and sign-in as the same user, and a different user in the same browser sees the default.
- The handle works from the keyboard and is announced by a screen reader with its current value.
- Collapsing the session list or the review aside leaves a strip that reopens it, and the state is remembered.
- "Reset layout" restores every default.
- A window narrower than the stored widths allow still leaves the content its minimum width.
- An existing `unbork.rail` preference carries over.

## Test plan
- `cd frontend && npx tsc --noEmit && npm run lint && npm test`
- `npx playwright test` for the new resize test, on the dev stack on local Docker on lin-manager-2.

## Docs and changelog
- `docs/ui/` (the shell page, or a new one): resizing, collapsing, the shortcuts and Reset layout.
- `CHANGELOG.md` `[Unreleased]` / Added: "Side rails can be resized and collapsed; the layout is remembered for each user in this browser."

## Risks and rollback
- A stored width from a large screen can be too wide on a small one; clamping to the window covers it.
- Rollback: revert the PR. Stored preferences are ignored by the old code, and the migrated `unbork.rail` key is left in place.

## Assumptions
- Assumption (not yet confirmed): "remembered per user" means per user in this browser. Following the user across browsers needs a server-side preferences table and API, which can follow as its own item if wanted.
- Assumption (not yet confirmed): the zone rail keeps its two fixed states and only gets the new store.

## Definition of done
- [ ] Resize, collapse, per-user storage and Reset layout merged to `dev`.
- [ ] Unit and Playwright tests pass.
- [ ] `docs/ui/` and `CHANGELOG.md` updated.
- [ ] `planning/roadmap.yaml` status set to done; one line in `planning/PROGRESS.md`.
