# Proposals

Work that is on neither roadmap. Nothing here is scheduled until Dennis
accepts it; an accepted proposal becomes a normal item marked
`source: proposed`. Status is one of open, accepted, rejected, deferred.
Proposals about the Enterprise repository (PR-08 to PR-10) are in its
`planning/PROPOSALS.md`. Ranked across both files: PR-01, PR-02, PR-03,
PR-08, PR-09, PR-07, PR-06, PR-04, PR-10, PR-05. PR-12 to PR-17 came
later and are unranked.

| ID | Title | Raised by | When | From | Status |
|---|---|---|---|---|---|
| PR-01 | Audit rows for firewall rule changes | Claude | 2026-11-14 | planning | accepted 2026-11-14, now C-047 |
| PR-02 | Finish the rename under the hood, with fallbacks | Claude | 2026-11-14 | planning | accepted (D-02), now C-048 to C-051 |
| PR-03 | Test the upgrade from 1.1.0 in packaging-smoke | Claude | 2026-11-14 | planning | accepted 2026-11-14, now C-052 |
| PR-04 | Bind stored secrets to their row | Claude | 2026-11-14 | planning | accepted 2026-11-14, now C-060 |
| PR-05 | Bring CLAUDE.md up to date | Claude | 2026-11-14 | planning | accepted 2026-11-14, now C-051 |
| PR-06 | A unit-test harness for the frontend | Claude | 2026-11-14 | planning | accepted 2026-11-14, now C-061 |
| PR-07 | Measure coverage in CI and record a load-test baseline | Claude | 2026-11-14 | planning | accepted 2026-11-14, now C-062, C-063 |
| PR-12 | Protected hosts: refuse actions and hold the assistant to reads | Claude | 2026-11-14 | C-016 spec | accepted 2026-11-16 (D-28), folded into C-016 |
| PR-13 | k8s-upgrade: default the etcd backup off the node's own disk | Claude | 2026-11-14 | C-027 spec | accepted 2026-11-16, to be scheduled |
| PR-14 | Jump host support for managed hosts, as its own item | Claude | 2026-11-14 | C-057 spec | deferred 2026-11-16, until a user needs it |
| PR-15 | kennel: its own UI, a "last restore test" badge, a built-in restore-test action, OpenTofu blueprints | Claude | 2026-11-14 | C-028 specs | deferred 2026-11-16, with kennel |
| PR-16 | Split the GitOps export out of C-033 and schedule it | Claude | 2026-11-14 | C-033 spec | accepted 2026-11-16, split out of C-033, to be scheduled |
| PR-17 | Build the assistant usage quota half of C-038 now | Claude | 2026-11-14 | C-038 spec | deferred 2026-11-16, to C-038's stage |
| PR-18 | Match `@types/node` to the Node 24 the frontend runs on, then move to Vitest 5 | Claude | 2026-11-15 | C-061 | accepted 2026-11-16, any stage |
| PR-19 | Close the CLA allowlist's name loophole | Claude | 2026-11-15 | stage 0 review | accepted 2026-11-16 (D-49 option b), done in S-011 |
| PR-20 | Backend tests fail when `frontend/out` exists | Claude | 2026-11-15 | stage 0 review | accepted 2026-11-16, to be scheduled |
| PR-21 | Bulk syncs cannot keep up with 300 hosts every 15 minutes | Claude | 2026-11-15 | C-063 baseline | accepted 2026-11-16 for its next step only (rerun, then decide) |

## PR-01 Audit rows for firewall rule changes
- **Why:** BUG-147 in `BUGS.md` (Medium): `backend/app/api/rules.py` has
  no `log_action` call, so creating, editing, deleting or reordering a
  firewall rule leaves no audit row. Every other module audits through
  `RuleAudit` in `backend/app/api/_scoped_rules.py`. C-008 closes the
  same kind of hole for action runs, and S-001 forwards the audit stream,
  so a missing module there is a missing module downstream.
- **Edition and effort:** Community, S.
- **Where:** stage 0, next to C-008.

