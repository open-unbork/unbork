# Stage 5 review: Governance and the directory (Community half)

Base `f4bf0f2`, head `4b87836` before this report; 16 commits, 73 files
changed outside `planning/` (+2,645, -771). Items: S-006, C-067, C-068,
C-069. Three reviews (correctness and security, performance, readability)
read the whole diff; every finding below was checked in the code before it
was sorted. Nothing critical or high was found.

## Findings

| Id | Severity | Area | File | Summary | Outcome |
|---|---|---|---|---|---|
| C-1 | medium | correctness | `tasks/run_gate_retry.py` | One budget for both tables: held syncs could starve held action runs | fixed in `808aab4` (one batch per table per round) |
| C-2 | medium | security | `api/ai.py` `roll_back_session` | An assistant session's rollback asks neither the run gate nor protection | deferred, PR-39 |
| C-3 | low | correctness | `tests/test_run_gate_followups.py` | Cut-short test depended on wall-clock timing | fixed in `808aab4` (stops after ten answers) |
| C-4 | low | correctness | `run_gate.py` | Celery's soft time limit inside a gate became a "run gate failed" refusal | fixed in `808aab4` |
| C-5 | low | correctness | `snapshots/proxmox.py` | Pre-check capabilities reused at create after a quiesce: a stopped guest got `vmstate` | fixed in `1f33ca5` (status read again) |
| C-6 | low | correctness | `snapshots/precheck.py` | Fixed 90 s group deadline refuses healthy members of very large groups; a raising check was reported as late and not logged | logging and own reason fixed in `4516071`; deadline deferred, PR-43 |
| C-7 | low | security | `crypto/key_files.py` | Git clones and CA deploys now fall back off tmpfs without saying so | fixed in `d191604` (one warning, CHANGELOG) |
| C-8 | low | correctness | `api/actions.py` | A gate's refusal of a rollback confirmation left no audit row | fixed in `1fa4cb5` |
| C-9 | low | correctness | `tasks/run_gate_retry.py` | A running run whose send failed was not held again | fixed in `808aab4` |
| P-1 | medium | performance | `actions/snapshot_readiness.py` | Unchecked hosts shown as blocked, the same tail every time, and cached | not caching a partial answer fixed in `4516071`; rest deferred, PR-40 |
| P-2 | medium | performance | `api/actions.py` (readiness route) | Pooled connection held through up to 30 s of hypervisor calls | fixed in `4516071`; coalescing misses deferred, PR-40 |
| P-3 | low | performance | `tasks/action_host.py` | Per-host fan-out of a group gets no shared reads or memory totals | deferred, PR-41 |
| P-4 | low | performance | `snapshots/proxmox.py` | Stale capabilities at create (same as C-5) | fixed in `1f33ca5` |
| P-5 | low | performance | `actions/snapshot_readiness.py` | One target query per schedule | deferred, PR-40 |
| P-6 | low | performance | `tasks/run_gate_retry.py` | Claim query has no index | deferred, PR-42 |
| R-1 | medium | readability | `snapshots/precheck.py` | `GROUP_DEADLINE` comment claimed the readiness list used it | fixed in `4516071` |
| R-2 | medium | readability | `tasks/action_group.py` | `_snapshot_phase` kept the unused `master_key`; stale docstrings | fixed in `21a5ea9` |
| R-3 | medium | readability | `docs/upgrade.md` | Said the API and the command answer the same; the API is cached | fixed in `1fa4cb5` |
| R-4 | medium | readability | `pyproject.toml` | The `fastapi-users<16` pin had no reason next to it | fixed in `21a5ea9` |
| R-5 | low | readability | several | Stacked comments, a `str` trigger, a pass-through wrapper, a raw state string, a decision taken twice, a misleading helper name, an unreachable check, docstrings promising `/dev/shm`, frontend type copies and a duplicated path test | fixed in `21a5ea9`, `d191604` |
| R-6 | low | readability | `snapshots/proxmox.py` | `resolve` and `resolve_many` repeated the reference and message | fixed in `4b87836` |
| R-7 | low | readability | `docs/ui/actions.md` | Quoted a deferral message unlike the API's | fixed in `1fa4cb5` |
| R-8 | low | readability | two tests | Names promised more than they checked | fixed in `808aab4`, `4516071` (renamed; the readiness cache test checks the cache) |
| R-9 | low | readability | `tests/test_rollback_record.py` | Still imports helpers from another test module | deferred, PR-44 |
| R-10 | low | readability | `tasks/run_gate_retry.py` | Docstring promised a hold the running path did not keep (same as C-9) | fixed in `808aab4` |

