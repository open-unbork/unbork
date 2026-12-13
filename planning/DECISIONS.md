# Decisions

Open questions first, then the log of decisions made. Each open question
lists its options, a recommendation and the items it blocks. An item that
depends on an open decision is not scheduled until the decision is logged
below. Questions about Enterprise items (D-05, D-06, D-08 to D-12, D-15,
D-16) are in the Enterprise repository's `planning/DECISIONS.md`.

## Open

Raised while the item specs were written (2026-11-14). Unless a question
says "Blocks", the spec states an assumption and the item can run on it;
Dennis confirms or corrects it at the stage review. Stage numbers in the
log below that differ from `roadmap.yaml` predate the final staging;
`roadmap.yaml` wins.

### D-25 What the CLA check still needs from Dennis
Item: S-011, its fork test only (near the end of the item). A second
GitHub account that is not on the allowlist, to prove the check on a pull
request from a fork. Everything else is settled: see D-48 in the log.

### D-49 How to close the CLA allowlist's name loophole (contact address still open)
Parked: Dennis put all CCLA work on hold on 2026-11-16.
Item: S-011. The CCLA README tells a company to send the CCLA "to the
maintainer" and has no address. Which contact address should it give
(the same question as D-31's source-offer address)? The loophole half was
answered 2026-11-16 (see the Log).

### D-31 Source offer wording and contact address
Parked with the CCLA work (2026-11-16), since it needs the same address.
Blocks: finishing S-010. Dennis supplies the address and signs off the
text.

### D-36 kennel shape
Parked with kennel (D-45). The questions to settle before it is taken up
again: where kennel's responsibility ends and other services begin (for
example Kubernetes autoscalers), whether to specialise in Proxmox,
whether it ships from this repository or its own (revisits D-22), whether
surge nodes are in its first scope, the stack, and the sandbox network
(formerly D-24). Dennis confirmed the hold on 2026-11-15 and asked for
the findings to be kept. They are in three places: the evaluation at
https://claude.ai/artifact/5LMKqifR89FUAqhCDiYbTb, the Proxmox strategy
document at https://claude.ai/artifact/Ts94GFSUAKVx7BfHDeWAMC, and a
summary in the project's shared files (`kennel/kennel-status.md`).

## Assumptions made without asking

- A-01. "Harden the webhook" (C-022) is taken from the board text as
  written; the spec will quote it and add nothing.
- A-02. C-015 is planned although its code is in the private pack
  repository, because the board item names those two actions.
- A-03. Board P3 items stay parked, except C-029, C-030 and C-037, which
  were raised to P2. The ranking table says why for each.
- A-04. Stage runs test on local Docker on lin-manager-2, and on hosts
  named "test" when a real host is needed. The live instance on
  lin-manager is semi-production and other hosts must never break.
- A-05. (Stage 2, C-026) The Alertmanager poller moves from
  `app.tasks.ai_alerts` to `app.tasks.alert_poll`, keeping an alias task
  under the old name, so alerts are still polled without the assistant.
  The spec did not name the poller.
- A-06. (Stage 2, C-026) The `ai.*` setting definitions stay in the
  settings registry and are filtered where they are served, rather than
  moved into an assistant-only module.
- A-07. (Stage 2, S-010) Until D-31 is answered, SOURCE-OFFER.md names
  the GitHub issue tracker as the channel for source requests.
- A-08. (Stage 2, S-010) The .deb, .rpm and tarball notices list Python
  and npm components only: those packages carry no Debian packages of
  their own. An entry in `packaging/licence-overrides.toml` corrects
  metadata and cannot accept an incompatible licence.
- A-09. (Stage 4, C-004) The confirm and decline routes are
  `/api/actions/runs/{id}/host-runs/{host_run_id}/rollback`, not the
  spec's `/hosts/{host_run_id}/rollback`: `/runs/{id}/hosts/{host_id}`
  already exists and means a host id.