## PR-02 Finish the rename under the hood, with fallbacks
- **Why:** see D-02. `LABDOG_` prefix (`backend/app/config.py:276`),
  `labdog-backend` distribution (`backend/pyproject.toml`),
  `/var/lib/labdog` (`Dockerfile:73`), `title: 'LabDog'`
  (`website/docusaurus.config.ts:11`), README heading. The board's
  release item asks to check "the upgrade path for an existing LabDog
  install (data, config path, service names)" but lists no rename work.
- **Edition and effort:** Community, L (would be split: config and env,
  paths and packaging, docs and README).
- **Where:** stage 1, before C-001. Only if D-02 is answered A or B.

## PR-03 Test the upgrade from 1.1.0 in packaging-smoke
- **Why:** `packaging/tests/run-smoke.sh` install-tests a clean machine
  only; nothing installs the released 1.1.0 package and upgrades it. The
  first release under a new name is where an upgrade is most likely to
  break, and C-001 would otherwise verify it by hand once.
- **Edition and effort:** Community, M.
- **Where:** stage 1, as part of C-001.

## PR-04 Bind stored secrets to their row
- **Why:** SEC-50 in `BUGS.md` (Low): `context_id` is never passed in
  `backend/app/crypto/encryption.py:21,35`, so a ciphertext copied to
  another row decrypts. S-004 reworks the same call sites; doing both in
  one pass avoids touching 52 files twice.
- **Edition and effort:** Community, M (needs a re-encrypting migration).
- **Where:** stage 5, with S-004.

## PR-05 Bring CLAUDE.md up to date
- **Why:** it is headed "LabDog Development Guide", says "Backend (326
  tests)" where the suite has more than 4,700, and autonomous sessions read
  it first.
- **Edition and effort:** Community, S.
- **Where:** stage 0, or with PR-02.

## PR-06 A unit-test harness for the frontend
- **Why:** `frontend/package.json` has no unit-test script; the only
  frontend tests are Playwright specs that need the full stack. The
  board's refactor item (C-043) notes that each refactor needed a
  throwaway harness for that reason, and stage reviews cannot reproduce a
  frontend bug with a failing test without one.
- **Edition and effort:** Community, M.
- **Where:** stage 0.

## PR-07 Measure coverage in CI and record a load-test baseline
- **Why:** `pytest-cov` is a dev dependency but `backend-test` in
  `.github/workflows/ci.yml` runs plain `pytest`, so coverage is unknown
  between sessions. `dev/loadtest/` exists but its last numbers are in PR
  #270 and it is not run on any schedule. Stage reviews are asked to
  compare performance and coverage with the previous stage and have
  nothing recorded to compare with.
- **Edition and effort:** Community, S for coverage, M for a recorded
  load-test run on lin-manager-2.
- **Where:** stage 0.

## PR-12 to PR-17 Found while writing the specs
- **PR-12:** the board's protected-host item also wants action runs
  refused unless the manifest opts in, and the assistant's SSH tool held
  to read-only commands. C-016 stops at config writes. Community, M.
- **PR-13:** `etcd_backup_dir` in the public pack's `k8s-upgrade`
  manifest defaults to the node's own disk, so a lost node loses its
  backup. Pack-only, S. Independent of C-027.
- **PR-14:** unbork cannot reach a host through a jump host. C-057 adds
  it for the kennel sandbox; it is useful without kennel. Community, M.
- **PR-15:** four things on the board's kennel notes have no item.
- **PR-16:** `backend/app/gitops/serializer.py` already serialises every
  module; a loader and a route are missing. Much smaller than C-033's L.
- **PR-17:** the quota half of C-038 is fully designed on the board; the
  per-session allowance is not.

## PR-18 Match @types/node to Node 24, then Vitest 5
- **Why:** CI and the image run the frontend build on Node 24, but
  `frontend/package.json` pins `@types/node` to `^20`. Vitest 5 declares
  `@types/node ^22 || >=24` as an optional peer, so C-061 had to take
  Vitest 4. Bumping `@types/node` to `^24` may surface type errors to fix.
- **Edition and effort:** Community, S.
- **Where:** any stage; no item depends on it.

