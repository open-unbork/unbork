# C-071: Run-level snapshot pre-check for per-host fan-out

| | |
|---|---|
| Edition | community |
| Source | proposal PR-41 (stage 5 review, P-3), accepted by D-58 |
| Tier / score | P2 / 3.0 |
| Stage | 6 |
| Effort | M |
| Autonomy | B |
| Depends on | C-068 |

## Goal
A group target of an ordinary (`supports_host: true`) destructive action gets the same shared pre-check as group dispatch: node storage read once and memory snapshots allotted across the members (`check_many`, `allot_memory`), instead of each member's task deciding alone.

## Scope
In scope:
- The orchestrator pre-checks the run's hosts once, before it sends any, when the run is a real run (not dry) of a destructive action with snapshots on, sent to the default per-host task, on two or more hosts.
- The answers go to Redis (`action_precheck:<run id>`, a hash by host id, kept for the run's deadline). A host's task uses its answer in place of its own `check_vm`, and hands the capabilities to the provider's `create` as before.
- Late answers (past `GROUP_DEADLINE`) and hosts without a machine are not stored; those tasks check for themselves, as does a host re-sent by the host queue after the answers expired, and every host when the run check fails.

Out of scope:
- Built-in per-host tasks (no snapshots).
- Rechecking at snapshot time: the answer can be up to a run's length old, the same trade group dispatch already makes.

## Implementation steps
1. `app/snapshots/precheck.py`: `check_run`, `store_run`, `load_run` and their JSON form.
2. `app/tasks/action_orchestrator.py`: `_StartedRun.precheck_host_ids` / `precheck_ttl`, `_precheck_host_ids`, `_precheck_run` before `_drive`.
3. `app/tasks/action_host.py`: `_snapshot_precheck_ok` reads `load_run` first.
4. `docs/ui/actions.md` memory paragraph; `CHANGELOG.md`, Changed.

## Acceptance criteria
- Twenty 16 GB members of one group on 100 GB free: the first six keep memory, the rest are disk-only, whichever executor runs the action.
- The orchestrator's check happens before the first host is sent; a failure there is logged and changes nothing else.
- A host task with a stored answer does not ask the hypervisor again.

## Test plan
`tests/test_snapshot_precheck.py`, classes `TestRunPrecheck` and `TestRunPrecheckHosts`, plus the orchestrator and host-phase suites.

## Definition of done
- [ ] Tests pass; docs and changelog updated; roadmap and PROGRESS updated.
