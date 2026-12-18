# Stage 7 review: Integrations (Community half)

Base `ab61ced`, head `fd90918` before this report; 23 commits (15 for the
items, 8 from this review), 184 files changed outside `planning/`
(+6,061, -1,014). Items: C-030, S-004, C-060, S-005, C-046, S-018, C-075,
C-076, C-077, and the follow-ups C-078 (PR-46, PR-48, PR-49) and C-079
(PR-31, PR-32, PR-34). Three reviews (correctness and security,
performance, readability) read the whole diff. Every finding below was
checked in the code before it was sorted. Findings that two reviews
reported are listed once.

## Findings

| Id | Severity | Area | File | Summary | Outcome |
|---|---|---|---|---|---|
| C-1 | medium | security | `api/admin_users.py` | A token holding `users.manage` could reset a password (its owner's or anyone's) through the admin routes and then sign in with it, or change its owner's email | fixed in `ac2ca96` (403 `token_cannot_manage_tokens`; tests) |
| C-2 | medium | performance, security | `api/webhooks.py`, Grafana, Alertmanager poll, SMTP | `reveal_sync` ran secret providers on the event loop in async paths, including the unauthenticated Git webhook; one unreadable row failed its sibling rows' deliveries | fixed in `8a87daa` (thread; per-row skip with a test) |
| C-3 | medium | correctness | Zabbix media type, `api/webhooks.py` | With `[alerts] webhook_hmac_secret` set every Zabbix post got 401, because the media type never signed | fixed in `3003d9c` (the media type signs when its `hmac_*` parameters are set; README) |
| C-4 | low | correctness | `alerts/zabbix.py` | An out-of-range timestamp or a `tags` value that is not a list answered 500, which Zabbix retries forever | fixed in `3003d9c` |
| C-5 | low | security | `alerts/zabbix.py` | A tag such as `unbork_hostname` or `node` could pick the host an alert's action ran on | fixed in `3003d9c` (host labels from tags dropped; test) |
| C-6 | low | correctness | `tasks/gitops.py` | The deploy key was read before the retrying `try`, so a briefly unavailable secret provider failed the import for good | fixed in `cac5b63` |
| C-7 | low | correctness | `snapshots/precheck.py` | Answers written before `checked_at` existed logged an "unreadable" warning | fixed in `cac5b63` |
| C-8 | low | correctness | migration 0074 | A failed concurrent build leaves an INVALID index that `IF NOT EXISTS` keeps | fixed in `cac5b63` (dropped first; checked on a scratch database) |
| C-9 | low | security | `crypto/secrets.py` | The unbound fallback lets an old blob be copied into another row until it is removed | deferred, PR-52 (removal date is C-060's open question) |
| C-10 | low | readability | `ai/providers/factory.py` | Docstring still said API keys are deliberately unbound | fixed in `117d35c` |
| C-11 | low | correctness | `tests/test_api_tokens.py` | "The plaintext appears in no log line" had no test | fixed in `ac2ca96` |
| P-1 | medium (reported high) | performance | Overview | C-077 named a server-side summary endpoint as a likely fix; it was not built, so the Overview still counts up to 500 jobs and 500 runs in the browser | deferred, PR-51. Triaged medium: the Overview is faster than before the stage (1665 to 884 KiB), the measurement put the cost in transcripts, and nothing regressed |
| P-2 | medium | performance | `auth/api_tokens.py` | Concurrent requests with an idle token each opened a second session to record the use | fixed in `ac2ca96` (once a minute per process) |
| P-3 | medium | performance | `api/actions.py`, `api/activity.py` | Run lists fetched `results` (up to 64 KiB each) only to null it | fixed in `05496c0` (deferred column) |
| P-4 | medium | performance | `api/activity.py` | Four GROUP BYs over both tables per poll for the filter counts | fixed in `05496c0` (one per table); skipping them on refetches deferred, PR-53 |
| P-5 | medium | performance | `lib/rail-layout.ts` | A drag wrote localStorage and re-rendered every subscriber on each pointer move, also past a limit | fixed in `56f5bce` (no-op moves ignored, storage written once the drag pauses and on pagehide; test) |
| P-6 | low | performance | Runs pager | The pager offered pages past the 10,000-row offset the server serves | fixed in `56f5bce` |
| R-1 | medium | readability | `tasks/action_group.py`, `action_host.py`, `action_rollback.py` | The master key was still fetched and passed through four signatures and a dataclass after the seam made it unused | fixed in `117d35c` |
| R-2 | medium | correctness | `session-list.tsx`, `review-step.tsx` | Room for a column came from the default rail and pane widths, not the drawn ones | fixed in `56f5bce` (`shellWidth`; test) |
| R-3 | low | readability | `models/action_run.py` | `results` split the target columns' comment from its field | fixed in `117d35c` |
| R-4 | low | readability | `api/webhooks.py`, `ai/alerts.py` | Aliases kept "for callers" had none | fixed in `117d35c` |
| R-5 | low | readability | `proxmox/models.py`, `gitops/git_service.py`, `assistant_snapshot_retention.py` | Comments described the pre-seam calls; logs used the old module name | fixed in `117d35c` |
| R-6 | low | readability | `app-shell.tsx`, `widths.ts` | The shell's pane strip duplicated `CollapsedStrip`, with two names for one width | fixed in `56f5bce` |
| R-7 | low | readability | `shell/rail.tsx` | Unused re-export of the rail widths | fixed in `56f5bce` |
| R-8 | low | readability | Runs page | The default page size 50 written three times | fixed in `56f5bce` |
| R-9 | low | readability | `lib/rail-layout.ts` | `write()` had two branches doing the same | fixed in `56f5bce` |
| R-10 | low | readability | `CHANGELOG.md` | Blank lines between entries are not uniform | rejected: cosmetic, and the file was already mixed |

Notes from the reviews that are questions rather than findings, put to
Dennis with the PR: the token route checks requested permissions against
what the user holds anywhere, where the spec says "current global"
(safe, because every request narrows again); and an admin password reset
ends sessions but leaves API tokens alive.

## Counts

| Severity | Found | Fixed | Deferred | Rejected |
|---|---|---|---|---|
| critical | 0 | 0 | 0 | 0 |
| high | 0 | 0 | 0 | 0 |
| medium | 10 | 9 | 1 | 0 |
| low | 17 | 15 | 1 | 1 |

One finding reported as high (P-1) is counted as medium, for the reason
in its row. P-4 is counted fixed; its remainder is PR-53.

## Before and after

| | Base `ab61ced` | Head |
|---|---|---|
| Backend tests (local) | 5,474 passed, 2 failed | 5,566 passed, 12 skipped, 2 failed |
| Backend coverage (local) | 78% (stage 6 report) | 79% |
| ruff, ruff format, bandit (baseline) | clean | clean |
| tsc, ESLint, Vitest | clean, 10 warnings, 53 passed | clean, 10 warnings, 71 passed |
| Browser checks (static export, API mocked) | | C-076 10 of 10, C-077 6 of 6, after the review fixes |

The two local backend failures were there before the stage:
`test_agent_sdk_env.py::TestStateDir::test_it_does_not_raise_on_a_permission_error`
(running as root) and
`test_cron_walk.py::test_every_offered_name_is_one_the_validator_takes`.
CI is the reference. Migrations 0072 to 0075 were applied from scratch by
the suite; 0074 was also taken down and up, and up again over an INVALID
index.

## Behaviours

- **API tokens (C-030): verified by tests**: permissions, narrowing,
  revoked and expired tokens, hashed storage, CSRF, and what a token
  cannot do.
- **Secret seam (S-004): verified by tests**, with a stand-in provider and
  the default path unchanged.
- **Secrets bound to their row (C-060): verified by tests**: a blob copied
  to another row or column no longer decrypts; 0073 rewrites existing
  rows; rotation keeps the binding. SEC-50 is gone from `BUGS.md`.
- **Alert sources (S-005): verified by tests** with a second source
  registered in the test.
- **Zabbix (C-046): verified by tests** with payloads shaped like the media
  type's. No real Zabbix was run.
- **Side columns (C-075, C-076): verified** with screenshots and scripted
  browser checks on a static build with the API mocked, in both themes.
  The Playwright spec `e2e/resize-rails.spec.ts` needs the full stack.
- **Runs (C-077): verified** by tests (paging, filters, counts, scoping)
  and the browser check; sizes measured on a seeded local database (Runs
  811 to 26 KiB, Overview 1665 to 884 KiB).
- **Sign-in callback path (S-018): verified by tests**: a cross-site POST
  larger than the limiter's cap reaches a registered path, and no other
  path gains the exemption.

## Not verified

- Nothing ran on lin-manager-2 or lin-manager: this environment has no
  route to them. Wanted there: the Playwright specs against a full stack,
  the run stream on real data, and migrations 0072 to 0075 on a copy of a
  real database.
- No real Zabbix: `dev/zabbix/` starts one for that check, including the
  media type's signing.
- The Overview summary endpoint was not built (PR-51).

## Verdict

**Pass.** No critical or high finding is open. Deferred: PR-51 to PR-53.

## Stage report

| Item | Status | Commits |
|---|---|---|
| C-030 REST API tokens | review | `7b9aaf4`, `1dfdeaa`, `ac2ca96`, `fd90918` |
| S-004 Secret provider seam | review | `f511403`, `8a87daa`, `117d35c` |
| C-060 Bind stored secrets to their row | review | `d7a0b31`, `694d936` |
| S-005 Alert source seam | review | `b27dc94`, `117d35c` |
| C-046 Zabbix alert intake | review | `7eb396b`, `c76cdd0`, `3003d9c` |
| S-018 Sign-in callback path hook | review | `dee5318` |
| C-075 Side column widths | review | `0f9bb3b`, `56f5bce` |
| C-076 Resizable side columns | review | `4fb0625`, `56f5bce` |
| C-077 Runs paging and lighter lists | review | `f9295df`, `05496c0`, `cac5b63` |
| C-078 Run engine follow-ups | review | `df3d522`, `cac5b63`, `05496c0` |
| C-079 Stage 2 and 3 follow-ups | done | `2d75dbb` |

Exit criteria:

- [x] Backend: pytest green apart from the two failures that were already
  there; ruff, ruff format and bandit (with the baseline) clean.
- [x] Frontend: tsc clean; ESLint 0 errors and 10 warnings, as before;
  Vitest 71 passed.
- [x] `docs/` and `CHANGELOG.md` updated; SEC-50 deleted from `BUGS.md`.
- [x] `roadmap.yaml` and `PROGRESS.md` up to date.
- [ ] Behaviours on a full stack and real data: not done, see above.
- [x] This review is done and no critical or high finding is open.
