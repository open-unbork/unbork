# Progress log

Append-only. Newest entry last.

## 2026-11-14 Planning session, phases 1 to 3

- Read both roadmap boards (36 and 19 draft items), CLAUDE.md, README,
  CONTRIBUTING, BUGS.md, the CI workflow and the Enterprise repository.
- Recorded the baseline on `dev` at `5d7e443`: see PLAN.md.
- Built the inventory: 43 Community, 12 shared, 22 Enterprise items; 16
  class A, 47 class B, 14 class H.
- Wrote 7 proposals here and 3 in the Enterprise repository.
- Stopped at the checkpoint. Nothing is staged, no item specs exist, and
  the skills are not written yet.
- Not done: the Playwright suite, the docs build and the load test were
  not run.

## 2026-11-14 Checkpoint follow-up

- Dennis asked for a thread per open question; 17 threads are exploring
  them. Decisions are logged in DECISIONS.md as he picks.
- Dennis added work: C-044, C-045 and one Enterprise item (source: user).
  New question D-19.

## 2026-11-14 Planning session, phases 4 to 7

- Dennis accepted every open proposal, took the recommendation on the
  last open Community-side question, and gave the go-ahead for staging.
- Final inventory: 114 items in 12 stages (0 to 11), 18 parked. Classes:
  27 A, 79 B, 8 H. Seven of them (S-015 to S-020 and one Enterprise
  item) were added while the specs were written, because the spec
  writers found Community hooks that Enterprise features need and that
  no item covered.
- Wrote `roadmap.yaml`, `stages/stage-0.md` to `stage-11.md`, one spec per
  item under `items/`, and the `/run-stage` and `/review-stage` skills.
- No stage has started. `base_commit` is null for every stage until
  `/run-stage` sets it.
- Questions the spec writers could not settle are D-24 to D-36 in
  DECISIONS.md; each spec states the assumption it was written on. New
  ideas are PR-12 to PR-17, open and not scheduled.
- Self-review: every item in `roadmap.yaml` has a spec; each spec's
  "Depends on" row equals the yaml; no item depends on a later stage or
  on a parked item; no `C-` or `S-` item depends on an `E-` item; every
  class A and B spec has steps, acceptance criteria and a test plan;
  every stage file ends with "Review and hardening".
- Known loose ends: a few specs keep an assumption line that a later
  edit made stale (for example an Enterprise spec asking whether its hook
  should be an item of its own, which it now is). Specs were written
  against this branch, which predates #297 on `dev`.

## 2026-11-15 kennel parked

- Dennis decided to wait with kennel (D-45). Stage 11 is removed and its
  seven items are parked; their specs are kept. S-003 and C-044 are
  unchanged in stage 4. The plan now has stages 0 to 10 and 25 parked
  items.

## 2026-11-15 Stage 0 run