## PR-19 Close the CLA allowlist's name loophole
- **Finding (stage 0 review, medium):** CLA Assistant Lite checks a
  commit's GitHub login, but falls back to the git author *name* when
  neither the author nor the committer email is linked to an account.
  Anyone can then pass the check by committing as `Claude` or
  `therealscienta`. `Claude` is in the allowlist because most commits on
  `dev` are authored and committed as `Claude <noreply@anthropic.com>`.
- **Options:** (a) have the maintainer's coding sessions commit with a
  committer linked to Dennis's account, then drop `Claude` from the
  allowlist; (b) add a second job, no checkout, that fails a PR from a
  fork when any of its commits has neither a linked author nor a linked
  committer (`GET /pulls/{n}/commits`, `author == null && committer ==
  null`).
- **Recommendation:** (b) now, since it needs nobody to change how they
  commit; (a) later if wanted. Community and playbooks, S. Decision D-49.

## PR-20 Backend tests fail when `frontend/out` exists
- **Finding (stage 0 review, low):** with a built `frontend/out/`,
  `app.main` mounts the SPA catch-all `GET/HEAD /{full_path:path}`, which
  has no `require()`, and four tests in `tests/test_permissions.py` fail.
  CI is unaffected (backend-test never builds the frontend), but a
  developer who ran `npm run build` sees a red suite.
- **Fix:** list the catch-all in the test's `PUBLIC` set, or have the
  test app skip the static mount. Community, S.

## PR-21 Bulk syncs cannot keep up with 300 hosts every 15 minutes
- **Finding (C-063 baseline):** in `S2 300 default` a bulk sync takes
  about 18 s and only 4 run at once (about 800 an hour), against 1,200
  an hour requested. The backlog never cleared: median 209 pending,
  median wait 18 min, and 120 to 136 hosts skipped per tick. The host's
  4 cores were also 92% busy, shared with the fake hosts, so part of this
  is the test machine.
- **Next step:** repeat the run in two-host mode (fake hosts elsewhere)
  and with more sync slots, to tell CPU from slot count, then decide
  whether the default slot count or the per-sync cost should change.
  Community, M.

## PR-22 Ask the run gate outside the host's advisory lock
- **Finding (stage 1 review, medium):** `gate_sync_job` runs inside
  `_claim_or_defer`'s transaction, which holds `pg_advisory_xact_lock`
  for the host. A gate that calls out (a change-management API) holds the
  lock for that call: group actions over many hosts and every
  `release_host_queue` on those hosts wait on it, and the drift sweep
  skips them for the tick.
- **Fix:** ask the gate first, then lock and re-check the host, or commit
  and release the lock around the gate call. Also consider a timeout per
  gate call in `check_run`. Community, S. Status: accepted 2026-11-16 (D-52), scheduled in stage 4 as C-066 (D-55); done in C-066 (2026-12-09).

## PR-23 Make a long run-gate hold cheap
- **Finding (stage 1 review, medium):** each held sync or action run goes
  back through a full Celery task every time it is due (by default every
  minute). A freeze holding 300 hosts for 8 hours is about 144k task runs
  and connections, and held action runs queue on `orchestrator` behind
  long orchestrations. `retry_held` also loads each due row one by one.
- **Fix:** ask the gate in `retry_held` before sending, and push
  `gate_retry_at` forward on a repeated deferral, so a still-held row
  costs no task; load due rows in one query; tell gate authors to return
  a real `retry_at`. Community, S. Status: accepted 2026-11-16 (D-52), scheduled in stage 4 as C-066 (D-55); done in C-066 (2026-12-09).

## PR-24 A deferred schedule asks the gate every tick
- **Finding (stage 1 review, low):** `_gate_schedule` ignores
  `verdict.retry_at`, so a held schedule asks again every 60 s, inside the
  serial walk over schedules. With many due schedules and a slow gate a
  tick can outlast its interval.
- **Fix:** keep the hold on the schedule (or cache it per tick) and skip
  the gate until it passes. Community, S. Status: accepted 2026-11-16 (D-52), scheduled in stage 4 as C-066 (D-55); done in C-066 (2026-12-09).

