# C-066: Run gate follow-ups: ask outside the lock, cheap holds, ask again after a wait

| | |
|---|---|
| Edition | community |
| Source | proposed, accepted proposals PR-22 to PR-25 (`planning/PROPOSALS.md`, D-52), scheduled in stage 4 by D-55 |
| Tier / score | P1 / 4.5 |
| Stage | 4 |
| Effort | M |
| Autonomy | B |
| Depends on | none |

## Goal

The run gate (S-002) is ready for the first real gate, Enterprise maintenance windows (E-003,
stage 5): a slow gate never holds a host's advisory lock, a long freeze costs almost nothing
while it holds, and an action run that waited for a busy host is asked again before it starts.

## Scope

In scope, one commit each:
- PR-22: ask the gate outside `pg_advisory_xact_lock`, and bound each gate call with a timeout.
- PR-23: `retry_held` asks the gate before sending, pushes `gate_retry_at` forward on a repeated
  deferral, and loads due rows in one query.
- PR-24: a deferred schedule keeps its hold and is not asked again until `retry_at`.
- PR-25: an action run that had to wait for a host is asked again at the per-host claim.

Out of scope:
- The rest of the stage 1 tidy-up (PR-26, PR-27, PR-29, PR-30).
- Any change to the `register_run_gate` contract. If one turns out to be needed, it is a
  `PLUGIN_API` minor bump and the spec is updated first.

## Context

- `backend/app/run_gate.py::check_run` (about line 166) asks every gate; a gate that raises refuses.
- `backend/app/tasks/run_gate_points.py`: `gate_sync_job` (about line 59) runs inside
  `host_sync_orchestrator.py::_claim_or_defer` (about line 260), which holds the host's advisory
  lock; `gate_action_run` (about line 114) asks once when the orchestrator picks the run up.
- `backend/app/tasks/run_gate_retry.py::retry_held` (about line 26) resends each due held row
  as a full Celery task, loading rows one by one.
- `backend/app/tasks/scheduled_action_schedule.py::_gate_schedule` (about line 156) ignores
  `verdict.retry_at`.
- Per-host claims: `action_host.py::_claim_or_defer` (about line 390),
  `action_group.py::_claim_or_defer_group` (about line 196), `ca_cert_action.py::_claim_or_defer`.
- `CLAUDE.md`, "Extensions (plugins) and directory sign-in", documents today's behaviour
  ("An action run is asked once ... not again after waiting for a busy host"). It changes here.
- Decision D-34: a refused or deferred run is accepted, then fails or waits with the reason.

## Implementation steps

1. PR-22. In each claim path, ask the gate before taking the lock; then lock and re-check that
   the host is still free. A gate verdict obtained before the lock is still valid for that
   claim. Add `run_gate.gate_timeout_seconds` (setting, default 10): `check_run` wraps each gate
   in `asyncio.wait_for` and treats a timeout as a refusal with "run gate timed out".
2. PR-23. `retry_held`: one query for every due row; ask the gate for each in the beat task
   itself; send a task only on `allow`; on `defer`, write the new `retry_at` (or now plus a
   backoff capped at 15 minutes when the gate gave none); on `refuse`, end the row as D-34 says.
   Tell gate authors in the docs to return a real `retry_at`.
3. PR-24. Store the hold on the schedule (`gate_retry_at` on `scheduled_actions`, in a migration,
   or the existing hold column if one fits) and skip the gate until it is due.
4. PR-25. In `action_host` and `action_group`, when the claim had deferred at least once, ask the
   gate again before running. A refusal fails that host run (or, for a group, the members not yet
   started) with the reason; members already done keep their results. A deferral re-holds them.
5. Update `CLAUDE.md` and `docs/` where they describe when a run is asked.
6. Tests: a gate that sleeps does not hold the advisory lock (a second claim on another host and
   a `release_host_queue` complete while it sleeps); a timeout refuses; 300 held rows under one
   long deferral produce no Celery sends until due; a held schedule asks once per `retry_at`; an
   action run allowed at pick-up and refused after waiting does not start.

## Acceptance criteria

- No gate call happens while a host's advisory lock is held (asserted in tests by a gate that
  checks `pg_locks`).
- A still-held row costs no Celery task until its `retry_at`.
- A run that waited for a host is asked again; a refusal then stops it before the playbook.

## Test plan

- `cd backend && pytest tests/test_run_gate.py tests/test_run_gate_retry.py tests/test_scheduled_action_schedule.py tests/test_action_host.py tests/test_action_group.py tests/test_host_lock.py -q`, then the full suite before the stage review.

## Docs and changelog

- `CHANGELOG.md` `[Unreleased]`, Changed: "Run gates are asked outside the host lock, with a
  timeout, and again when an action run had to wait for its host."

## Risks and rollback

- Asking outside the lock opens a window where the host's state changes between the verdict and
  the claim; the re-check under the lock handles that. Back out by reverting the commits.

## Definition of done

- [ ] PR-22 to PR-25 done, one commit each; PROPOSALS.md marks them done.
- [ ] Tests green; ruff clean; CLAUDE.md and docs updated.
- [ ] `planning/roadmap.yaml` status set, one line added to `planning/PROGRESS.md`.