Work branch: `claude/project-thread-bs6l27` (the session's assigned branch, in place of `roadmap/stage-0`). Base: `de69a7b` plus #300 (CLA secret name), so merging this branch also merges #300.

- 2026-11-15 C-064 done f31b2c0. Open: whether `main` should carry `planning/` (D-32).
- 2026-11-15 S-012 done 59904e2. GitHub licence detection to check after merge; unbork-playbooks LICENSE left as is (spec assumption).
- 2026-11-15 S-011 review cf4811a (+ unbork-playbooks#26). Open: steps 7 and 8 (co-author and fork tests) can only run once cla.yml is on dev, since pull_request_target runs the base branch's workflow; the fork test needs Dennis's second account. Dennis marks CLAAssistant required after the first green run.
- 2026-11-15 C-024 done 59a11e8. To confirm on the stage PR's CI run: one pushed tag, trivy passes, :test digest unchanged; fork-PR skip checked with the S-011 fork test.
  (C-024: `unbork/unbork:test` digest before the stage PR: `sha256:e57d503a55a1027c5a08a036f3ed20883be6ec876e42009265d0914df912ce2b`.)
- 2026-11-15 C-025 in_progress cb2761d..a61cfed. Done once every job is green on 26.04 in the stage PR's CI; release-guard and packaging-smoke must pass there before the next release PR.
- 2026-11-15 C-062 in_progress 04bc864. Done once the stage PR's CI prints the figure and PLAN.md records it.
- 2026-11-15 C-061 done 87278f6. frontend-test CI job to confirm on the stage PR.
- 2026-11-15 stage 0 review: pass, 27 findings (0 critical, 0 high, 9 medium, 18 low); 20 fixed, 2 deferred (PR-19, PR-20), 4 rejected, 1 to verify live. planning/reviews/stage-0.md.
- 2026-11-15 C-062 done 04bc864, b3cafa1. CI on 320a361 prints "Backend coverage: 83% of statements"; recorded in PLAN.md.
- 2026-11-15 C-024 check: the stage PR's build-test-image pushed only `:test-d214e8b` (19:30Z). `:test` moved once more at 19:06Z, from the `dev` push that merged #300 with the old workflow, to `sha256:506dff7b33deaeb4a2c870b63d4ba0dbc8b97d0e1c0909b5fc3b620d750dacc0`; the stage PR's run left it there. That digest is the new reference for after merge.
- 2026-11-15 C-025 done. Every job green on ubuntu-26.04 in the stage PR's CI (run 43751734330), frontend-e2e, packaging-smoke and trivy included. C-061's frontend-test job also green there.
- 2026-11-15 C-063 done 290c7d1. S2 300 default on tester (10.10.10.164) at de69a7b: done rc=0 ooms=0; bulk sync 18 s, 692 in the window, backlog never cleared (PR-21). planning/reviews/baseline-loadtest.md.
- 2026-11-16 S-011 D-49 (b): LinkedCommits job in cla.yml here and in unbork-playbooks#26; README, CONTRIBUTING, CHANGELOG updated.

## 2026-11-16 Stage 0 merged

- Dennis approved merging (project chat, 2026-11-16). Merged: unbork #301 (`25b5b1a`), unbork-playbooks #26 (`1e478b2`), unbork-enterprise #8 (`cdbf509`, after rotating the test realm's Keycloak secrets). Stage 0 done; S-011 done (texts approved with the merge).
- S-012: GitHub detects `dev`'s LICENSE as AGPL-3.0 with the copyright line.
- S-011: the CLA check does not run in this repository yet. GitHub takes `pull_request_target` and `issue_comment` workflows from the default branch, which is `main`, so `cla.yml` on `dev` starts nothing (#304 got no CLA run; the Actions workflow list shows only CI). It works in unbork-playbooks, whose default branch is `main`. It starts here with the next `dev` to `main` release. Step 7 (co-author) and step 8 (fork) move there, or to a playbooks PR.
- Still open after merge: S-011 step 8, the fork test (needs Dennis's second account); F-03, a Dependabot PR passing CLAAssistant; Dennis marks `CLAAssistant` and `LinkedCommits` required on `dev` (and `main` in playbooks).

## 2026-11-16 Stage 1 run

Work branch: `claude/project-thread-k49y9e` (the session's assigned branch, in place of `roadmap/stage-1`). Base: `6017631`. Entry criterion met: stage 0 merged 2026-11-16. Dennis said to start ("Start stage 1 when ready", 2026-11-16).
- 2026-11-16 C-008 done 63d286b. Audit page checked from its code (generic entity label), not on a running stack.
- 2026-11-16 C-047 done 2f1b702. BUG-147 deleted.
- 2026-11-16 C-022 done 7a456a1. Checked live against Grafana 12.2.0 on local Docker on lin-manager-2 during the stage review (signature with and without timestamp, wrong secret 401, allowlist 403).
- 2026-11-16 S-001 review 9c7cc71. PLUGIN_API 1.3. Worker delivery on a running stack is left to the stage review.
- 2026-11-16 S-002 review f05429a. PLUGIN_API 1.4, migration 0061 (gate_retry_at). The live check with a deferring plugin on a host named "test" is left to the stage review.
- 2026-11-16 S-015 review 7b06750. PLUGIN_API 1.5. Real worker and beat processes with a test plugin are left to the stage review.
- 2026-11-16 S-016 review ec3817c. PLUGIN_API 1.6. Default role for an extension permission is admin only (assumption, asked in the stage report).
- 2026-11-16 Stage 1 review: pass. 36 findings (4 high, all fixed); 11 deferred as PR-22 to PR-30; live checks on lin-manager-2 all passed. Report in `planning/reviews/stage-1.md`. Stage status `review`, waiting for Dennis's review of S-001, S-002, S-015, S-016.

## 2026-11-17 Stage 1 merged

- Dennis approved merging (2026-11-17). #305 merged as `829ace2`; unbork-enterprise#10 merged as `5ff6890`. S-001, S-002, S-015 and S-016 done. Stage 1 done.

## 2026-11-17 Stage 2 run

Work branch: `claude/project-thread-1sra3u` (the session's assigned branch, in place of `roadmap/stage-2`). Base: `2e961d7` (dev after #306). Entry criterion met: stage 1 merged 2026-11-17. Dennis said to start ("Yes", 2026-11-17). Behaviours revised for D-29 (no old-name fallbacks).
- 2026-11-17 C-048 review babde9b. No fallbacks (D-29): the startup error lists old variables and config files.
- 2026-11-17 C-049 review e8e12f2.
- 2026-11-17 C-050 review e97ec3c. No on-host cleanup (D-29); docs/upgrade.md lists what to remove by hand.
- 2026-11-17 C-051 done a91d627. Old-name guard test with the `old-name-ok` marker.
- 2026-11-17 S-008 done 68f9385.
- 2026-11-17 S-014 review 31884e2.
- 2026-11-17 S-017 review fdb8ed5. PLUGIN_API 1.7.
- 2026-11-17 S-009 review 70a787b. Install on a running stack checked in the stage review.
- 2026-11-17 C-026 review 9828765. Whole suite passes with the assistant off (AI tests skip). Assumptions A-05, A-06.
- 2026-11-17 S-010 blocked 24ae507. Code done; D-31 (contact address and wording) open. Assumptions A-07, A-08.
- 2026-11-17 Stage 2 review: pass (planning/reviews/stage-2.md). 30 findings: 22 fixed, 7 deferred (PR-31 to PR-33), 1 rejected; CI 5,062 passed, coverage 84%. Live checks on lin-manager-2. S-010 still blocked on D-31; stage status stays review.
## 2026-11-22 C-014 ahead of its stage

Work branch: `claude/project-thread-6heftb`, from `dev` at `2e961d7`. Dennis asked for rollback phase 2 now; C-004 is not built, so C-014 went first without it (D-53).
- 2026-11-22 C-014 review. Manifest fields, both executors, budgets, dialog line, docs and the `with-quiesce` example (C-015 step 2). `tests/test_action_quiesce.py`. Step 6 (relax the `stateful` default) waits for C-004. The live check on a "test" VM is still to do.

## 2026-11-26 Stage 3 run

Work branch: `claude/project-thread-noz19h` (the session's assigned branch, in place of `roadmap/stage-3`). Base: `94cf763` (dev after #308), with `main` (v1.1.1) merged in. Entry criterion: Dennis said to start ("Go ahead", 2026-11-26). Behaviours read with D-29 (no old-name fallbacks).
- 2026-11-26 S-007 review 7314e5a. Wording waits for Dennis; no contact link (assumption).
- 2026-11-26 C-003 in_progress 421edff. README links into the site checked in CI; the site was already deployed from dev (2026-11-15). The live check waits for the release merge.
- 2026-11-26 C-052 review 884faa9. `upgrade-deb`, `upgrade-rpm`, `upgrade-tarball` in packaging-smoke, from v1.1.1 after the review; rpm runs only in CI (the session's proxy refuses Rocky mirrors).
- 2026-11-26 C-001 review 04e08c7. Upgrade runs in `planning/reviews/stage-3-upgrade.md`; Docker and the first sync of a "test" host not verified (no Docker Hub, no SSH).
- 2026-11-26 C-002 review 15dd8eb. VERSION 2.0.0, changelog closed. The dev→main PR opens after this branch merges into dev; Dennis merges it.
- 2026-11-26 Stage 3 review: pass pending CI (planning/reviews/stage-3.md). 22 findings: 19 fixed, 1 deferred, 2 rejected. Four local packaging targets pass in about 100 s in parallel.

## 2026-11-26 Stage 3 released

- #313 merged into dev (`766dcc1`), #314 into main (`a984548`). Release v2.0.0 published: `.deb`, `.rpm`, tarball, images `unbork/unbork:2.0.0`, `2.0`, `2`, `latest`. Docs site deployed; `check-readme-links.mjs --live` passes all 14 links (C-003). S-007, C-052, C-001, C-002 and C-003 done. Stage 3 done.

## 2026-12-08 Stage 4 planned

Branch `claude/project-thread-qtuq6p`, from `dev` at `766dcc1`. Nothing of stage 4 was on `dev`. Dennis approved the stage (D-55) and the quiesce rule (D-54). S-003 moved first; C-065 (PR-28) and C-066 (PR-22 to PR-25) added; C-004, C-005, C-012 and C-016 specs updated for D-26, D-27, D-28, D-53 and D-54. C-015 set to review (built in the private pack). Stage 3 statuses are left to #315.

## 2026-12-09 Stage 4 started

Work branch: `claude/project-thread-wq7ahr` (the session's assigned branch, in place of `roadmap/stage-4`). Base: `b387d77` (dev after #316). Entry criterion: Dennis said to start ("Yes", 2026-12-09). Real-host tests use the VMs named tester (800) and tester2 (801), which Dennis counts as "test" hosts.
- 2026-12-09 S-003 review f4122b8. Snapshot tests unchanged and green; snapshot_cleanup.py keeps _request (its test fake). Real-host log comparison not yet run.
- 2026-12-09 C-065 done 027f7b5. PR-28 marked done.
- 2026-12-09 C-004 review c505f13. Confirm path is host-runs/{host_run_id}. Real-host check on tester pending.
- 2026-12-09 C-005 review 5d47307. Default is refuse (assumption in DECISIONS). Real-host check pending.
- 2026-12-09 C-044 review 6d2a2d2. Real-host memory rollback on tester pending.
- 2026-12-09 C-006 done 4fc217f. Migration 0064.
- 2026-12-09 C-012 done 0b9bda1. Mail-catcher check on a running stack not done (no lab access).
- 2026-12-09 C-007 review 1dad65f. Playwright hosts, run-rollback-confirm and run-log pass (17). Screenshots not refreshed (no lab).
- 2026-12-09 C-016 review ae45ee6. Migration 0065. 40 backend tests, Playwright hosts/sync pass. Real-host check on a test host pending (no lab access).
- 2026-12-09 C-066 review 49dca0c. One commit for PR-22 to PR-25 (A-15). Migration 0066. 14 new tests; 3 existing gate tests updated for the new retry semantics.
- 2026-12-09 C-023 review d54fe6f. 18 backend tests, Playwright auth 12/12. End to end on a local stack with a mail catcher (request, link from the caught mail, reset, sign in, second use refused, audit row); not on lin-manager-2 (A-16).
- 2026-12-09 Stage 4 review: pass (planning/reviews/stage-4.md). 31 findings: 18 fixed, 13 deferred (PR-35 to PR-38, BUG-180 to BUG-182, D-56), none rejected. Local suite 5,310 passed. Real-host checks not run (no lab access).
- 2026-12-09 Stage 4 real-hypervisor checks on tester2 (VM 801) from lin-manager-2: C-044, S-003, C-005 pass. Token privilege hint fixed in ae52598.
- 2026-12-09 Stage 4 answers (D-57): D-56 (b) built (confirm refused on protected hosts); unsnapshottable_host default warn; C-067 to C-069 added to stage 5.

## 2026-12-10 Stage 5 started

Work branch: `claude/project-thread-hz7l4x` (the session's assigned branch, in place of `roadmap/stage-5`). Base: `f4bf0f2` (dev after #322). Entry criterion: Dennis said to start ("Go ahead with stage 5", 2026-12-10).
- 2026-12-10 S-006 review 0351f87. 14 unit tests; tsc against the stage 4 two-export copy passes; next build passes. Playwright specs not yet run.
- 2026-12-10 C-067 review 247acac. PLUGIN_API 1.9. 3 new tests; test_rollback_policy, test_run_gate, test_external_auth, test_permissions pass (126).
- 2026-12-10 C-068 review 5539879 (PR-35), 4073d83 (PR-36). 13 new tests; snapshot, rollback, group, host, gate suites pass. No real-hypervisor check yet.
- 2026-12-10 C-069 done 2fcd5ab, 4aae326. Affected suites pass (2,764). Left open: action_rollback still calls action_host's private helpers (a move of its own), and rollback.tsx keeps its duration format (the shared formatter prints a different string).
- 2026-12-10 Stage 5 review (Community half): pass (planning/reviews/stage-5.md). 26 findings, none critical or high: 19 fixed, 7 deferred (PR-39 to PR-44), none rejected. Local suite 5,329 passed; Playwright 13 specs green. No real-hypervisor check (no lab access).
- 2026-12-10 Stage 5 proposals answered (D-58): PR-39 and PR-42 built in stage 5, PR-43 documented, PR-40, PR-41 and PR-44 for stage 6.

## 2026-12-11 Stage 6 started

Work branch: `claude/project-thread-1jhtaa` (the session's assigned branch, in place of `roadmap/stage-6`). Base: `e9f2344` (dev after #325). Entry criterion: Dennis said to start ("Start stage 6", 2026-12-11). Baseline: 5,364 passed, 2 failed (the known root and time-zone environment tests).
- 2026-12-11 C-017 review 0032f4c. Migration 0069. 23 new tests; Playwright run-rerun 6/6.
- 2026-12-11 C-013 done 422c2f5. 17 new tests. Mail-catcher check on a running stack not done.
- 2026-12-11 C-018 done ec5cab3. Playwright run-schedule 2/2; schedule API test for host, group and fleet.
- 2026-12-11 S-013 review 83cbe04. Migration 0070. 12 new tests; a real ansible-runner run emitted the set_stats data as expected. No PLUGIN_API bump (A-21).
- 2026-12-11 C-021 review 56fc6d6. Migration 0071. 27 new tests; locking, sync orchestrator and drift suites unchanged and green. Live check on a test host pending (no lab access).
- 2026-12-11 C-014 review (built ahead of its stage, D-53). tests/test_action_quiesce.py 26/26. Live check on a test VM pending.
- 2026-12-11 C-015 review (private pack). validate_pack and ansible-lint clean; Nextcloud e2e 23/23. GitLab and apt e2e need Docker; live check pending.
- 2026-12-11 C-070, C-071 and C-072 added (PR-40, PR-41, PR-44, D-58).
- 2026-12-11 C-070 done 5c78963. 6 new tests.
- 2026-12-11 C-071 review 5c78963. 9 new tests. No real-hypervisor check.
- 2026-12-11 C-072 done 662ad9b. Vitest 53/53; Playwright run-rollback-confirm, run-rerun, run-schedule, run-log 17/17.
- 2026-12-12 Stage 6 review (Community half): pass (planning/reviews/stage-6.md). 23 findings, none critical or high: 17 fixed, 6 deferred (PR-45 to PR-50), none rejected. Local suite 5,474 passed; Playwright 4 run specs 18/18. No real-host check (no lab access).
- 2026-12-12 Stage 6 proposals answered (D-59): PR-31, PR-32, PR-34, PR-46, PR-48, PR-49 for stage 7; PR-33, PR-45, PR-47, PR-50 accepted, not scheduled.
- 2026-12-12 Lab checks on lin-manager-2: private pack e2e pass (gitlab-upgrade 41/41, apt-cache-client 17/17, apt-repo-keys 13/13); the branch image migrates 0069-0071 up, down to 0068 and up; C-021 passed on tester2 with the real claim code (the sync waited and started as the claim was released). C-071 and C-014 not run: no Proxmox token on lin-manager-2.

## 2026-12-17 Stage 7 started

Work branch: `claude/project-thread-a582kz` (the session's assigned branch, in place of `roadmap/stage-7`). Base: `ab61ced` (dev after #330). Entry criterion: Dennis said to start ("Go ahead", 2026-12-17).
- 2026-12-17 C-030 review 7b9aaf4. Migration 0072, PLUGIN_API 1.10. 20 new tests; permission, scope, auth, CSRF and extension suites pass. UI not yet checked in a browser.
- 2026-12-17 S-004 review f511403. PLUGIN_API 1.11. 66 call sites in 45 files; 17 new tests; crypto, rotation, webhook-secret, git and SSH suites pass. No stack check on lin-manager-2 yet.
- 2026-12-17 C-060 review d7a0b31. Migration 0073 (binds, unbinds on downgrade). 7 new tests in test_secret_binding.py; rotation, seam, crypto, webhook-secret suites pass. Rehearsal on a real dump on lin-manager-2 not done yet.
- 2026-12-17 S-005 review b27dc94. PLUGIN_API 1.12. 9 new tests; alert, intake, labels, remediation, hardening, permission and CSRF suites pass (387).
- 2026-12-17 C-046 review 7eb396b. 14 new tests on fixtures in the script's shape (not captured). End-to-end with a real Zabbix on lin-manager-2 not done.
- 2026-12-17 S-018 review dee5318. PLUGIN_API 1.13. 13 new tests; external auth, CSRF, webhook CSRF, login limiter and permission suites pass (140).
- 2026-12-17 C-075 review 0f9bb3b. Pane 208 → 168 px; widths in components/shell/widths.ts. Screenshots from mocked static builds; not checked on the lin-manager-2 dev stack.
- 2026-12-17 C-076 review 4fb0625. 16 unit tests; the Playwright spec is written but needs the full stack, so its steps ran against a mocked static build only.
- 2026-12-17 C-077 review f9295df. Runs 811 → 26 KiB, Overview 1665 → 884 KiB on a seeded local DB; migration 0074 (indexes). Summary endpoint not built (see commit). Not measured on lab or live.
- 2026-12-17 C-079 done 2d75dbb. PR-31, PR-32, PR-34.
- 2026-12-17 C-078 review df3d522. PR-46, PR-48 (migration 0075), PR-49.
- 2026-12-18 Stage 7 review (Community half): pass (planning/reviews/stage-7.md). 27 findings, none critical or high after triage (one reported high, counted medium): 24 fixed, 2 deferred (PR-51, PR-52; PR-53 holds the rest of P-4), 1 rejected. No lab or live check (no route from this environment).
