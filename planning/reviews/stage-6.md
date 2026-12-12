# Stage 6 review: Day-two operations (Community half)

Base `e9f2344`, head `d56782d` before this report; 15 commits, 69 files
changed outside `planning/` (+4,523, -470). Items: C-017, C-018, C-013,
S-013, C-021, C-070, C-071, C-072, plus C-014 and C-015, which were built
ahead of the stage (D-53) and checked here. Three reviews (correctness and
security, performance, readability) read the whole diff; every finding
below was checked in the code before it was sorted. Nothing critical or
high was found.

## Findings

| Id | Severity | Area | File | Summary | Outcome |
|---|---|---|---|---|---|
| C-1 | medium | security | `ai/host_claim.py`, `ai/loop.py`, `ai/agent_sdk/runner.py` | An AI command could claim a host its session does not cover, or one the model made up, before the tool refused it | fixed in `ac53848` (the claim takes only the session's target host; a refused call claims nothing) |
| C-2 | medium | correctness | `api/actions.py` (rerun) | A bare rerun of a dry-run preview ran for real, and dropped the original's metrics destinations | fixed in `6b146af` (both inherited; the body can still set `dry_run`) |
| C-3 | medium | correctness | `actions/snapshot_readiness.py` | The hosts left unchecked were remembered per API process, so a second list on another process started from the front again | fixed in `3440e30` (Redis set for a day, in-process fallback) |
| C-4 | low | correctness | `notifications/service.py` | The CA expiry dedupe key had no expiry date, so a renewed certificate never warned again | fixed in `e5aa0b0` |
| C-5 | low | correctness | `schedule-action-dialog.tsx` | Scheduling from a rerun of chosen hosts silently widened it to the whole group | fixed in `0fcde8b` (warning) |
| C-6 | low | correctness | `api/actions.py` | The rerun did not say which named hosts had left the target; `_insert_run` accepted host ids without `rerun_of` | fixed in `6b146af` |
| C-7 | low | correctness | `tests/test_snapshot_provider.py` guard | The new public `delete_snapshot` in `action_host` looked like a Proxmox call around the provider | fixed in `ac53848` (renamed `delete_run_snapshot`) |
| C-8 | low | correctness | `tasks/host_lock.py` | `check_hosts_busy` checks a running assistant rollback even with the assistant off, unlike `check_host_busy` (there before stage 6) | deferred, PR-49 |
| P-1 | medium | performance | `api/actions.py` (`get_run`) | A running run's page polled every host's results each second | fixed in `0393a2a` (deferred until the run ends) |
| P-2 | low | performance | migration 0071 | `ai_host_claims` had no index on `host_id` or `tool_call_id` | fixed in `0393a2a` (amended before release) |
| P-3 | low | performance | `ai/host_claim.py` | A waiting AI command looked again only every 10 s | fixed in `6b146af` (3 s) |
| P-4 | low | performance | `tasks/action_host.py` | set_stats data read back from stored events after the play | deferred, PR-45 |
| P-5 | low | performance | `snapshots/precheck.py` | Run-level answers can be an hour old by a late batch | deferred, PR-46 |
| P-6 | low | performance | `ai/host_claim.py` | A waiting AI command polls instead of taking a queue position | deferred, PR-47 |
| R-1 | medium | readability | `action-run-detail.tsx` | Results drawn with a hand-rolled table and `pre` instead of the kit | fixed in `0fcde8b` (`Facts`, `CodeBlock`) |
| R-2 | medium | readability | `schedule-action-dialog.tsx` | Read `__dry_run` by name, and showed the Scheduled actions link by matching the message text | fixed in `0fcde8b` (`wasDryRun`, status 409) |
| R-3 | low | readability | `ai/alert_autonomy.py`, `ai/host_claim.py` | The busy refusal and the claim's target lived apart | fixed in `ac53848` |
| R-4 | low | readability | `tasks/host_lock.py`, `notifications/service.py` | Docstrings missed AI claims and refusals before start | fixed in `6b146af`, `e5aa0b0` |
| R-5 | low | readability | `CHANGELOG.md`, `rollback.test.ts`, `docs/ui/assistant.md` | Duration change described as rollback-only; its tests away from `lib/overview.ts`; an approved command's refusal worded loosely | fixed in `0fcde8b` |
| R-6 | low | readability | tests | An unused import and a fixture docstring | fixed in `0fcde8b` |
| R-7 | low | readability | `actions/snapshot_readiness.py` | `try`/`except`/`pass` (bandit B110) | fixed in `d56782d` |
| R-8 | low | readability | group runs | Run-level stats stored on every member | deferred, PR-48 |
| R-9 | low | readability | three AI call sites | Each wraps `claim_or_wait` with its own lock handling | deferred, PR-50 |

## Counts

| Severity | Found | Fixed | Deferred | Rejected |
|---|---|---|---|---|
| critical | 0 | 0 | 0 | 0 |
| high | 0 | 0 | 0 | 0 |
| medium | 6 | 6 | 0 | 0 |
| low | 17 | 11 | 6 | 0 |

## Before and after

| | Base `e9f2344` | Head |
|---|---|---|
| Backend tests (local) | 5,364 passed, 2 failed | 5,474 passed, 5 skipped, 2 failed |
| Backend coverage (local) | not measured | 78% |
| ruff, ruff format, bandit (baseline) | clean | clean |
| tsc, ESLint, Vitest | clean, 10 warnings, 53 passed | clean, 10 warnings, 53 passed |
| Playwright (local stack, static export) | | run-log, run-rerun, run-rollback-confirm, run-schedule: 18 of 18 |
| Private pack | | validate_pack and ansible-lint clean; Nextcloud e2e 23 of 23 |

The two local backend failures were there before the stage:
`test_agent_sdk_env.py::TestStateDir::test_it_does_not_raise_on_a_permission_error`
(running as root) and
`test_cron_walk.py::test_every_offered_name_is_one_the_validator_takes`.
CI is the reference. The suite ran on a new database, so migrations 0069
to 0071 were applied from scratch; 0071 was also taken up, down and up.

## Behaviours

- **Rerun of failed hosts (C-017): verified by tests** for the subset,
  group order, hosts that left, a `supports_host: false` refusal, preview
  and metrics inheritance; Playwright for the dialog.
- **Schedule from a run (C-018): verified** by Playwright (prefill,
  preview, report-only, subset and conflict) and the schedule API tests.
- **Notifications (C-013): verified by tests**, including dedupe and a
  renewed certificate. No mail catcher was run.
- **set_stats results (S-013): verified** by tests and one real
  ansible-runner run.
- **AI host claims (C-021): verified by tests** for claim, wait, refusal,
  release on every path, out-of-scope hosts and the sweep.
- **Readiness and run-level pre-check (C-070, C-071): verified by tests**
  with fakes.

## Not verified

- No run against a real hypervisor or host: there is no route to
  lin-manager, lin-manager-2 or the test hosts from this environment.
  C-021 (a sync waiting on an assistant command), C-071 (one pre-check for
  a group fan-out) and C-014 (quiesce around a snapshot) want one run on
  tester, tester2 or test.
- C-015's GitLab and apt e2e scripts need Docker, which is not available
  here.
- No mail catcher check for C-013.

Lab checks afterwards (2026-12-12, lin-manager-2): the three private
pack e2e scripts pass (gitlab-upgrade 41/41, apt-cache-client 17/17,
apt-repo-keys 13/13); the branch image applies 0069 to 0071 on a fresh
database, down to 0068 and up again; C-021 passed on tester2 with the real
claim code standing in for a model's command. C-071 and C-014 still wait
for a Proxmox token on that machine.

## Verdict

**Pass.** No critical or high finding is open. Deferred: PR-45 to PR-50.

## Stage report

| Item | Status | Commits |
|---|---|---|
| C-017 Rerun the failed hosts | review | `0032f4c`, `0393a2a`, `6b146af` |
| C-018 Save a run as a schedule | done | `ec5cab3`, `0fcde8b` |
| C-013 Sync, drift and certificate notifications | done | `422c2f5`, `e5aa0b0` |
| S-013 Per-host structured results | review | `83cbe04`, `0393a2a`, `0fcde8b` |
| C-014 Quiesce hooks | review (built before the stage) | |
| C-015 Quiesce playbooks (private pack) | review (built before the stage) | |
| C-021 AI commands in the host queue | review | `56fc6d6`, `ac53848`, `0393a2a` |
| C-070 Readiness: not checked is not blocked | done | `5c78963`, `3440e30`, `d56782d` |
| C-071 Run-level snapshot pre-check | review | `5c78963` |
| C-072 Stage 5 tidy-up | done | `662ad9b`, `ac53848`, `0fcde8b` |

Exit criteria:

- [x] Backend: pytest green apart from the two failures that were already
  there; ruff, ruff format and bandit (with the baseline) clean.
- [x] Frontend: tsc clean; ESLint 0 errors and 10 warnings, as before;
  Vitest 53 passed.
- [x] `docs/` and `CHANGELOG.md` updated (rerun, schedule from a run,
  notifications, results, AI claims, readiness). No `BUGS.md` entry was
  fixed here.
- [x] `roadmap.yaml` and `PROGRESS.md` up to date.
- [ ] Behaviours on a real host: not done, see above.
