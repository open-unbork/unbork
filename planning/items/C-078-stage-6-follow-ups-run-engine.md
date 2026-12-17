# C-078: Stage 6 follow-ups in the run engine: fresher pre-checks, group results once, one busy rule

| | |
|---|---|
| Edition | community |
| Source | proposals PR-46, PR-48, PR-49 (stage 6 review), accepted by D-59 |
| Tier / score | P2 / 3.0 |
| Stage | 7 |
| Effort | S |
| Autonomy | B |
| Depends on | C-071, S-013 |

## Goal
Three small changes to how runs behave, each found in the stage 6 review.

## Scope
- PR-46: a run-level snapshot pre-check answer (C-071) stands for a host's task only while it is at most `RUN_PRECHECK_MAX_AGE_SECONDS` (600) old; an older one, or one stored without a time, makes the host check itself again, alone.
- PR-48: a group run's run-level `set_stats` data is stored once in `action_runs.results` (additive migration 0075), returned as the run's `results` by the run detail endpoint once the run has ended (null in lists and while it runs); members keep only their own `per_host` entry. The run page shows "run results" above the host's. Changes the API shape of an unreleased feature (S-013).
- PR-49: `check_hosts_busy` looks at a running `AIRollback` only while the assistant is enabled, as `check_host_busy` does, so a row left behind cannot hold group runs forever once it is off. Changes when group runs wait.

## Acceptance criteria
- A test per change: an old answer is checked again; a group run stores run-level data on the run and only per-host entries on members; with the assistant off neither busy check sees a running rollback, with it on both do.

## Definition of done
- [ ] Tests pass; docs and CHANGELOG updated; roadmap and PROGRESS updated.
