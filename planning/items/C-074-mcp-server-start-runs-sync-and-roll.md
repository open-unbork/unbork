# C-074: MCP server: start runs, sync and roll back through the API's checks

| | |
|---|---|
| Edition | community |
| Source | user (Dennis, 2026-12-12, D-60) |
| Tier / score | P2 / 5.5 |
| Stage | 8 |
| Effort | M |
| Autonomy | B |
| Depends on | C-073 |

## Goal
An agent connected through the MCP server (C-073) can start an action run, sync a host or group, cancel a run, and confirm or decline a rollback that is waiting for a person, with exactly the checks a person clicking the same buttons gets: permissions and scope, protected hosts, the snapshot pre-check, the run gate, the per-host queue and busy checks, and the audit log. The tools only start work and return its id; the agent follows progress with C-073's read tools. Nothing here can do what the REST API refuses.

## Scope
In scope:
- Write tools, each marked `readOnlyHint: false`, and `destructiveHint: true` where the action is destructive:
  - `start_action_run` (action key, host or group target, parameters; `dry_run` defaults to `true`, so a real run must be asked for),
  - `sync_host` and `sync_group` (all modules or a list; a `plan_only` mode returns the diff from the plan route without syncing),
  - `cancel_run`,
  - `confirm_rollback` and `decline_rollback` for a host run whose rollback waits for confirmation (C-004).
- A second setting, `[mcp] allow_writes` (default `false`). Without it the write tools are not listed at all, so read-only stays the default even once MCP is on.
- Audit: every write is logged by the route it calls, as today; the row's payload also carries `"via": "mcp"` and the token's prefix and name, so the audit log, and anything that subscribes to it, can tell an agent's change from a person's.
- The run page and run lists show "started via MCP (token <name>)" where the UI shows who started a run.
- `docs/mcp.md` and the changelog extended.

Out of scope:
- New ways to change a host. Every tool maps onto an existing route; there is no shell, no file edit, no config edit (rules, packages, users and the other modules stay UI and REST only for now).
- Rolling back a run that succeeded, or an assistant session's rollback. Only the kept-rollback decision that already exists in the API.
- Waiting inside a tool call for a run to finish. The tool returns the run id; the agent polls `get_run` (C-073). This keeps tool calls short and matches D-13 for the assistant's `propose_action`.
- An approval step inside unbork for agent writes. The token's permissions, the protected-host flag and the run gate are the controls; a "needs a person's approval" flow can follow if Dennis wants one (see Assumptions).