- A-10. (Stage 4, C-005) The snapshot pre-check refused by default
  (`actions.unsnapshottable_host=refuse`), as the stage file said, with
  `warn` as the opt-out and a readiness command for the upgrade. Dennis
  chose `warn` as the default for the first release (D-57).
- A-11. (Stage 4, C-005) The free-space floor is a fixed number of GB per
  storage (`workflow.snapshot_min_free_gb`, default 2), and the stateful
  flag does not change the pre-check: a stateful host with snapshots off
  still runs.
- A-12. (Stage 4, C-044) Memory snapshots are one instance setting, off
  by default, with no per-pack or per-schedule switch; when memory cannot
  be included the run takes a disk-only snapshot and says so; AI session
  snapshots stay disk-only. Dennis: one setting is fine for now (D-57).
- A-13. (Stage 4, C-007) The rollback modes read "Automatic", "Ask first"
  and "Never" in the UI, and the edit dialog's empty choice is "Default
  (X)" naming what the host gets. BUG-178 and BUG-179, found in the
  PR #282 review, are filed as Medium; BUG-177 as High.
- A-14. (Stage 4, C-016) Lifting protection asks for `settings.manage`
  globally: none of the three admin-only permissions is about hosts, and
  the spec's fallback is `settings.manage`. The name stays `protected`. A
  refused job that reaches the worker ends `failed` (no new `JobStatus`).
  `_builtin.drift_check` and `_builtin.collect_state` may run on a
  protected host; `_builtin.sync` and the AI task built-ins may not. A
  group run marks protected members `skipped`; a group of only protected
  hosts is refused with 409, and its schedule is skipped and audited. The
  sync preview still opens on a protected host, with Apply turned off, so
  the "would differ" view has a home. Structured `{code, message}` API
  errors now show their message in the UI instead of "[object Object]".
- A-15. (Stage 4, C-066) PR-22 to PR-25 land as one commit, not four:
  the four share `run_gate_points.py` and their tests, and splitting
  them after the fact risked a commit that does not build. A gate that
  defers without a time is held for as long as the row has waited, at
  least a minute and at most 15 minutes. A host run is "asked again" when
  it carries a `pending_reason` from waiting; a group-dispatched run that
  waited already goes back through its orchestrator, which asks again. A
  deferred schedule is held until the gate's `retry_at` (or a minute) in
  a new column, `scheduled_actions.gate_retry_at` (migration 0066).
- A-16. (Stage 4, C-023) The spec's five assumptions are taken as written:
  the link lasts one hour; the email goes out directly, not through the
  outbox; the "Forgot password?" link is always shown; unconfigured email
  is the only off switch; a reset changes neither role nor deactivation.
  Beyond the spec: the token is built in the background task as well as
  the send, because the parent hashes the password hash on the request
  path and that costs a known address tens of milliseconds an unknown one
  does not. The token rides in the link's fragment, not its query
  string (stage 4 review): the query string reached uvicorn's access log
  and any proxy's. The reset page also sets `referrer: no-referrer`. A signed-in browser that opens a reset link is
  sent to the overview, as on the other sign-in pages. The three lists of
  public pages in the frontend are now one (`lib/auth-pages.ts`). The end
  to end check ran on a local stack with a mail catcher, not on
  lin-manager-2, which this session cannot reach.
- A-17. (Stage 5, S-006) The spec's three assumptions are taken as
  written: an extension page lives at `/ext?page=<key>`, panels are
  sections at the foot of the Overview tab (no new tabs), and
  `PLUGIN_API` is not bumped. Beyond the spec: the seam's types moved to
  `lib/extension-types.ts` (re-exported by `lib/extensions.ts`), because a
  replacement module written for an older Community lacks the new types
  as well as the new lists, and the helper must still name them; checked
  with the stage 4 copy of `extensions.ts`. The shell reads `?page=` in a
  Suspense-wrapped child, as the static export requires.
