# Stage 4 review: Rollback you can trust

Base `b387d77`, head `b869f45` before this report; 29 commits, 138 files
changed outside `planning/` (+9,851, -663). Items: S-003, C-065, C-004,
C-005, C-044, C-006, C-012, C-007, C-016, C-066, C-023. Three reviews
(correctness and security, performance, readability) read the whole diff;
every finding below was checked in the code before it was sorted. The full
suite also caught 11 tests the stage itself broke (T-1).

## Findings

| Id | Severity | Area | File | Summary | Outcome |
|---|---|---|---|---|---|
| C-1 | high | correctness | `api/actions.py`, `tasks/action_rollback.py` | A confirmed rollback whose worker died left the host `rolling_back`, busy for good | fixed in `35ade77` (sweeper, `rollback_started_at`, migration 0067) |
| C-2 | medium | correctness | `api/actions.py` | Confirm and decline sent together both went through | fixed in `35ade77` (compare-and-set, 409) |
| C-2b | medium | correctness | `tasks/action_rollback.py` | A declined rollback's unquiesce runs without claiming the host | deferred, BUG-181 |
| C-3 | medium | security | `auth/password_reset.py` | Reset token in the query string reached the access log | fixed in `2ce24ff` (fragment) |
| C-4 | low | correctness | `tasks/run_gate_points.py` | A retried CA deploy reached the gate as every module | fixed in `65a10f7` |
| C-5 | low | correctness | `tasks/action_orchestrator.py` | A group run whose members all became protected ended `succeeded` | fixed in `b869f45` |
| C-6 | low | security | `api/actions.py` | A confirmed rollback asks neither the run gate nor the protected flag | fixed in part: refused on a protected host (D-56 (b)); the run gate is C-067 in stage 5 (D-57) |
| C-7 | low | correctness | `api/discovery.py` | Discovery bulk-add writes no `host_created` row (C-065 asked to file it) | deferred, BUG-180 |
| C-8 | low | correctness | `tasks/action_rollback.py` | No SSH key: `rollback_failed` recorded without trying the revert | deferred, BUG-182 |
| T-1 | medium | correctness | `tests/test_group_module_sync.py` | 11 tests compared whole answers that C-016 extended with `skipped_protected` | fixed in `fa7b472` |
| P-1 | medium | performance | `actions/snapshot_readiness.py` | Serial live hypervisor checks in a request | deferred, PR-35 |
| P-2 | medium | performance | `tasks/action_group.py`, `snapshots/proxmox.py` | Unbounded parallel pre-check; free space judged per member on shared storage | deferred, PR-35 |
| P-3 | medium | performance | `notifications/service.py` | Failure email scanned every host's output; rollback lines uncapped | fixed in `9349d76` |
| P-4 | medium | performance | `tasks/run_gate_retry.py` | Clears every hold first; a slow gate past the time limit strands rows | deferred, PR-36 |
| P-5 | low | performance | `tasks/host_lock.py` | No index for held rollback states asked on every claim | fixed in `35ade77` (partial index, 0067) |
| P-6 | low | performance | `tasks/action_group.py` | Providers resolved three times per destructive group run | deferred, PR-35 |
| P-7 | low | performance | `tasks/scheduled_action_schedule.py` | Protection checked before the cheap gate hold | deferred, PR-36 |
| P-8 | low | performance | `main.py` (reset route) | Two password hashes on the event loop per reset | deferred, PR-36 |
| R-1 | medium | readability | `action_host.py`, `action_group.py` | Rollback decision and record written twice, keyed on strings | deferred, PR-37 |
| R-2 | medium | readability | `action_host.py` | `unquiesce_done` also means "keep closed" | deferred, PR-37 |
| R-3 | medium | readability | `action_group.py` | Group path replaced the provider's error with a Proxmox sentence | fixed in `b869f45`; log wording deferred, PR-38 |
| R-4 | medium | readability | `components/rollback.tsx` | Raw sonner toasts; a refusal closed by itself | fixed in `b869f45` |
| R-5 | medium | readability | `components/rollback.tsx` | "Kept" banner blamed rollback mode Never for any kept snapshot | fixed in `b869f45` |
| R-6 | medium | readability | `tasks/action_rollback.py` | Leans on a dozen private helpers; `_GoneAction` copies attributes | deferred, PR-37 |
| R-7 | medium | readability | `ai/remediation.py` | Told a `never` host to roll back from the session page, which refuses | fixed in `b869f45` |
| R-8 | medium | readability | `docs/ui/actions.md` | Wrong step number; mode said to be set on Overview | fixed in `b869f45` |
| R-9 | low | readability | several | Dead code, literals, small duplicates, stale comments, protocol drift, shared fixtures, fastapi-users pin | deferred, PR-37 and PR-38 |
| R-10 | low | readability | `rollback.test.ts` | Test name claimed a match with the run log | fixed in `b869f45` |
| R-11 | low | readability | `CLAUDE.md`, `FRONTEND.md` | Stale: "Community uses none of the hooks"; auth routes list | fixed in `b869f45` |
| R-12 | low | readability | `reset-password-form.tsx` | Server errors shown as "no answer"; decision on display text | fixed in `b869f45`; move to `lib/` deferred, PR-38 |

## Counts

| Severity | Found | Fixed | Deferred | Rejected |
|---|---|---|---|---|
| critical | 0 | 0 | 0 | 0 |
| high | 1 | 1 | 0 | 0 |
| medium | 17 | 11 | 6 | 0 |
| low | 13 | 6 | 7 | 0 |

R-9 groups thirteen low findings from the readability review into one row;
R-3 and R-12 count as fixed with a remainder deferred.

## Before and after

