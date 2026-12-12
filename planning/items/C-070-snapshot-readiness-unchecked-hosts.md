# C-070: Snapshot readiness list: unchecked is not refused, shared checks, two-query targets

| | |
|---|---|
| Edition | community |
| Source | proposal PR-40 (stage 5 review, P-1, P-2, P-5), accepted by D-58 |
| Tier / score | P2 / 3.0 |
| Stage | 6 |
| Effort | M |
| Autonomy | A |
| Depends on | C-068 |

## Goal
The readiness list (`python -m app.actions.snapshot_readiness`, `GET /api/actions/snapshot-readiness`) never reports a host it did not reach as refused, does not leave the same hosts unchecked every time, and costs one round of hypervisor calls however many people open it at once.

## Scope
In scope:
- `BlockedSchedule.unchecked`: hosts not checked within `LIST_DEADLINE`, apart from `hosts` (refused). A schedule with only unchecked hosts is still listed.
- The next list checks the hosts the last one did not reach first.
- Concurrent cache misses for one set of visible hosts share one computation; a waiter whose owner went away computes for itself.
- Schedule targets load in two queries (hosts, group memberships) instead of one per schedule.
- The command exits 2 when only unchecked hosts are left.

Out of scope:
- A periodic task that computes the list ahead (the spec allowed "a short cache or a task"; coalescing was chosen, so nothing new runs on beat).
- Frontend: nothing in the UI reads this endpoint yet.

## Implementation steps
1. `app/actions/snapshot_readiness.py`: `UncheckedHost`, `BlockedSchedule.unchecked`, `_targets_of`, `_last_unchecked` ordering, `_inflight` coalescing in `cached_blocked_schedules`, CLI output and exit codes.
2. `docs/upgrade.md`: the not-checked section and exit codes. `CHANGELOG.md`, Changed.

## Acceptance criteria
- A host past the deadline is in `unchecked`, not in `hosts`, in the API and the command.
- A second list checks those hosts first.
- Two concurrent requests for the same visible hosts make one computation.
- `_targets_of` runs two statements for any number of schedules.

## Test plan
`tests/test_snapshot_precheck.py`, class `TestReadinessNotChecked`, and the existing readiness tests.

## Definition of done
- [ ] Tests pass; docs and changelog updated; roadmap and PROGRESS updated.