- A-18. (Stage 5, C-068) Numbers and limits picked without asking: eight
  hypervisor checks (and eight snapshots) at once per group run or
  readiness list; 90 s for a group's whole pre-check, 30 s for the
  readiness list, a minute's cache for the readiness API. "Totalled per
  storage" is applied to memory snapshots, whose size is known (the
  guest's memory): the members past what a storage holds get disk-only
  snapshots, with the reason in the log. The disk free-space floor stays
  one floor per storage, since a disk snapshot's size is not known in
  advance. Snapshot creation has the semaphore but no overall deadline: a
  snapshot cancelled halfway would be left on the VM unrecorded. The gate
  retry task claims 50 rows at a time with a five-minute lease, asks
  eight at once and stops claiming after 45 s.
- A-19. (Stage 6, C-017) A rerun of failed hosts takes only hosts whose
  last status was `failed`: cancelled and skipped hosts stay out, and a
  host that left the group since is not run (the run says so). A `supports_host: false` action refuses a subset rerun
  (409), since it runs once for the whole group.
- A-20. (Stage 6, C-013) A sync the protection check refuses before it
  starts sends no `sync_failed` notification: nothing ran. Drift notifies
  once per host and module per day (dedupe key with the date), and
  certificate expiry at 30, 7 and 1 days and on the day, from an hourly
  beat task.
- A-21. (Stage 6, S-013) `set_stats` results are capped at 64 KiB per host
  and are not added to the run-end hook's payload (the spec's fallback):
  listeners read them from the rows, so `PLUGIN_API` stays 1.9.
- A-22. (Stage 6, C-021) The spec's three assumptions are taken as
  written: one claim per command, not per session; every mutating AI
  command claims (full-auto chat and approved commands too, not only
  unattended remediation); a two-minute wait, then the refusal. The SDK
  runner waits between looks outside `_db_lock`. The sweep releases a
  claim after 15 minutes once its session ended or its tool call
  finished, and after an hour regardless.
- A-23. (Stage 6, C-070) "Compute off the request" is done by coalescing
  concurrent misses, not a periodic task; the command exits 2 when only
  unchecked hosts are left. (C-071) The run-level pre-check answers live
  in Redis for the run's deadline; a host re-sent after they expired, or
  any failure, falls back to the host's own check.

## Log

