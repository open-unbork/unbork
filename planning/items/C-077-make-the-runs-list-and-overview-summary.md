# C-077: Make the Runs list and the Overview summary load faster, with paging on Runs

| | |
|---|---|
| Edition | community |
| Source | user (Dennis, 2026-12-13, D-61) |
| Tier / score | P2 / 4.5 |
| Stage | 7 |
| Effort | M |
| Autonomy | B |
| Depends on | none |

## Goal
Operations → Runs and the Overview summary tab feel slow to load. This item first measures where the time goes, then fixes what the measurement points at. For Runs, Dennis suggests paging that defaults to 50 rows, so a page never loads more than it shows.

## Scope
In scope:
- **Measure first.** On the lin-manager instance (read-only use) and on a seeded stack on lin-manager-2, record for each page: the requests it makes, their count, server time and payload size, and the time to first useful render. Write the numbers in the PR, before and after.
- **Runs** (`frontend/app/(dashboard)/runs/page.tsx`): today it calls `useActivityStream(100)` (`frontend/lib/activity.ts`), which fetches the newest 100 sync jobs (`GET /api/sync/jobs?limit=100`), up to 100 action runs (`GET /api/actions/runs?limit=100`) and every host (`GET /api/hosts`), merges and sorts them in the browser, and filters kind and status there too. Likely fixes, chosen from the measurement:
  - Paging with a default page size of 50 (choices 25, 50, 100), using the kit's `Pager` (`components/ld/pager.tsx`), with the page in the URL.
  - Kind and status filters applied on the server, so a filter does not page through rows it then hides.
  - One merged, server-sorted stream endpoint (for example `GET /api/activity?limit=&before=&kind=&status=`) with a keyset cursor (`created_at`, id), instead of two lists merged in the browser. It needs `require("hosts.view", scope=anywhere)` and `visible_filter()`, like the lists it replaces.
  - Host names returned with the rows instead of loading every host.
- **Overview summary** (`frontend/app/(dashboard)/overview/client-page.tsx` and `_tabs/summary.tsx`): it asks for 24 hours of activity (`useActivityStream(200, 30_000, 24)`, and up to 500 action runs over 7 days for the 7-day view), schedules, the pending queue, failed runs, stuck operations and hosts, and computes counts and buckets in the browser. Likely fixes:
  - Counts and time buckets (the tiles, `BucketStrip`, `History`) computed on the server by one summary endpoint, so the tab no longer downloads hundreds of rows to count them.
  - Fewer and lighter list responses (only the fields the tab shows; no per-host output or event data).
  - Requests that can start together not waiting on each other, and the 30 s refetch not re-downloading unchanged data.
- **Database**: `EXPLAIN ANALYZE` the queries behind these routes with a realistic row count (seed tens of thousands of sync jobs and action runs), and add indexes where a sort or filter scans (for example `created_at DESC` with status or kind). Migrations hand-written and additive.

Out of scope:
- Other pages, unless the fix is shared (the activity stream is also used by the Overview's Activity tab, which should benefit too).
- Archiving or deleting old runs (retention is a separate question).
- Caching layers outside PostgreSQL and the browser's query cache.

## Context
- `useActivityStream` merges `SyncJobRow` and `ActionRun` into `ActivityItem`s; the Activity tab and the summary share it.
- `GET /api/actions/runs` caps `limit` at 100 without `since`, and the summary's `since` form asks for up to 500.
- Every list route narrows with `visible_filter()` / `visible_host_ids()` (Access control in `CLAUDE.md`); a new endpoint must too, or Enterprise RBAC would leak rows.

## Dependencies
- None.
- Enterprise: scoped users must see the same rows as today; `tests/test_permission_scopes.py`'s stand-in resolver covers any new route.

## Implementation steps
1. Seed a realistic data set on lin-manager-2 and measure both pages; also measure the live instance read-only. Record the numbers and the main cost in each page.
2. Runs: paging at 50 by default, server-side filters, and the merged stream endpoint if the measurement supports it.
3. Overview summary: the summary endpoint for counts and buckets, and lighter lists.
4. Indexes from `EXPLAIN ANALYZE`, in an additive migration.
5. Measure again and put before and after in the PR.

## Acceptance criteria
- Runs loads at most one page (50 rows by default) plus what it needs to label them; paging and the filters work together, and the page is in the URL.
- The Overview summary shows the same numbers as before on the same data, from fewer and smaller responses.
- On the seeded data set, both pages' time to first useful render and total bytes are lower than before, with the numbers in the PR.
- A scoped user (stand-in resolver) sees only their hosts' runs on both pages, as today.
- `tests/test_permissions.py` passes for any new route.

## Test plan
- `cd backend && source .venv/bin/activate && pytest tests/ -q -k "activity or runs or overview or permission"`, then the full suite before the stage review.
- `cd frontend && npx tsc --noEmit && npm run lint && npm test`
- Measurements on local Docker on lin-manager-2 with seeded data; the live instance on lin-manager only read, never changed.

## Docs and changelog
- `docs/ui/` for Runs paging.
- `CHANGELOG.md` `[Unreleased]` / Changed: "Operations → Runs pages its results (50 by default) and filters on the server; the Overview summary loads faster."

## Risks and rollback
- Counts moved to the server can disagree with the old browser counts at the edges (time zones, a run that changes status between requests). Compare both on the same data before switching.
- Rollback: revert the PR; an index migration can stay.

## Assumptions
- Assumption (not yet confirmed): 50 rows is the default page size, as Dennis suggested.
- Assumption (not yet confirmed): a new merged endpoint is acceptable if the measurement shows the two-list merge is the cost.

## Definition of done
- [ ] Measurements, fixes and before/after numbers merged to `dev`.
- [ ] Tests green; docs and `CHANGELOG.md` updated.
- [ ] `planning/roadmap.yaml` status set to done; one line in `planning/PROGRESS.md`.
