# C-068: Snapshot checks and the gate retry under load

| | |
|---|---|
| Edition | community |
| Source | stage 4 review, proposals PR-35 and PR-36, scheduled 2026-12-09 (D-57) |
| Tier / score | P1 / 4.0 |
| Stage | 5 |
| Effort | M |
| Autonomy | B |
| Depends on | C-005, C-066 |

## Goal

The snapshot pre-check and the run gate's retry task stay bounded on large groups and under a slow
gate, before the first Enterprise gate (E-003) ships in this stage.

## Scope

In scope, one commit each (details in `planning/PROPOSALS.md`):
- PR-35: a semaphore and an overall deadline on the group pre-check, `_snapshot_member` and
  `blocked_schedules`; node storage read once per node; capabilities passed into `create()`;
  free space and memory totalled per storage across members; `_resolve_members` once per run; the
  readiness list served from a short cache or a task.
- PR-36: `run_gate_retry` claims a bounded batch (`FOR UPDATE SKIP LOCKED`), clears each hold
  only after that row's verdict (re-holding what it did not reach), and asks under a semaphore;
  the scheduler checks the gate hold before protection; the reset-password route hashes in a
  thread.

## Acceptance criteria

- A 200-member group makes at most the semaphore's number of hypervisor calls at once, and the
  pre-check ends within its deadline with the node down.
- 20 members that each fit alone but not together on one storage are reported as not fitting.
- 300 held rows and a gate that times out: every row is either asked or still held after the
  task ends; none is left pending without a hold.

## Test plan

- `cd backend && pytest tests/test_snapshot_precheck.py tests/test_action_group.py tests/test_run_gate_retry.py tests/test_password_reset.py -q`.