| Date | Decision | By |
|---|---|---|
| 2026-12-13 | D-61: Side rail spacing goes on the roadmap in stage 7, as two Community items: C-075 measures every side column (the Operations pane first, fixed at 208 px today) and settles tighter widths as named constants; C-076 then lets each user resize and collapse the rails, remembered per user in the browser, with a Reset layout. C-077 (also stage 7) measures why Operations → Runs and the Overview summary load slowly and fixes it, with Runs paged at 50 rows by default. | Dennis, in the project chat |
| 2026-12-12 | D-60: An MCP server for agents goes on the roadmap as a Community item in stage 8, after C-030 (API tokens, stage 7): C-073 ships read-only tools first, C-074 adds starting runs, syncs and kept-rollback decisions. Every tool calls the existing API with the caller's token, so permissions and scope (and Enterprise RBAC), protected hosts, the run gate, the per-host queue and the audit log apply unchanged; audit rows mark changes made through MCP for the SIEM export. Off by default, and writes need a second setting. A run an agent starts, destructive or not, does not wait for a person's approval in unbork. | Dennis, in the project chat |
| 2026-12-09 | D-57: Stage 4 review answers. D-56: option (b) now, a confirmed rollback is refused on a protected host (built in stage 4); option (a), asking the run gate, is C-067 in stage 5, before maintenance windows. Revises D-26: `actions.unsnapshottable_host` defaults to `warn`, so an upgrade changes nothing for hosts that cannot be snapshotted until `refuse` is set (A-10). Confirmed as assumed: A-12 (memory snapshots are one instance setting, for now), A-13 (BUG-177 High, BUG-178 and BUG-179 Medium), A-14, A-16. PR-35 to PR-38 accepted and scheduled in stage 5 as C-068 and C-069. A per-host "bare metal, never snapshot" flag is left to a later stage. | Dennis, in the stage 4 thread |
| 2026-12-10 | D-58: Stage 5 review proposals. PR-39 (the assistant's Roll back asks the run gate and is refused on a protected host) and PR-42 (partial indexes for the held-row claim, migration 0068) built in stage 5. PR-43 documented only (the fixed 90 s group pre-check deadline under `refuse`). PR-40, PR-41 and PR-44 accepted for stage 6. | Dennis, in the stage 5 thread |
| 2026-12-12 | D-59: Stage 6 review proposals and the open stage 2 ones. Accepted for stage 7: PR-46 (redo a late batch's snapshot check when the run-level answer is old), PR-48 (group runs store run-level results once; S-013 is unreleased, so the API shape can still change), PR-49 (`check_hosts_busy` gates the assistant rollback check like `check_host_busy`), PR-31 (install the Claude Code program off the event loop), PR-32 (prune assistant snapshots with the assistant off), PR-34 (`build.sh` always recopies the backend source). Accepted, not scheduled: PR-45, PR-47, PR-50 (with PR-47), PR-33. | Dennis (decision cards, stage 6 thread) |
| 2026-12-08 | D-55: Stage 4 approved as proposed: S-003, C-065 (PR-28), C-004, C-005, C-044, C-006, C-012, C-007, C-016, C-066 (PR-22 to PR-25), C-023. S-003 goes first so the snapshot tests prove the refactor before the phases change. C-004 and C-016 are effort L (D-27, D-28). No separate SSH hardening action: that stays in the Enterprise item Hardening baselines. | Dennis (decision card) |
| 2026-12-08 | D-54: A quiesced host whose rollback waits for confirmation stays closed until someone confirms or declines; the unquiesce then runs with `rolled_back` or `failed`. Writes made while it waits can never be lost to the rollback (C-004). | Dennis (decision card) |
| 2026-11-22 | D-53: C-014 is built ahead of stage 6 and before C-004, which is not on `dev` yet. It records on the run whether the host was quiesced; the rule that a quiesced run relaxes the `stateful` default to automatic rollback lands with C-004. | Dennis (decision card) |
| 2026-11-16 | D-52: Open proposals taken as recommended. Accepted: PR-13, PR-16 (split out of C-033), PR-18, PR-20, PR-21 (its next step only: rerun the baseline in two-host mode and with more sync slots, then decide), and the stage 1 review's PR-22 to PR-30, bundled as one "run gate follow-ups" item (PR-22 to PR-25, before the first Enterprise gate ships) and one "stage 1 tidy-up" item (PR-26 to PR-30, PR-28 first; PR-26 caps a reorder at 1,000 ids). Deferred: PR-14 (until a user needs it), PR-15 (with kennel), PR-17 (to C-038's stage), Enterprise PR-18 (while D-16 is on hold). PR-12 is in C-016 (D-28). | Dennis (decision card) |
| 2026-11-16 | D-35: Quiesce closes the service to everything but loopback, so verify still works (C-014, C-015). Packs cannot ask for unquiesce before verify. | Dennis (decision card) |
| 2026-11-16 | D-34: A run a gate refuses or defers is accepted, then fails or waits with the reason shown; a gate that raises refuses. No 409 at the API. As built in S-002. | Dennis (decision card) |
| 2026-11-16 | D-33: Every role may create API tokens for itself (`tokens.manage` on viewer, operator and admin); a token acts as its user. No service accounts (C-030). | Dennis (decision card) |
| 2026-11-16 | D-30: Claude Code is installed from the pinned `claude-agent-sdk` wheel, hash-checked against the lock file; labels become "Claude agent" and "Claude single-shot" (S-009, S-008). | Dennis (decision card) |
| 2026-11-16 | D-29: Revises D-02. No fallbacks for the old names: 2.0 uses only the new ones (env prefix, paths, packages, user, metrics, alert labels, on-host markers), with no code to migrate or clean up old names on hosts. Dennis cleans up his own install and hosts by hand, since nobody else runs LabDog. C-048 to C-050 shrink accordingly. | Dennis, in the open-decisions thread |
| 2026-11-16 | D-28: A protected host refuses config writes (sync, CA certificates, post-run hooks), action runs unless the manifest opts in, and any assistant command that is not read-only. PR-12 is folded into C-016, which grows by about an M and adds a manifest field to the pack contract. Setting protection needs `config.edit`; lifting it needs an admin (a global check). | Dennis (decision cards) |
| 2026-11-16 | D-27: The rollback policy (C-004) is per host only, with the `confirm` mode included, since `stateful` defaults to `confirm`. C-004 grows beyond M. | Dennis (decision card) |
| 2026-11-16 | D-26: A destructive run on a host that cannot be snapshotted is refused by default, with a setting to restore the old behaviour (C-005). The release notes and an upgrade check list the schedules this stops. | Dennis (decision card) |
| 2026-11-16 | D-51: Extension periodic jobs keep the 10-second minimum interval (S-015, as built). | Dennis (decision card) |
| 2026-11-16 | D-50: A permission an extension registers goes to admin only unless the extension names more roles (S-016, as built). | Dennis, in the open-decisions thread |
| 2026-11-16 | D-32: Release details. A `2.0.0-rc.1` comes before 2.0.0; `planning/` reaches `main` with the release PR; the stale floating `:test` tag on Docker Hub is left alone. | Dennis (decision cards) |
| 2026-11-16 | CCLA work (D-49's contact address) and D-31 are parked. | Dennis |
| 2026-11-16 | D-49: Close the CLA name loophole with option (b): a second job in `cla.yml` (both repositories) fails a pull request from a fork while any commit is linked to no GitHub account as author or committer. `Claude` stays in the allowlist for the maintainer's own branches; the job also fails fork commits attributed to an allowlisted account other than the PR author, since a git email is not proof of identity. The CCLA contact address is still open. | Dennis |
| 2026-11-15 | D-48: For the CLA check (S-011): the private repository `open-unbork/cla-signatures` exists; the token is the organisation secret `PERSONAL_ACCESS_TOKEN`, scoped to `unbork` and `unbork-playbooks`; the suggested allowlist is accepted (Dennis's own login, the Dependabot and GitHub Actions bots, and the Claude app's bot); the CLA texts live in this repository under `legal/cla/v1/`. | Dennis |
| 2026-11-15 | D-46: The Community hooks S-015 to S-020 and the Enterprise item that follows the rename stay scheduled items, not proposals. | Dennis (decision card) |
| 2026-11-15 | D-47: The load-test baseline (C-063) is run through a Remote Control session on Dennis's computer, with his own SSH key to lin-manager-2. Cloud sessions cannot reach that network. | Dennis (decision card) |
| 2026-11-15 | D-45: Wait with kennel. S-003 (snapshot provider interface) and C-044 (RAM in the rollback snapshot) stay in stage 4; C-028, C-045, C-054, C-055, C-057, C-058 and C-059 are parked and stage 11 is removed. First decide where kennel's responsibility ends. | Dennis |
| 2026-11-14 | D-23 (kennel scope): an isolated sandbox network is supported from the start (a VLAN or SDN zone with no route to production, a jump host for unbork's SSH, outbound NAT), so rehearsing a change on a copy of a VM is in scope. PBS restore goes beside the original first; in-place restore over a production VM comes later, opt-in, with a second token, and only inside an unbork run. The name stays "kennel" for now and is renamed later. | Dennis, in the kennel thread |
| 2026-11-14 | D-22: build kennel (working name). C-028 leaves the parked list and is split and staged in Phase 4 as its own track. Scope to plan, from the exploration write-up and not yet confirmed by Dennis: a standalone AGPL "VM operations service" owning restore tests, PBS restore points, leases for surge nodes and test VMs, sandbox copies, a sweeper and a per-VM readiness API. Sandbox networking, in-place restore and the name are settled in D-23. C-045 moves with it. | Dennis, in the kennel thread |
| 2026-11-14 | D-04: Claude Code is installed on first use and no longer ships in the image (S-009, C-026). Community keeps only the operator's own Claude Code sign-in: new item S-014 removes the subscription token field and corrects its help text (`frontend/app/(dashboard)/ai-providers/client-page.tsx`, `docs/ui/assistant.md`), stage 1, S, class B. | Dennis, as relayed by the coordinator |
| 2026-11-14 | D-19: RAM in unbork, PBS in kennel. C-044 (memory in the rollback snapshot) goes ahead in stage 2. C-045 is recast as "PBS restore points through kennel" and parked with C-028. A Proxmox backup never holds RAM (checked in the qemu-server source; write-up https://claude.ai/artifact/MJo5wKpzFdKspSeMNDrL3S). S-003 carries: a per-VM capability check (snapshot, RAM, restore point, free space), which C-005 calls; `create(vm, label, include_ram)` returning an opaque handle; `rollback(handle, start)`; `delete`; asynchronous completion. | Dennis, on the card |
| 2026-11-14 | D-01: Apache-style individual and corporate CLAs, granted to Dennis "and his successors and assigns", with an explicit transfer clause and a promise that contributions stay available under the AGPL. CLA Assistant Lite checks every PR on unbork and unbork-playbooks, with signatures stored in a private repository in the organisation. Write-up: https://claude.ai/artifact/T7vmNSbLCWN54EF9EWJXFn. S-011 (texts, workflow and required check, CONTRIBUTING licensing section) is stage 0, class B. | Dennis, as relayed by the coordinator |
| 2026-11-14 | D-07: Dennis personally is the copyright holder. S-012 moves to stage 0, class A. | Dennis, as relayed by the coordinator |
| 2026-11-14 | D-02: Full rename with the old names as fallbacks, including on-host markers, alert labels, metrics and pack variables. Postgres database and role names stay; only new example defaults change. Host checks must recognise both names; the first sync removes old chains and files; test on hosts named "test" first. Map: `/mnt/project-files/rename-depth/rename-map.md` (project files). This accepts proposal PR-02 and unblocks C-001. | Dennis, as relayed from the D-02 thread |
| 2026-11-14 | D-03: The first unbork release is 2.0.0. The release PR (C-002) also needs an "Upgrading to 2.0.0" section in docs/upgrade.md, a reworded Versioning section, and a fix for docs/production-deploy.md, which pins an image tag that does not exist (unbork/unbork:1.0.0). | Dennis, as relayed from the D-03 thread |
| 2026-11-14 | D-05: Zabbix alert intake is Community: C-046, an adapter on the S-005 alert source seam, next to Grafana. | Dennis, as relayed by the D-05 thread |
| 2026-11-14 | D-13: propose_action hands off. It creates the ActionRun and ends the turn with a new `waiting_action` session status; the session resumes when the run finishes; `host_lock.py` is unchanged. Approval uses the existing `AIApprovalRequest` cards with frozen arguments. `allowed_action_keys` limits the tool at every level, and under full_auto a listed key runs without asking. The approver needs `ai.approve` and `actions.run` on the target. No AI snapshot. Write-up: https://claude.ai/artifact/AVhU8tSKwe6LeeQmfzE4AG. C-009 becomes class B. | Dennis, as relayed by the D-13 thread |
| 2026-11-14 | D-14: a new `ai.policy.manage` permission, admins only, checked at global scope, with a `PLUGIN_API` minor bump. Replaces the 2026-10-02 "any signed-in user" decision. Unblocks C-019. | Dennis, as relayed by the D-14 thread |
| 2026-11-14 | D-17: keep `planning/` on dev and amend the rule; `plans/` stays branch-scoped scratch. To amend in Phase 6: CONTRIBUTING.md (the `plans/` section and the release checklist line), CLAUDE.md, `.github/PULL_REQUEST_TEMPLATE/release.md`, and `.dockerignore` (add `planning/`). | Dennis, on the card in the D-17 thread |
| 2026-11-14 | D-18: customer-facing Enterprise feature titles appear in the public plan with an Enterprise tag and a no-commitment line; scores, specs, decisions and internal items stay private. | Dennis |