| | Base `b387d77` | Head |
|---|---|---|
| Backend tests (local) | 5,011 passed, 12 skipped, 1 failed | 5,310 passed, 5 skipped, 1 failed |
| Backend coverage (local) | not measured | 78% (CI reported 84% at stage 2; the local run skips the container-only paths) |
| ruff, ruff format, bandit | clean | clean |
| tsc, ESLint, Vitest | clean, 10 warnings, 33 passed | clean, 10 warnings, 36 passed |
| Playwright (local stack) | | auth, hosts, run-rollback-confirm 24/24; earlier items' specs green when they landed |
| Enterprise `pytest -q` | | 83 passed, 1 failed (`test_tls_accepts_a_server_reached_by_its_ip_address`: this environment's OpenSSL rejects the test CA for a missing Authority Key Identifier; no Community code involved) |

The one local backend failure is the known run-as-root case
(`test_agent_sdk_env.py::TestStateDir::test_it_does_not_raise_on_a_permission_error`).
CI is the reference.

## Checked on a real hypervisor

On 2026-12-09, from a stack built from `ae52598` in local Docker on
lin-manager-2, against tester2 (VM 801 on pvebig, `zfs-vm`), seven runs of
a throwaway destructive action that writes a marker file and can be set to
fail. The live instance was only read.

- **C-044, pass.** With `workflow.snapshot_include_memory=1` a failed run
  logged `[snapshot] created … (with memory)`, rolled back and said
  "running processes were restored from the snapshot's memory". The boot
  id was unchanged, a `sleep` and a counter loop writing to `/dev/shm`
  kept their PIDs and the counter carried on, uptime was not reset, the
  marker was gone and no snapshot was left. With memory off the boot id
  changed and uptime restarted, as the log said.
- **S-003, pass.** Every `[snapshot]`, `[cleanup]` and `[rollback]` line
  pattern in 30 days of live 2.0.0 runs (552 snapshots, 23 rollbacks)
  appears unchanged; the only additions are ` (with memory)`, C-006's two
  rollback lines and C-005's `[snapshot] not possible`.
- **C-005, pass.** No mapping: refused before the playbook, no marker.
  A 10,240 GB floor: refused with "storage zfs-vm has 1236.4 GB free,
  under the 10240 GB floor", no marker. `warn`: the run went on and logged
  the reason. The storage-type case (a disk on storage that cannot
  snapshot) was not run, because it changes VM 801 itself.

Two findings came out of it, both fixed here: the Add Proxmox node
dialog named too few token privileges (a token made from it could not
discover a VM; without `Datastore.Audit` the storage and free-space checks
were skipped in silence, now logged as a `[snapshot] note`), in `ae52598`;
and settings reach a worker up to 60 seconds after a change, now in the
settings guide.

## Not verified, and why

- C-016: a sync to a real protected host (covered at API, orchestrator
  and group level by tests).
- C-023 ran end to end on a local stack with a mail catcher (request,
  link from the caught mail, new password, sign in, second use refused,
  audit row, no token in either log), not on `lin-manager-2`.

## Verdict

**Pass**: no critical or high finding is open. CI is green; the
real-hypervisor checks above pass.

## After the review

Dennis answered the open questions (D-57). A confirmed rollback is now
refused on a protected host, in the API and again in the rollback task.
`actions.unsnapshottable_host` defaults to `warn`, and the host's
rollback point panel says which policy applies. PR-35 to PR-38 and
D-56 (a) are scheduled in stage 5 as C-067 to C-069.

## Stage report

### Items

| Item | Class | Status |
|---|---|---|
| S-003 Snapshot provider interface | B | review |
| C-065 Audit host create, edit and delete | A | done |
| C-004 Rollback policy: stateful flag and rollback_mode | B | review |
| C-005 Check that a snapshot is possible first | B | review |
| C-044 Keep the VM's memory in the snapshot | B | review |
| C-006 Log what a rollback discarded | A | done |
| C-012 Notify on action-run failure | A | done |
| C-007 Rollback safety in the UI and docs | B | review |
| C-016 Protected hosts | B | review |
| C-066 Run gate follow-ups | B | review |
| C-023 Password reset by email | B | review |

Nothing is blocked. Migrations 0063 to 0067 are additive and were run up,
down and up again on the local stack.

### Exit criteria

| Criterion | Result |
|---|---|
| Backend tests, ruff, bandit | met; one known local failure (run as root) |
| Frontend tsc, lint (no new warnings), unit tests | met: clean, 10 warnings as before, Vitest 36 |
| docs and CHANGELOG for every user-visible change; fixed BUGS deleted | met |
| roadmap.yaml and PROGRESS.md up to date | met |
| Review done, no critical or high open | met |
| Stateful host not auto-rolled back unless mode allows; says why | tests |
| Quiesced stateful host: auto rollback, closed while awaiting (D-53, D-54) | tests |
| Host create, edit, delete each audited, no secrets | tests (discovery bulk-add is BUG-180) |
| Unsnapshottable destructive run refused before the playbook | tests, and on tester2 for no mapping and no room |
| Memory snapshot: rolled-back VM running with processes intact on "test" | met on tester2 (VM 801), see above |
| Every executor Proxmox call through the provider; snapshot tests unchanged | tests (`test_snapshot_provider.py` guards it) |
| Run and audit log say what a rollback discarded | tests |
| Protected host: sync refused at API, orchestrator, group | tests |
| Action on protected host refused unless allow_on_protected; assistant read-only | tests |
| Run gate outside the lock; held rows free until due; asked again after a wait | tests (pg_locks check, 300 held rows) |
| Failed scheduled action emails subscribers, naming awaiting hosts | tests |
| Password reset email with a working, single-use, expiring link | local stack with a mail catcher |