## Counts

| Severity | Found | Fixed | Deferred | Rejected |
|---|---|---|---|---|
| critical | 0 | 0 | 0 | 0 |
| high | 0 | 0 | 0 | 0 |
| medium | 9 | 7 | 2 | 0 |
| low | 17 | 12 | 5 | 0 |

C-6, P-1 and P-2 count as fixed with a remainder deferred. R-5 groups ten
low findings from the readability review into one row.

## Before and after

| | Base `f4bf0f2` | Head |
|---|---|---|
| Backend tests (local) | 5,307 passed, 12 skipped, 2 failed | 5,329 passed, 12 skipped, 2 failed |
| Backend coverage (local) | not measured | 78% (same as the stage 4 review's local figure) |
| ruff, ruff format, bandit | clean | clean |
| tsc, ESLint, Vitest | clean, 10 warnings, 36 passed | clean, 10 warnings, 53 passed |
| Playwright (local stack) | | 13 specs (hosts, groups, host and group overview, rollback confirm, palette, breadcrumbs, overview, settings, auth, schedules, sync, mobile): 84 of 86 on `next dev`, the two misses being the dev-mode overlay over the rail's foot; both pass on the static export served by the backend, as CI runs it. `ux-command-palette` failed once there under two workers and passed alone twice |

The two local backend failures were there before the stage:
`test_agent_sdk_env.py::TestStateDir::test_it_does_not_raise_on_a_permission_error`
(running as root) and
`test_cron_walk.py::test_every_offered_name_is_one_the_validator_takes`.
CI is the reference.

## Behaviours

- **Extension seam (S-006): verified by unit tests and the build.** The
  lists, the nav entries, the `/ext` page and the panels are covered by
  Vitest (permission checks, a page under its zone, a panel that throws
  failing alone); with Community's empty lists the Playwright page specs
  above pass unchanged. A real extension's entries are checked with the
  Enterprise half (E-004, E-031).
- **Confirmed rollback asks the run gate (C-067): verified** by tests for
  refuse, defer (with its audit row) and allow, and declining is never
  asked.
- **Bounded pre-check and held rows (C-068): verified** by tests with 200
  members, a node that hangs (one storage read, ends at the deadline) and a
  gate cut off mid-batch (every row asked or still leased).
- **C-069 changes no behaviour: verified.** The suite passes with only the
  wording PR-38 names changed in four tests. The review's fixes then
  changed behaviour on purpose (C-1, C-4, C-5, C-7, C-8, C-9), each with a
  test.

## Not verified

- Nothing was run against a real hypervisor in this stage: there is no
  route to lin-manager-2 or the test hosts from this environment. The
  stage's changes to snapshots (shared storage reads, memory totals,
  capabilities handed to create) are covered only by fakes. Worth one
  group run on tester, tester2 and test before the release.
- Load test (`dev/loadtest/`) not run: no Docker here.

## Verdict

**Pass.** No critical or high finding is open. Deferred: PR-39 to PR-44.

## Stage report

| Item | Status | Commits |
|---|---|---|
| S-006 Frontend extension seam | review | `0351f87`, `21a5ea9` |
| C-067 Confirmed rollbacks ask the run gate | review | `247acac`, `808aab4`, `1fa4cb5` |
| C-068 Snapshot checks and the gate retry under load | review | `5539879`, `4073d83`, `808aab4`, `4516071`, `1f33ca5` |
| C-069 Stage 4 tidy-up | done | `2fcd5ab`, `4aae326`, `21a5ea9`, `4b87836` |

Exit criteria:

- [x] Backend: pytest green apart from the two failures that were already
  there; ruff, ruff format and bandit (with the baseline) clean.
- [x] Frontend: tsc clean; ESLint 0 errors and 10 warnings, as before;
  Vitest 53 passed.
- [x] `docs/` and `CHANGELOG.md` updated (extension seam, run gate kind
  `rollback`, large-group checks, readiness cache, key-file fallback). No
  `BUGS.md` entry was fixed here.
- [x] `roadmap.yaml` and `PROGRESS.md` up to date. Stage 4 is set to done
  (its pull request was merged).
- [x] Behaviours verified as listed above, by tests; none on a real
  hypervisor.
- [x] `/review-stage 5` done, no critical or high finding open.

Nothing is blocked. The Enterprise half of the stage needs this branch on
`dev` first: its CI builds against Community's `dev`, and E-003 needs
`PLUGIN_API` 1.9.