## PR-25 An action run is gated once, before it waits for a host
- **Finding (stage 1 review, medium):** `gate_action_run` asks when the
  orchestrator picks the run up. A run that then waits behind a busy host
  is not asked again, so a run allowed at 21:55 can start at 22:30 inside
  a freeze that began at 22:00. Syncs are asked when the host is free.
  Documented in `CLAUDE.md` for now.
- **Fix:** also ask in the per-host claim (`action_host`, `action_group`)
  when the run had to wait. Needs care with partial group runs (what a
  refusal means for members already done). Community, M. Status: accepted 2026-11-16 (D-52), scheduled in stage 4 as C-066 (D-55); done in C-066 (2026-12-09).

## PR-26 Bound the firewall rule reorder
- **Finding (stage 1 review, low):** `reorder_rules` loads one rule per
  id, and `RuleReorder.rule_ids` has no upper bound; the new audit row
  carries the whole list. 500 ids is 500 SELECTs and one ~50 KB row.
- **Fix:** one `id.in_(rule_ids)` query and a `max_length` on the list
  (an API change, so it needs a number). Community, S. Status: accepted 2026-11-16 (D-52).

## PR-27 Small tidy-ups from the stage 1 review
- **Finding (stage 1 review, low):** cross-module imports of underscore
  helpers (`host_lock._dispatch_pending_*`,
  `action_orchestrator._resolve_target_host_ids`,
  `audit.subscribers._deliver_committed`); the same registry boilerplate
  in `app/run_gate.py` and `app/audit/subscribers.py`; the
  `_is_trusted_proxy` / `_get_client_ip` aliases kept in `app/main.py`
  for one test; four copies of the contract-version test.
- **Fix:** make the shared helpers public, share one small hook-registry
  helper, point the test at `app.client_ip`, keep one exact
  `PLUGIN_API` test. Community, S. Status: accepted 2026-11-16 (D-52).

