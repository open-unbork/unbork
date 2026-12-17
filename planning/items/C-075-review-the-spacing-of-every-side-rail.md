# C-075: Review the spacing of every side rail, starting with the Operations pane

| | |
|---|---|
| Edition | community |
| Source | user (Dennis, 2026-12-13, D-61) |
| Tier / score | P2 / 7.0 |
| Stage | 7 |
| Effort | S |
| Autonomy | B |
| Depends on | none |

## Goal
Every side column in the UI is as wide as its content needs and no wider, so the page content gets the room. Dennis finds the Operations pane (the second column, with Plans, Drift, Actions, Runs, Alerts and Audit) too wide: at a fixed 208 px its longest label uses about half of it. This item measures each rail against its content, settles one set of widths and spacings, and applies it. Letting the operator change the widths is C-076.

## Scope
In scope:
- An inventory of every side column, with its current width, padding and what decides it. Known today:
  - the zone rail (`components/shell/rail.tsx`): `RAIL_W = 50` icons only, `RAIL_W_EXPANDED = 150` with names;
  - the zone pane (`components/shell/pane.tsx`): `w-[208px]` for every zone (Overview, Fleet, Operations, Assistant), plus the 13 px strip that reopens it (`components/app-shell.tsx`);
  - the Assistant session list (`components/ai/session-list.tsx`): `lg:w-[260px]`;
  - the plan review aside (`app/(dashboard)/plans/_steps/review-step.tsx`): `w-[288px]`, on the right.
  Search for any other fixed-width column (`w-[NNNpx] shrink-0`, `aside`) when starting; an extension's pane entries (`frontend/lib/extensions.ts`) count too.
- For each one: the widest content it must hold (longest label in each zone with a "99+" count badge, the longest translated or extension-supplied label the seam allows, a session title), the padding on each side, and the row height and gaps, compared with the other rails so they read as one system.
- One width per rail, chosen from that measurement. The pane may get one width per zone if the zones differ a lot, but a single width that fits the widest zone is preferred, so the content edge does not jump between zones. Truncation with a tooltip where a label can still be too long.
- Named constants for the widths next to `RAIL_W` (for example `PANE_W`), so C-076 has one place to read defaults and limits from.
- Before and after screenshots of each zone, light and dark, at 1440 and 1024 px wide (the overlay pane), in the PR.

Out of scope:
- Resizing or collapsing by the operator, and remembering it (C-076).
- The phone layout (bottom tab bar), apart from checking it is unchanged.
- Reordering or renaming navigation entries.

## Context
- `AppShell` (`frontend/components/app-shell.tsx`) lays out rail, pane and content in a row; below `NARROW` the pane becomes an overlay positioned at the rail's width, below `MOBILE` the rail is a bottom bar.
- `Pane` renders the zone's items from `components/shell/zones.ts`, with count badges from `use-shell-counts.ts`.
- `frontend/FRONTEND.md` describes the shell (Pattern A) and the kit's spacing; update it with the widths and the rule for choosing them.

## Dependencies
- None. C-076 builds on the constants this item introduces.
- Enterprise: its build adds Settings sections and pane entries through `lib/extensions.ts`; the chosen widths must still fit those labels. Check the Enterprise frontend's longest entry before settling.

## Implementation steps
1. Inventory the side columns (list above plus a search) and record width, padding and widest content in the PR description.
2. Measure the widest content per rail in both themes and both platforms' default fonts (the comment on `RAIL_W_EXPANDED` notes font differences), and pick widths with a little slack.
3. Introduce the constants, apply the widths and any padding fixes, and make labels truncate with a `title`.
4. Check the overlay pane at 1024 px and the bottom bar at 390 px still behave.
5. Screenshots, `FRONTEND.md`, changelog.

## Acceptance criteria
- The Operations pane is narrower than 208 px, holds "Actions" and "Drift" with a "99+" badge without truncation, and the content area gains the difference.
- Every side column's width comes from a named constant, and `FRONTEND.md` lists them.
- No zone's labels truncate at the default font size with today's navigation, in either theme; a deliberately long extension label truncates with a tooltip instead of wrapping or overflowing.
- The overlay pane and the phone layout look and behave as before apart from the width.

## Test plan
- `cd frontend && npx tsc --noEmit && npm run lint && npm test`
- Playwright screenshots of each zone at 1440, 1024 and 390 px, light and dark, attached to the PR; run against the dev stack on local Docker on lin-manager-2.

## Docs and changelog
- `frontend/FRONTEND.md`: the rail widths and how to choose one for a new column.
- `CHANGELOG.md` `[Unreleased]` / Changed: "Side rails, starting with the Operations pane, are narrower and evenly spaced, leaving more room for the page."

## Risks and rollback
- A narrower pane can truncate a label an extension adds. The tooltip covers it, and the Enterprise check in Dependencies catches the known ones.
- Rollback: revert the PR. No backend or data change.

## Assumptions
- Assumption (not yet confirmed): one pane width for all zones, rather than one per zone.
- Assumption (not yet confirmed): the zone rail's 50 and 150 px stay unless the measurement shows slack; Dennis named the pane, not the rail.

## Definition of done
- [ ] Widths and spacing merged to `dev`, with screenshots in the PR.
- [ ] `FRONTEND.md` and `CHANGELOG.md` updated.
- [ ] `planning/roadmap.yaml` status set to done; one line in `planning/PROGRESS.md`.
