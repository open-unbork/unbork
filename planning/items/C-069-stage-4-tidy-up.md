# C-069: Stage 4 tidy-up: one rollback decision helper and small cleanups

| | |
|---|---|
| Edition | community |
| Source | stage 4 review, proposals PR-37 and PR-38, scheduled 2026-12-09 (D-57) |
| Tier / score | P2 / 3.0 |
| Stage | 5 |
| Effort | M |
| Autonomy | A |
| Depends on | C-004, C-067 |

## Goal

The rollback decision and its record live in one place, and the review's small findings are gone.
No behaviour changes.

## Scope

In scope: everything listed under PR-37 and PR-38 in `planning/PROPOSALS.md`, PR-37 first. The
`fastapi-users<16` pin is a dependency change and gets its own commit.

Out of scope: any change a test would notice, apart from the provider-neutral wording in PR-38
(the four tests that grep "no Proxmox VM mapping" change with it).

## Acceptance criteria

- Both executors call `rollback_policy.decide(...)`; neither compares rollback strings itself.
- The dead code PR-38 lists is gone, and the full suite passes unchanged apart from the wording.

## Test plan

- The full backend suite, `npx tsc --noEmit`, `npm run lint` and `npm test`.