## PR-28 Audit host create, edit and delete
- **Finding (stage 1 live check):** `POST /api/hosts` (and the host edit
  and delete routes) write no audit row; only `trust_host_key` does.
  Groups, users and SSH keys are audited. An audit subscriber therefore
  never hears about a new host, which is the stage 1 goal ("every change
  ... leaves an audit row") left short on the most basic object.
- **Fix:** `log_action` create/update/delete on `host`, with the
  connection fields in before/after and no secrets. Community, S.
  Status: accepted 2026-11-16 (D-52), scheduled in stage 4 as C-065 (D-55); done in C-065 (2026-12-09).

## PR-29 Log a successful plugin load in the Celery processes
- **Finding (stage 1 live check):** core's "plugin ... loaded" line shows
  only in the API log. In the worker parent and beat, extensions load from
  Celery's `import_modules` signal, before logging is configured, so the
  INFO line is dropped (failures, at ERROR, do show).
- **Fix:** log the loaded plugins again at `worker_ready` / `beat_init`
  from `loaded_plugins`, or configure logging before the signal. Community,
  S. Status: accepted 2026-11-16 (D-52).

## PR-30 Clear pending_reason when a run starts
- **Finding (stage 1 live check):** a sync or action run that waited
  (host busy, or held by a gate) keeps its `pending_reason` after it ran
  and finished, so a finished row still says "test hold".
- **Fix:** clear it on claim, or show it only while `pending`. Community,
  S. Status: accepted 2026-11-16 (D-52).

## PR-31 Run the Claude Code install off the event loop
- **Finding (stage 2 review):** `build_runner` → `ensure_installed` is
  synchronous and runs inside async sessions and AI verify steps. Since
  the review it never waits on another download and fails fast after a
  recent failure, but the one session that does download blocks its event
  loop (a group verify's other members) for the download.
- **Fix:** `await asyncio.to_thread(...)`, or install before the loop
  starts. Community, S. Status: accepted 2026-12-12 (D-59); done in stage 7 as C-079.

## PR-32 Keep AI snapshot pruning when the assistant is off
- **Finding (stage 2 review):** with `[assistant] enabled = false` beat
  deletes `prune-ai-snapshots`, so Proxmox snapshots the assistant took
  before it was turned off are never pruned.
- **Fix:** move the pruning task to a base task module (the tables stay
  anyway). Community, S. Status: accepted 2026-12-12 (D-59); done in stage 7 as C-079.

## PR-33 Small tidy-ups from the stage 2 review
- `AI_ENTRY_NAMES` in `beat_registry.py` copies four entry names by hand
  and its test is true by construction; export each module's name and
  build the list from them.
- One helper for the program path (`runner._program_path`,
  `claude_cli.program_path`, two inline `binary_path()` checks).
- Names: `SUBSCRIPTION_BACKED_TYPES` / `uses_subscription()` now also mean
  "needs the Claude Code program"; `_ensure_program` raises
  `AIDisabledError` for a missing program.
- `claude_code.status()` runs once per provider row of a list; compute it
  once per request. `send_task` publishes synchronously in async handlers;
  move it to the threadpool.
- `AIProviderRuntime.state` repeats `claude_code.State` as its own
  `Literal`; reuse it.
- Dockerfile: copy and run `claude_code_pin.py` in a later layer so an
  edit to it does not reinstall every Python dependency.
- A shared docs base URL constant in the frontend.
Community, S. Status: accepted 2026-12-12 (D-59), not scheduled.

## PR-34 A package rebuild without --clean ships stale backend code
Found in stage 3 (C-052). `packaging/build.sh` without `--clean` reused
`packaging/staging/`, and the `.deb` it built carried the previous
`backend/app/config.py` although the working tree had changed: the venv
step, which also copies the backend source, is skipped once its output
exists. CI always builds in a fresh checkout, so releases are not
affected; a developer testing a change locally is. Copy the backend
source in a target of its own that always runs, or have `build.sh`
clear `staging/usr/lib/unbork/backend` every time. Community, S.
Status: accepted 2026-12-12 (D-59); done in stage 7 as C-079.

## PR-35 Bound the live snapshot checks for large groups
Found in the stage 4 review (performance). `GET
/api/actions/snapshot-readiness` (`blocked_schedules`) makes one live
hypervisor check per target host in the request, one after another: three
destructive schedules on a 150-host group take tens of seconds, and with
the Proxmox node down every check runs to its 10 s timeout. The group
pre-check (`action_group._refuse_unsnapshottable`) and `_snapshot_member`
gather every member with no limit, about 600 HTTPS calls at once for 200
members, and the free-space checks judge each member alone although
members share storage (20 VMs of 16 GB pass on 100 GB free, then fill it).
Put a semaphore and an overall deadline on both, read node storage once per
node, pass the capabilities into `create()` instead of asking twice, total
memory per storage before allowing memory snapshots, and serve the
readiness list from a short cache or a task. `_resolve_members` runs three
times per destructive group run; resolve once with a joined query.
Community, M. Status: accepted 2026-12-09 (D-57), scheduled in stage 5 as C-068.

## PR-36 Make the run gate retry task safe under a slow gate
Found in the stage 4 review (performance). `run_gate_retry` clears
`gate_retry_at` on every due row and commits, then asks the gate row by
row. With 300 held fleet syncs and a gate that times out (10 s each), the
task passes its soft time limit partway, and the rows it did not reach are
left `pending` with no hold, so nothing asks again until another op ends
on their host. Claim a bounded batch per tick (`FOR UPDATE SKIP LOCKED`),
clear each hold only after that row's verdict or re-hold what was not
reached in a `finally`, and ask concurrently under a semaphore. Also: the
scheduler runs the protection check before the cheap gate-hold check on
every tick, and the reset-password route hashes on the event loop (move
both hashes to a thread, as `forgot_password` does). Community, S.
Status: accepted 2026-12-09 (D-57), scheduled in stage 5 as C-068.

## PR-37 One place for the rollback decision and its record
Found in the stage 4 review (readability). The per-host and group
executors each turn `rollback_policy` into a decision with the same
string compares (`source == "quiesced"`, `mode.value == "confirm"`) and the
same log sentence, and each builds and records what a rollback discarded.
Add `rollback_policy.decide(...)` returning the automatic flag, the log
lines and the state, make `source` a `Literal`, and move build, log and
record into one helper. Related: `ctx.unquiesce_done = True` also means
"keep closed" (add `keep_closed`); `action_rollback.py` reaches about a
dozen private helpers of `action_host` and hand-copies the attributes
`_spec_from` reads in `_GoneAction` (let `_spec_from` take `action=None`);
`_rollback_all` and `_rollback_member` default `action_run_id=0` (make it
required); the snapshot provider protocol and the Proxmox implementation
disagree on `name_prefix` and `lock_wait_seconds` defaults. Community, M.
Status: accepted 2026-12-09 (D-57), scheduled in stage 5 as C-069.

## PR-38 Small tidy-ups from the stage 4 review
- Dead code: `_mark_out_of_sync` (`workflows/steps/rollback.py`),
  `_disk_storages` (`ai/remediation.py`), `ROLLBACK_STATES`, `CONFIRMED`;
  `SnapshotHandle.created_at` is never set (set it in `create`, or drop
  the branch that reads it).
- Literals for rollback states in `host_lock.py` and `action_group.py`;
  `_rollback(trigger)` as a `Literal`.
- Two `_GB` constants; `api/hosts.py::_stored_rollback_mode` overlaps
  `rollback_policy.stored_mode`; three more copies of the `/dev/shm` key
  tempfile next to `action_host._key_tempfile`; `gate_action_run` builds
  `RunRequest` inline beside `_run_request`; a third duration formatter in
  `components/rollback.tsx`.
- Provider-neutral wording: "host has no Proxmox VM mapping" in both
  executors (four tests grep it), "remediation:" log prefix inside the
  Proxmox provider, `_snapshot_all`'s stale docstring and unused
  `master_key`.
- Comments that say `stateful`, `rollback_mode` and `protected` are read
  only through their helpers, which several callers bypass.
- The lift-protection permission is chosen in `api/hosts.py` and again in
  `edit-host.tsx`; point each at the other.
- Five new test files import fixtures from `tests/test_action_host.py`;
  move them to a shared module.
- `classifyResetError` lives in the page; move it to `lib/auth-errors.ts`
  so it can be unit-tested.
- Pin `fastapi-users<16`: `UserManager.forgot_password` copies its token
  payload.
Community, S. Status: accepted 2026-12-09 (D-57), scheduled in stage 5 as C-069.

## PR-39 Ask the run gate before an assistant session's rollback
Found in the stage 5 review (correctness, medium). C-067 asks the run gate
when a person confirms a kept action rollback. `POST
/api/ai/sessions/{id}/rollback` (`roll_back_session`, `app/ai/remediation.py`
`check_rollback` / `prepare_rollback`) also reverts a whole VM on a person's
request and asks neither the run gate nor host protection, so a change
freeze an Enterprise gate enforces does not stop it. Ask `check_run(kind
"rollback", ai_session_id=...)` and refuse on a protected host there too,
answering 409 like `confirm_rollback`; until then the plugin contract says
only kept action rollbacks are asked. Community, S. Status: accepted 2026-12-10, built in stage 5 (C-067).

## PR-40 Readiness list: unchecked is not blocked, and compute it off the request
Found in the stage 5 review (performance, medium). `blocked_schedules`
reports a host the check did not reach by `LIST_DEADLINE` as refused, and
the order is the same each time, so on a fleet of several hundred guests
the same tail is never checked (the review stopped caching such answers).
Return "not checked" separately so the API and CLI can say unknown; compute
the list in a periodic task (the spec allowed "a short cache or a task") or
coalesce concurrent misses; load schedule targets in two queries instead of
one per schedule. Community, M. Status: accepted 2026-12-10, for stage 6. Built in stage 6 as C-070.

## PR-41 Run-level snapshot pre-check for per-host fan-out
Found in the stage 5 review (performance, low). C-068's shared storage
reads and per-storage memory totals (`check_many`, `allot_memory`) cover
group dispatch (`supports_host: false`) only. A group target of an ordinary
per-host action checks each member in its own task: twenty 16 GB guests on
100 GB free can still all take memory snapshots. Pre-check the run's hosts
once in the orchestrator before fanning out and hand each child its
capabilities. Community, M. Status: accepted 2026-12-10, for stage 6. Built in stage 6 as C-071.

## PR-42 Index the held-row claim
Found in the stage 5 review (performance, low). The retry task's claim
(`ORDER BY gate_retry_at, id ... FOR UPDATE SKIP LOCKED`) scans `sync_jobs`
and `action_runs`, which only grow; it runs every minute while a gate is
installed. Add partial indexes `(gate_retry_at, id) WHERE gate_retry_at IS
NOT NULL` on both, in an additive migration. Community, S. Status: accepted
2026-12-10, built in stage 5 (C-068, migration 0068).

## PR-43 Group pre-check deadline for very large groups
Found in the stage 5 review (correctness, low). `GROUP_DEADLINE` is a fixed
90 s; with `unsnapshottable_host = refuse` and a slow but working
hypervisor (about 3 s a call), members of a 200-guest group not reached in
time are refused although nothing is wrong with them. Scale the deadline
with the group size, or document it with the `refuse` setting. Community,
S. Status: accepted 2026-12-10 as documentation only (docs/ui/actions.md), stage 5.

## PR-44 Test and executor tidy-ups left from stage 5
Found in the stage 5 review (readability, low) and left from C-069:
- `tests/test_rollback_record.py` still imports helpers from
  `tests/test_action_group.py`; move them into `tests/action_fixtures.py`.
- `action_rollback` calls a dozen of `action_host`'s private helpers; give
  them a small public surface.
- `rollback.tsx` keeps its own duration format; the shared formatter
  prints a different string, so moving to it changes what the run page
  shows.
Community, S. Status: accepted 2026-12-10, for stage 6. Built in stage 6 as C-072.

## PR-45 Keep a run's set_stats data from the event stream
Found in the stage 6 review (performance, low). The S-013 results are read
back from the runner's stored events after the play ends, which walks every
event of a long run once more. Capture `artifact_data` in `_on_event` as the
events arrive and drop the second pass. Community, S. Status: accepted 2026-12-12 (D-59), not scheduled.

## PR-46 Run-level pre-check: one window, and how fresh it is
Found in the stage 6 review (performance, low). C-071 checks every member
before the first batch and keeps the answers for the run's deadline, so a
host in a late batch of a long rolling run is judged on an answer that may
be an hour old. Either check only the first window ahead and the rest as
their batch comes up, or let the per-host check redo hosts whose answer is
older than a set age. Community, S. Status: accepted 2026-12-12 (D-59); done in stage 7 as C-078.

## PR-47 Queue position for a waiting AI command
Found in the stage 6 review (performance, low). A mutating AI command that
meets a busy host looks again every 3 s for up to two minutes, while a sync
or action run joins the FIFO queue. The command can lose its turn to work
queued after it. Give it a queue position (a `pending` claim the release
wakes) instead of polling. Community, M. Status: accepted 2026-12-12 (D-59), not scheduled.

## PR-48 Group runs: stats once, not per member
Found in the stage 6 review (readability, low). A group-dispatch run stores
the playbook's run-level `set_stats` data on every member's row, so a
group of 40 holds 40 copies. Store run-level data on the run and keep only
per-host data on the members. Changes what the API returns for group runs.
Community, S. Status: accepted 2026-12-12 (D-59); done in stage 7 as C-078.

## PR-49 Assistant rollbacks: the same busy check for one host and many
Found in the stage 6 review (correctness, low; there before stage 6).
`check_host_busy` looks at a running `AIRollback` only while the assistant
is enabled (so a row left behind cannot hold a host forever once it is
off), but `check_hosts_busy`, used for group runs, looks at it always. The
new `AIHostClaim` check is gated the same way in both. Gate the rollback
check in `check_hosts_busy` too, with a test for each. Not changed in
stage 6 because it changes when group runs wait. Community, S. Status: accepted 2026-12-12 (D-59); done in stage 7 as C-078.

## PR-50 A shared wait loop for host claims
Found in the stage 6 review (readability, low). The assistant loop, the
SDK runner and approved commands each wrap `claim_or_wait` with their own
lock handling. One helper taking a lock factory would keep the three in
step. Community, S. Status: accepted 2026-12-12 (D-59), not scheduled; with PR-47.

## PR-51 A server-side summary for the Overview
Found in the stage 7 review (performance, high; C-077 scope). C-077
asked for an endpoint that counts and buckets runs for the Overview's
tiles and chart. Stage 7 built the paged run stream and dropped
transcripts from every list (the Overview's payload went from 1665 KiB to
884 KiB in a local measurement), but the Overview still fetches up to
500 jobs and 500 runs every 30 s in the 7-day view and counts them in the
browser. Add `GET /api/activity/summary?hours=` with the counts and time
buckets done by GROUP BY, and have the Overview read it. Community, M.
Status: open.

## PR-52 Remove the unbound-secret fallback
Found in the stage 7 review (security, low). C-060 binds every stored
secret to its row, and keeps `ALLOW_UNBOUND_FALLBACK = True` so blobs
written before 0073 still read. While it is on, someone with write access
to the database and an old backup can still copy an unbound blob into
another row. Remove the fallback in the release C-060's open question
settles, and before that log at startup how many unbound blobs remain.
Community, S. Status: open.

## PR-53 Run stream facets on interval refetches
Found in the stage 7 review (performance, medium). The run stream's kind
and status counts now take one GROUP BY per table, but every 30 s poll
still counts the whole of both tables, which grows with run retention
rather than page size. Skip the counts on interval refetches (only fetch
them when the filters change), or bound them by a time window; consider
keyset paging past the 10,000-row offset cap at the same time.
Community, S. Status: open.

## Other work Dennis asked to add

Added 2026-11-14. These are normal items with `source: user`; they get
scores, a stage and specs in Phases 4 and 5.

- **C-044 Keep the VM's memory in the rollback snapshot.** Dennis's goal:
  a rollback restores the running machine, memory included.
  `ProxmoxClient.create_snapshot` (`backend/app/proxmox/client.py:229`)
  sends only `snapname` and `description`, so today's snapshots hold
  disks only and a rollback leaves the VM as if it had lost power.
  Proxmox takes a `vmstate` flag on that same call. Community, M, class B.
  Fits stage 2, after S-003.
- **C-045 PBS restore points through kennel.** Parked with C-028 by decision D-19. Original wording: take a backup
  before a destructive run and restore from it on failure, for hosts or
  storage where a snapshot is not possible, and keep restore points
  beyond the run. Not specified until kennel is decided.
- **Coupling with kennel (Dennis, 2026-11-14).** C-044, C-045 and S-003
  are to be designed together with the possible intermediate VM service
  called kennel (C-028, the board's "Companion VM layer"), which would
  own Proxmox communication and VM state for automatic backup restore
  tests and Kubernetes surge nodes during upgrades. Kennel is future
  work; how far it can be taken is being explored separately. Until that
  comes back: S-003's interface must be one kennel could sit behind, and
  C-045 is not specified, because restoring from backups may belong in
  kennel instead of unbork.
- **Future kennel use cases (Dennis, 2026-11-14: note them, decide
  later).** Parked ideas, not items: Kubernetes autoscaling on Proxmox (a
  Cluster Autoscaler external gRPC provider), CI runners, preview
  environments, multi-VM disaster-recovery drills, forensic copies,
  Proxmox node maintenance, and pack tests on real VMs. Listed under
  "Future use cases" in https://claude.ai/artifact/MJo5wKpzFdKspSeMNDrL3S
- A third item from the same message is Enterprise and is recorded in
  that repository.
- **C-073 and C-074 MCP server (Dennis, 2026-12-12).** An MCP server so
  Claude and other agents can check hosts, read run results, start
  updates and roll back, through the same API, permissions, run gate,
  per-host queue and audit log as a person. Read-only tools first. Logged
  as D-60 and scheduled in stage 8, after C-030 (API tokens).
- **C-075 and C-076 side rails (Dennis, 2026-12-13).** The Operations
  pane takes up too much space; check the spacing of every rail, and
  maybe let users adjust them. Logged as D-61 and scheduled in stage 7:
  C-075 settles the widths, C-076 adds resize, collapse and a stored
  layout per user.
- **C-077 faster Runs and Overview summary (Dennis, 2026-12-13).** Both
  load slowly; investigate, and page Runs (50 by default). Logged under
  D-61 and scheduled in stage 7.
