# C-073: MCP server: read-only tools for hosts, runs and status

| | |
|---|---|
| Edition | community |
| Source | user (Dennis, 2026-12-12, D-60) |
| Tier / score | P2 / 6.0 |
| Stage | 8 |
| Effort | M |
| Autonomy | B |
| Depends on | C-030 |

## Goal
Claude and other agents can look at an unbork install through the Model Context Protocol: list hosts and groups, read a host's state and drift, read action runs and their per-host results, and see what is queued or running. The server is a thin adapter over unbork's own API, so an agent sees exactly what the token's user could see in the UI, and nothing it does can change a host. Starting runs and rollbacks come in C-074, once this half has been used.

## Scope
In scope:
- A Streamable HTTP MCP endpoint served by the backend at `/api/mcp`, authenticated with an API token (`Authorization: Bearer`, C-030). Stateless: no MCP session, every request carries its token.
- Read-only tools, each marked `readOnlyHint: true`:
  - `list_hosts` (filter by group, name, drift or sync status), `get_host` (state summary, last sync, drift per module, protected flag, VM mapping and snapshot readiness),
  - `list_groups`, `get_group` (members, priority),
  - `list_actions` (key, title, parameters, `destructive`, `supports_host`, resolved or not),
  - `list_runs` (filter by host, group, action, status, since), `get_run` (per-host status, rollback state, S-013 structured results), `get_run_output` (one host's log, the last 200 lines by default, capped at 64 KiB),
  - `host_activity` (what is running or pending on a host: the per-host queue, read-only),
  - `list_alerts` (open alert events and their investigation state), only when the alert routes are present.
- An `[mcp] enabled` setting (`UNBORK_MCP__ENABLED`), default `false`. Off, the route is not mounted and `GET /api/version` reports `features.mcp = false`.
- A Settings › Integrations panel that says whether MCP is on, shows the endpoint URL, and has a copyable client snippet (Claude Code `claude mcp add --transport http`, and a generic JSON one) that uses a token the user creates in the API tokens section.
- Docs page `docs/mcp.md` and a changelog line.

Out of scope:
- Any tool that changes something (C-074).
- MCP resources, prompts and sampling: tools only.
- OAuth authorization for MCP clients. API tokens only; OAuth (and directory sign-in for agents) can follow when a client needs it.
- A stdio server or a separate process. Clients that only speak stdio can use a generic stdio-to-HTTP bridge; documenting one is enough.
- The SSH terminal and any tool that runs a command on a host. The assistant's command policy is not involved, because no shell is offered.
- Changes to the built-in assistant's in-process MCP server (`backend/app/ai/agent_sdk/bridge.py`).

## Context
- The built-in assistant already speaks MCP, but only inward: `bridge.py` builds an in-process SDK server named `unbork` for the Claude agent. Its tools run commands on hosts under the command policy, so they are not reused here; this item exposes API operations, not shell access.
- `mcp` (the official Python SDK, MIT) is in `backend/uv.lock` only as a dependency of `claude-agent-sdk`, which an image built with `WITH_ASSISTANT=0` drops (C-026). This server must work without the assistant, so `mcp` becomes a direct dependency in `backend/pyproject.toml`. Pin the version that supports the protocol revision current when the item starts (2026-07-28 at the time of writing, which removed protocol sessions from Streamable HTTP), and check the SDK's stateless mode.
- Authorization reuses C-030: a token acts as its user, narrowed by its own permission list, and `permissions_for()` already applies both the resolver and the narrowing. `require()` and `visible_filter()` / `visible_host_ids()` / `visible_group_ids()` do the scoping (CLAUDE.md, "Access control").
- Read routes the tools map onto: `GET /api/hosts`, `/api/hosts/{id}`, host state and drift routes (`app/api/host_state.py`, `hosts_drift.py`), `GET /api/groups`, `GET /api/actions/`, `/api/actions/snapshot-readiness`, `GET /api/actions/runs`, `/runs/{id}`, `/runs/{id}/host-runs/{host_run_id}/output` (`app/api/actions.py`), `GET /api/alerts`.
- Pending and running work per host lives in `SyncJob`, `ActionRun` and `ActionHostRun` row statuses; `app/tasks/host_lock.py` has `check_host_busy`. `host_activity` reads rows and takes no lock.

## Dependencies
- C-030 (API tokens): the only way a client authenticates.
- S-013 (structured per-host results, stage 6) is used by `get_run` if present; the tool works without it.
- C-074 builds on the endpoint and the tool registry made here.
- Enterprise needs nothing new: its RBAC resolver already answers `permissions_for()` and the visible-hosts lists, so a scoped user's token sees only that user's hosts and groups. Read calls write no audit rows, as in the UI today; SIEM export (E-002) sees MCP only once C-074 adds writes.

## Implementation steps
1. Add `mcp` to `backend/pyproject.toml` (direct dependency, pinned), relock.
2. `backend/app/mcp/` package: `server.py` builds the MCP server in stateless Streamable HTTP mode; `tools.py` declares the tools with JSON schemas and short descriptions written for a model (what it returns, how to narrow it, which ids to pass on).
3. Each tool calls unbork's own API in process with the caller's bearer token (an `httpx.AsyncClient` on `ASGITransport(app)`), never the database directly. That way every permission check, scope filter and future check applies without being copied, and `tests/test_permissions.py` keeps covering the logic. Responses are trimmed to what an agent needs (ids, names, statuses, timestamps, short messages); large fields are cut with a note saying how to get the rest.
4. Mount it at `/api/mcp` in `create_app()` when `[mcp] enabled`. The mount itself refuses a request without a valid token (401) before MCP parsing, and needs a new permission `mcp.use` on every role, so an admin can take MCP away from a role while keeping its API tokens. Add `mcp.use` to the catalog, the frontend lists and `docs/ui/admin.md`; bump `PLUGIN_API`'s minor with a line in its comment.
5. Exempt `/api/mcp` from the CSRF middleware only for bearer requests without the session cookie, exactly as C-030 step 7 does; a browser session cannot call it.
6. Rate limit: at most 10 concurrent requests and 120 per minute per token (settings `[mcp] max_concurrent`, `[mcp] per_minute`), answered with an MCP error, so a looping agent cannot load the API.
7. `GET /api/version` gains `features.mcp`; `frontend/lib/features.ts` reads it; the Settings panel (step in Scope) only shows when it is on.
8. Tests in `backend/tests/test_mcp.py` (see Acceptance criteria), using the SDK's client against the ASGI app.

## Acceptance criteria
- With `[mcp] enabled = false`, `/api/mcp` is 404 and `features.mcp` is false.
- An MCP client with a viewer's token lists the tools; every tool has `readOnlyHint: true`; `list_hosts` returns the same hosts as `GET /api/hosts` for that user.
- A token limited to `hosts.view` gets an error from `list_runs`, the same refusal the REST route gives.
- Under the stand-in scoped resolver of `tests/test_permission_scopes.py`, `list_hosts`, `list_runs` and `get_run` return only hosts and runs in scope, and `get_host` on an out-of-scope host is refused.
- A request without a token, with a revoked token, or with only the session cookie is refused; a cookie-authenticated request does not get the CSRF exemption.
- `get_run_output` never returns more than 64 KiB and says when it cut.
- The 121st request in a minute on one token is refused with a rate-limit error; another token is unaffected.
- No tool writes a row other than the token's `last_used_at` (checked by comparing row counts before and after a full tool sweep).
- The server works in an image built with `WITH_ASSISTANT=0`.

## Test plan
- `cd backend && source .venv/bin/activate && pytest tests/test_mcp.py tests/test_permissions.py tests/test_permission_scopes.py tests/test_api_tokens.py -q`
- `pytest tests/ -q -m "not needs_assistant"` with the assistant off, as CI's `backend-test-no-assistant` runs it.
- `cd frontend && npx tsc --noEmit && npm run lint && npm test`.
- On the lin-manager-2 stack: `claude mcp add --transport http unbork http://<stack>/api/mcp --header "Authorization: Bearer <token>"`, then ask Claude Code to list hosts, show the last failed run and its output. No managed host is touched.

## Docs and changelog
- New `docs/mcp.md`: what it is, turning it on, making a narrow token for an agent (suggested permission list), client snippets, the tool list, what it cannot do, rate limits. Link it from `docs/README.md` and `docs/api-tokens.md`.
- `docs/security-hardening.md`: a paragraph on giving agents their own narrow, expiring token.
- `CHANGELOG.md` `[Unreleased]` / Added: "MCP server (off by default): agents can read hosts, runs and status with an API token."

## Risks and rollback
- A model reads everything a tool returns. Run output and alert text can contain whatever a host printed, including text written to steer an agent. The tool descriptions and `docs/mcp.md` say that output is data; the read-only scope of this item keeps the damage to what the token could read anyway.
- Calling the API in process doubles the request handling per tool call. It is small next to the database work and keeps one source of truth; measure it in the test suite and move to shared service functions only if it matters.
- The MCP specification moves quickly (two revisions in 2026). Pin the SDK, test against it, and keep the tool layer independent of the transport.
- Rollback: set `[mcp] enabled = false` or revert the PR. No migration.

## Assumptions
- Assumption (not yet confirmed): the server lives in the backend at `/api/mcp`, not as a separate process or package. It gets the app's auth, middleware and deployment for free.
- Assumption (not yet confirmed): off by default, with a setting to turn it on.
- Assumption (not yet confirmed): API tokens are enough; OAuth for MCP clients waits until a client needs it.
- Assumption (not yet confirmed): a new `mcp.use` permission, held by every role by default, so an admin can withdraw MCP from a role without touching tokens.

## Definition of done
- [ ] Endpoint, tools, setting, permission, rate limit and Settings panel merged to `dev`.
- [ ] `tests/test_mcp.py` passes; full backend suite green with and without the assistant.
- [ ] `docs/mcp.md` written; `CHANGELOG.md` and the `PLUGIN_API` comment updated.
- [ ] `planning/roadmap.yaml` status set to done; one line in `planning/PROGRESS.md`.