## Context
- The routes the tools call (in process, with the caller's token, as in C-073): `POST /api/actions/runs` (`create_run`, `backend/app/api/actions.py`), which already applies `require_on`, `_refuse_protected_target`, `_runnable_action` (unresolved keys answer 409), `_refuse_duplicate_run` and the snapshot readiness rules; `POST /api/sync/hosts/{host_id}/sync`, `/groups/{group_id}/sync` and the plan routes (`backend/app/api/sync.py`); `POST /api/actions/runs/{id}/cancel`; `POST` and `DELETE /api/actions/runs/{id}/host-runs/{host_run_id}/rollback` (confirm and decline, which ask the run gate with kind `rollback`, `app/api/rollback_gate.py`).
- Once accepted, the work joins the shared per-host queue (`app/tasks/host_lock.py`) like any other run or sync: a busy host leaves it `pending`, and an extension's run gate (`app/run_gate.py`) can refuse or defer it. The tool reports the status the route returned (`pending`, `running`, or the refusal) and does not retry.
- `log_action` (`backend/app/audit/logger.py`) is the one place audit rows are written; extensions read them through `register_audit_subscriber`.
- A request authenticated by a token already carries the token on the user object (C-030, `user._api_token`); the `via` marker is set by the MCP adapter in a context variable that `log_action` reads, so a plain REST call with the same token is not marked.

## Dependencies
- C-073 (endpoint, auth, tool layer, rate limits).
- C-004 (kept rollbacks), C-005 (snapshot pre-check), C-016 (protected hosts) and S-002 (run gate) are all on `dev`; this item adds no check of its own, it relies on them.
- Enterprise: RBAC scope applies through `require_on`, so a scoped token can only start work on its hosts and groups. Maintenance and change-freeze windows (E-003) and change tickets (E-008) are run gates, so they refuse or hold agent runs like any other. SIEM export (E-002) receives the rows through the audit subscriber with `via: "mcp"`, so agent changes can be flagged or alerted on there without Enterprise changes; showing the marker in its exported fields is an optional Enterprise follow-up.

## Implementation steps
1. Add the write tools to `backend/app/mcp/tools.py`, registered only when `[mcp] allow_writes`. Each tool validates its arguments against the route's request schema (re-use the Pydantic models), calls the route in process, and returns `{id, status, message}` plus a hint naming the read tool to follow it with.
2. `start_action_run` defaults `dry_run` to `true` and says so in its description; a real run needs `dry_run: false`. A destructive action's description names the snapshot and rollback behaviour the run will get.
3. Context variable `audit_via` in `app/audit/`, set by the MCP adapter around each tool call; `log_action` adds `via` and the token's prefix and name to the payload when it is set. No migration: the payload is JSONB.
4. Run lists and the run page (`frontend`) read `via` from the run's `action_run_started` audit row (or a new nullable `started_via` column if the row is not at hand; decide when reading the code, and prefer no migration).
5. Tests in `backend/tests/test_mcp_writes.py` (see Acceptance criteria).

## Acceptance criteria
- With `allow_writes = false` the write tools are not listed and calling one by name fails.
- An operator's token starts a dry run of a sample-pack action on one host; the run row matches what `POST /api/actions/runs` creates, and the audit row carries `via: "mcp"` and the token prefix.
- A viewer's token, a token without `actions.run`, and (under the stand-in scoped resolver) a token outside the target's scope are refused, with the same messages the REST route gives.
- A protected host, an unresolved action key, and a duplicate run are refused exactly as the REST route refuses them.
- With a test run gate that defers, `start_action_run` returns `pending` with the reason, and the run is held; with one that refuses, the run ends `failed` with "Refused: ...".
- A run started while the host is busy stays `pending` and starts when the host is released (the per-host queue, not a retry in the tool).
- `confirm_rollback` on a host run that is not waiting for confirmation is refused; on one that is, it behaves as the UI's Confirm, including the gate's `rollback` kind.
- The same token used over plain REST writes no `via` marker.

## Test plan
- `cd backend && source .venv/bin/activate && pytest tests/test_mcp.py tests/test_mcp_writes.py tests/test_permissions.py tests/test_permission_scopes.py tests/test_run_gate.py -q`
- Full suite before the stage review, with and without the assistant.
- On the lin-manager-2 stack with Claude Code connected: a dry run, then a real run of a harmless action on a host named "test", a sync of that host, a cancel. Check the audit page shows the marker. No other host is used.

## Docs and changelog
- `docs/mcp.md`: turning writes on, the tools, the default dry run, how the existing safeguards apply, suggested token permissions for a read-only agent and for one that may patch, and how to spot agent changes in the audit log.
- `CHANGELOG.md` `[Unreleased]` / Added: "MCP server: with `allow_writes`, agents can start runs, sync, cancel and decide kept rollbacks through the same checks as the UI; audit rows say when a change came through MCP."

## Risks and rollback
- An agent acts on text it read, and run output or alert text can be written to steer it. Writes are off by default, a real run needs `dry_run: false`, protected hosts and run gates still apply, and the docs recommend a separate token with only the permissions the agent needs and an expiry.
- An agent in a loop could queue many runs. The duplicate-run check and C-073's rate limit bound it; add a per-token cap on pending runs if testing shows the need.
- Rollback: set `allow_writes = false` (or `enabled = false`), or revert the PR. No migration unless step 4 adds the column.

## Assumptions
- Assumption (not yet confirmed): writes need their own setting, off by default, on top of `[mcp] enabled`.
- Assumption (not yet confirmed): no in-unbork approval step for agent writes; the agent's client (for example Claude Code's own permission prompt) and the token's permissions are the human check. Question for Dennis at the stage review: should a destructive run started through MCP wait for a person in unbork, like the assistant's approval cards?
- Assumption (not yet confirmed): `start_action_run` defaults to a dry run.

## Definition of done
- [ ] Write tools, `allow_writes`, the `via` marker and the UI label merged to `dev`.
- [ ] `tests/test_mcp_writes.py` passes; full backend suite green with and without the assistant.
- [ ] `docs/mcp.md` and `CHANGELOG.md` updated.
- [ ] `planning/roadmap.yaml` status set to done; one line in `planning/PROGRESS.md`.
