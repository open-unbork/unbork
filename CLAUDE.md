# unbork Development Guide

## Project Overview

unbork is a centralized Linux configuration management tool with a FastAPI backend and Next.js frontend. It manages firewall rules, services, packages, users, cron jobs, DNS resolver config, and /etc/hosts via Ansible playbooks synced over SSH.

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.12+, FastAPI, SQLAlchemy (async), asyncpg |
| Frontend | Next.js 16 (App Router, static export), the unbork kit (`components/ld`), TanStack Query |
| Database | PostgreSQL 18 |
| Task Queue | Celery + Redis (RedBeat scheduler) |
| Config Mgmt | Ansible (ansible-runner) |
| SSH | asyncssh (terminal + host connections) |
| Testing | pytest + testcontainers (backend), Vitest (frontend unit), Playwright (frontend E2E) |

## Development Setup

```bash
./dev/dev.sh start       # Start everything (infra + backend + frontend)
./dev/dev.sh stop        # Stop everything
./dev/dev.sh migrate     # Run alembic upgrade head
```

Manual:
```bash
cd backend && source .venv/bin/activate && pip install -e ".[dev]"
cd frontend && npm install
```

## Running Tests

### Backend
`pytest tests/ --collect-only -q | tail -1` prints the current test count.
```bash
cd backend
source .venv/bin/activate
pytest tests/ -v                                # everything, integration included
pytest tests/ -v -m "not integration"           # skip the git round-trip tests
pytest tests/ -q --cov --cov-report=term        # with coverage (as CI measures it)
```

Tests use testcontainers to auto-spin a PostgreSQL instance. The conftest.py `pytest_configure` hook sets test-safe security env vars (`UNBORK_SECURITY__SECRET_KEY`, `UNBORK_SECURITY__ENCRYPTION_KEY`) before app modules are imported.

**Test session architecture**: Each test gets a database session wrapped in a savepoint that rolls back after the test. The `get_db` dependency is overridden to return this test session. Any `session.commit()` in application code translates to savepoint release/create (not actual commit) via `join_transaction_mode="create_savepoint"`.

**Important**: The `auth_setup.py` register endpoint uses `AsyncSessionLocal()` directly (not `get_db`) for its user count check. This is intentional — it avoids asyncpg "another operation in progress" errors when sharing a session with `user_manager.create()`. Tests that need to test registration must mock `AsyncSessionLocal` in `app.api.auth_setup`.

### Frontend unit
```bash
cd frontend
npm test                     # Vitest, no stack needed
npm run test:watch           # re-run on change
```

Unit tests are `*.test.ts(x)` next to the code under `lib/`,
`components/` and `hooks/`; see `frontend/FRONTEND.md`, "Unit tests".

### Frontend E2E
```bash
cd frontend
npx playwright test          # requires full stack running
npx playwright test --ui     # interactive mode
```

## Configuration

Settings are loaded from `dev/unbork.toml` (dev — set via `UNBORK_CONFIG` env var by `dev.sh`), or `/etc/unbork/unbork.toml` (production). Environment variables override TOML settings using `UNBORK_` prefix with `__` separators (e.g., `UNBORK_SECURITY__SECRET_KEY`).

The names from before the rename are not read anywhere (D-29 in
`planning/DECISIONS.md`): the startup error lists any old variable or
config file it finds, and `docs/upgrade.md` maps old names to new.
`backend/tests/test_old_name.py` fails when the old name reappears outside
the changelog, the upgrade guide, old migrations and `planning/`; a line
that needs it on purpose carries the marker `old-name-ok`.

**Required secrets** (validated at startup — insecure defaults are rejected):
- `security.secret_key` — JWT signing key
- `security.encryption_key` — AES-256-GCM key for SSH key encryption

## Architecture Patterns

### Module pattern
Each configuration module follows: **model → schemas → merge engine → API → Ansible generator → drift detector → Celery tasks → frontend UI**.

### Firewall backends
Only `nftables` and `iptables` are supported. The `FirewallBackend` enum in `app/models/host.py` defines: `nftables`, `iptables`, `unknown`.

- **iptables** isolates unbork's rules in dedicated `UNBORK-INPUT` /
  `UNBORK-OUTPUT` chains jumped from the base chains (so a reapply/flush never
  clobbers Docker's or other tools' base-chain rules). **nftables** instead owns
  the whole `inet filter` table (delete + recreate) — table-level isolation is
  the nftables-idiomatic equivalent, since tables are independent and every
  base chain at a hook runs. Parsers/renderers must stay paired per backend
  (`app/rules/renderers/*`, `app/sync/parsers/*`); note the iptables parser does
  not extract rule comments, the nftables one does.
- **Backend selection** (`_detect_firewall_backend` in `app/api/host_state.py`)
  only runs while `host.firewall_backend == "unknown"` — an operator-set or
  previously-detected value is authoritative (operator override + stickiness are
  enforced at that gate). Because both binaries are usually installed, the
  greenfield choice is a first-match ladder: single-installed → marker
  stickiness (`UNBORK-*` chains, `Managed by unbork` comments) →
  container-runtime constraint (Docker/kube-proxy/nerdctl force iptables) →
  active-ruleset → default nftables.
- **Dual-stack hosts:** every firewall sync tears down unbork's footprint in the
  *inactive* backend (`_iptables_teardown_task` / `_nftables_teardown_task` in
  `app/ansible_runtime/generator.py`), and collection surfaces a competing-store
  warning (`_probe_competing_firewall_store`) so stale rules can't hide in the
  store unbork isn't reading.

### Priority-based merge
Groups have priorities (higher number wins). When a host belongs to multiple groups, configurations merge with higher-priority groups winning conflicts. Host-level overrides always win.

### Sync flow
1. **Plan**: Compute desired state from merged groups, fetch current state via SSH, diff
2. **Sync**: Generate and execute Ansible playbook to apply changes
3. **Drift check**: Compare current host state against desired state

#### Coalesced per-host sync (v0.2.0+, "option-c")
Every sync — bulk and per-tab — flows through one orchestrator task
per host that produces a single unified Ansible playbook covering
every requested module. One ansible-runner invocation per sync, not
seven. Per-host serialisation via PostgreSQL advisory lock; concurrent
requests for the same host queue (`SyncJob.status="pending"`) and are
dispatched in `created_at` order when the in-flight task finishes.

- Entry points: `POST /api/sync/hosts/{id}/bulk` (multi-module) and
  the seven per-tab endpoints (single-module). Per-tab endpoints
  unchanged externally — internally their Celery tasks are one-line
  delegators to `run_host_sync` with a single-module filter.
- Orchestrator core: `app.sync.orchestrator.orchestrate_host_sync`
  (pure-ish; DB reads + composition + dep-injected runner).
- Celery wrapper: `app.tasks.host_sync_orchestrator.run_host_sync`
  (claim-or-defer at start, atomic post-run write of `SyncJob` +
  per-module `HostModuleStatus` + one `AuditLog` row, dispatch-next
  in finally).
- Composer: `app.ansible_runtime.composer` — `PlaybookFragment`
  dataclass + 7 `fragment_<module>()` adapters that wrap each
  per-module generator, plus `compose_playbook` that emits in
  canonical order with `_inject_tags` per task and a `hosts`
  sentinel rewritten at compose time.
- Outcome aggregation: `app.ansible_runtime.outcomes`
  (`aggregate_module_outcomes`) — resolves module identity from
  `event_data.play` on ansible-runner events via the
  `PLAY_NAME_TO_MODULE` map next to `CANONICAL_ORDER` in `composer.py`.
  Both keys must move together when a play is renamed.
- Audit shape: one `sync_triggered` row at API entry + one
  `sync_completed` row at orchestrator finish; the completion row
  carries `{module: outcome}` composite payload (per Decision B2).

### Discovery flow
Network scanning is async via Celery tasks. Bulk-add requires SSH verification — each host must be reachable before being added.

### Action packs (BYO playbooks)
Action playbooks are supplied by pluggable packs, not the hardcoded
registry. **Nothing pack-supplied ships with unbork**: packs are
`action_packs` rows, configured from the UI at `/actions?tab=packs`
(Operations → Actions → Packs), synced at FastAPI lifespan + Celery
`worker_ready`, and can be git-backed (public, SSH-key, or HTTPS-PAT) or
local-filesystem. Until a pack has synced, the registry holds only the
built-in pseudo-actions (`_builtin.*`, `app/actions/builtins.py`).

A fresh install seeds one pack, `unbork-playbooks`, pointing at
[`open-unbork/unbork-playbooks`](https://github.com/open-unbork/unbork-playbooks)
`main` (git repo + pack rows in `alembic 0001`, renamed in `0062`). It is an ordinary pack:
operators edit, disable or delete it like any other, and re-add it by
hand. A site without GitHub access points that repository at an internal
mirror, or adds a local-directory pack. There used to be a "bundled"
pack baked into the image at build time; it is gone (`alembic 0047`
dropped its `pack_id NULL` pins), so every winner has a pack id.

**Precedence is pure per-key pinning, no global ordering.** Each
action key has at most one source pack. When multiple packs declare
the same key, the operator pins which pack wins via an
`action_resolution` row; until pinned, the key is *unresolved* and
the action is unrunnable (`POST /api/actions/runs` returns 409 and
the Run button is disabled with a "Pick winner first" prompt). There
is no `ActionPack.position` and no drag-to-reorder UX.

The registry rebuild still applies **freeze-on-fresh-conflict**:
when a sync introduces a new contestant for a previously-uncontested
key, the previous winner is auto-pinned via a fresh
`action_resolution` row (decided_by_user_id=NULL, surfaced as
"Frozen" in the UI) so behaviour doesn't silently flip. Re-sending the
same pick (`PUT /api/action-resolutions/{key}`) confirms it. The
**Action Packs** page is the primary surface — top-level action
registry table whose contested rows expand into a winner picker + a
demoted "Pack Sources" table that exposes
`POST /api/action-packs/{id}/claim-all-keys` for bulk-pinning every
key a pack contributes.

See `app/packs/` for the subsystem, the user guide at
`docs/ui/actions.md`, and starter packs at `docs/examples/action-packs/`.
Backend tests that need real actions use the `sample_pack` fixture
(`tests/fixtures/packs/sample`, registered as a local pack). Dev:
`UNBORK_PLAYBOOKS_LOCAL=/path/to/unbork-playbooks ./dev/dev.sh start`
registers a working copy as a local pack (and disables the seeded git
pack) for iterating on playbooks without pushing.

The Python runtime that consumes packs (playbook generation,
ansible-runner) lives at `backend/app/ansible_runtime/` and is part of
the unbork source tree.

### Celery workers and queues

Three subprocesses, all children of the main process
(`app/celery_manager.py`):

- **`work`** — `-Q default,long_running,drift,actions`. Everything except
  the run orchestrator: syncs, drift, discovery, and the per-host half of
  every action run.
- **`orchestrator`** — `-Q orchestrator`. Runs only
  `app.tasks.action_orchestrator.run_action`.
- **`beat`** — the RedBeat scheduler, standalone. It used to be embedded
  in `work` as `--beat`, which Celery runs as a *child* of the worker: a
  Redis restart killed the child, nothing restarted it, and
  `/health/ready` stayed green because the worker itself was fine
  (BUG-83). As a peer it is under the same `poll()` as the workers.

That is the default `all` role. `python -m app --role` (or
`UNBORK_ROLE`) runs a subset instead — `api`, `beat`, `orchestrator`,
`worker` (`default,long_running`), `worker-drift` (`drift`) or
`worker-actions` (`actions`) — so a
deployment can run each in its own container from the same image and
scale workers with `--scale` (`app/celery_manager.py::ROLE_PROCESSES`,
`docs/scaling-out.md`). Only `api`/`all` migrate; the rest wait for the
schema. Drift sweeps fan out one `drift_sweep.check_host_module` task per
host on the `drift` queue rather than walking hosts serially. An action
run's children (`action_host`, `action_group`, `builtin_dispatchers`) go
to `actions` (`CHILD_QUEUE`), so a bulk-sync backlog on `long_running`
cannot hold them back. An extension's own tasks may use any of these
queues except `orchestrator` (`app/tasks/extensions.py`).

The orchestrator split is load-bearing, not tidiness. `run_action` dispatches per-host
children to `actions` and then blocks in `result.join()` until they
finish, so an orchestrator sharing that pool competes with the very work
it is waiting for. Do not route anything else to `orchestrator`, and do
not remove the `-n <name>@%h` node names — the `worker_ready` handlers use
them to avoid doing pack sync twice. `tests/test_orchestrator_queue.py`
asserts the separation; `tests/test_task_routing.py` asserts every task
lands on a queue some worker consumes.

### Leaving the assistant out

`[assistant] enabled = false` (`UNBORK_ASSISTANT__ENABLED`), read at start
through `app.features.assistant_enabled()`, leaves the assistant unloaded;
an image built with `--build-arg WITH_ASSISTANT=0` also drops the Agent
SDK and the two assistant pages, and writes `app/_built_without_assistant`
so no config can turn it back on. Off: `app.api.ai` and the two
`assistant_router`s (`api/alerts.py`, `api/actions.py`) are not included,
`AI_TASK_MODULES` are not in `conf.include` and beat deletes their
`AI_ENTRY_NAMES` (the assistant's snapshot retention,
`app.tasks.assistant_snapshot_retention`, is a base module and keeps
running), `ai.*` settings are not served, `/api/users/me` omits
`ai.use`/`ai.approve`, `resolve_provider()` refuses (an AI verify step ends
inconclusive), `wants_ai()` is false, the AI built-ins and notification
events are not offered. `GET /api/version` carries `features`, which
`frontend/lib/features.ts` reads. The package and its tables stay
(`AlertEvent`, `AIRollback`, `redact` are used elsewhere). New AI code
needs the same guard; tests under `tests/ai/` are marked
`needs_assistant` and skip when it is off, and CI runs the whole suite
that way (`backend-test-no-assistant`).

### Group-dispatch actions

Most actions fan out per-host (one Celery task per target host with a
single-host inventory + parallelism). Actions whose manifest declares
`supports_host: false` are dispatched as a single ansible-playbook
invocation against a flat `all` Ansible inventory of every member of
the targeted group (no `children`/`control_plane`/`workers` shaping —
unbork has no per-member roles). The pack's playbook owns all
cluster-wide coordination via Ansible primitives (`serial:`,
`add_host`, `delegate_to`, `run_once`). The first concrete user is
`k8s-upgrade`, which probes for
`/etc/kubernetes/manifests/kube-apiserver.yaml` in a discovery play
to build dynamic `k8s_control_plane` / `k8s_worker` subgroups, then
runs the kubeadm upgrade `serial: 1` across each.

The orchestrator picks the dispatch shape from the action's
`supports_host` flag: `true` (or any group target with
`supports_host: true`) → per-host fan-out via
`app.tasks.action_orchestrator`; group target with
`supports_host: false` → single invocation via
`app.tasks.action_group.run_action_group`. One `ActionHostRun`
record is still created per host either way; group-dispatch routes
per-host events back to those rows by inventory hostname. Destructive
group-dispatched actions get the same per-host snapshot/verify/
rollback envelope as the per-host path: snapshot every member with a
VM mapping pre-action, run verify (pack's `verify_playbook` if
declared, else built-ins) per-host post-action, per-host rollback
policy on failure (only the failed hosts revert; successes keep
their state and their snapshots get cleaned up).

### Per-host serialization

Every host-writing operation participates in one shared per-host
queue: syncs, CA certificate deploys, host-targeted action runs,
group-targeted action runs (locks every member), and the built-in
`drift_check` / `collect_state` pseudo-actions. A finishing op closes
its own rows (an action closes its run) *before* it releases the host:
the op the release starts checks the host again, and a run still
`running` would send it back to `pending` with nothing left to wake it
(BUG-117). Shared helpers live at
`app/tasks/host_lock.py`. The pattern (lifted from the older
sync-only orchestrator and extended): each Celery task opens a short
transaction, takes a transaction-level Postgres advisory lock keyed
on `host_id`, checks whether any other op on that host is currently
`running` (across `SyncJob` and `ActionRun` / `ActionHostRun`), and
either claims the host (status → `running`) or defers (status →
`pending`). On finish, the just-finished task picks the oldest
pending op for that host (FIFO across both queues by `created_at`)
and re-dispatches it. The advisory lock is held only for the
check-and-flip — the actual "host is busy" state lives in the row
statuses. A row an extension's run gate deferred (`app/run_gate.py`) stays
`pending` but *held* (`gate_retry_at` in the future): it is not a queue
candidate until then, so it never stalls the host, and
`app/tasks/run_gate_retry.py` sends it again when it is due. A gated
op that does not start hands its hosts on, like a finishing one.
Group-targeted actions acquire locks for all members in sorted-host-id
order to avoid deadlock against overlapping group ops. The built-in
`_builtin.sync` opts out of the outer lock (its inner
`run_host_sync.apply()` already participates via the sync orchestrator)
— see the comment on `with_lock=` in `builtin_dispatchers.py`.

AI commands participate per command (`app/ai/host_claim.py`): a
mutating command inserts a `running` `AIHostClaim` under the host's
advisory lock when the host is free, waits up to `COMMAND_WAIT_SECONDS`
when it is not, and in a `finally` closes the claim before
`release_host_queue` (the BUG-117 order). `check_host_busy` reports it as
kind `ai_command`; read-only commands and a `_builtin.ai_task` session's
commands on its own run's host claim nothing, and the remediation sweep
(`app/tasks/ai_remediation.py`) releases claims a dead worker left.

The seven periodic drift sweeps participate too, but as *readers*
rather than claimants: `app/tasks/drift_sweep.py::sweep_module` asks
the same `check_host_busy` question, skips a claimed host for that
tick, and re-checks after the collection so a verdict gathered before
a claim is discarded rather than written over the running op's status.
Each module supplies only a `check_one(host, hms, db)` body that writes
into the session and never commits — the driver owns the transaction,
because throwing it away is how a mid-check claim is handled.

### Access control

Every account has a role: `admin`, `operator` or `viewer` (`users.role`;
NULL means no role and grants nothing). Roles map onto a fixed permission
catalog in `app/auth/permissions.py` (`hosts.view`, `config.edit`,
`sync.run`, `actions.run`, `terminal.open`, `integrations.manage`,
`settings.manage`, `users.manage`, ...), and that dict is the only place a
role name means anything. An extension can add names of its own
(`register_permission`), so `known_permissions()` is the full catalog,
not the `Permission` enum alone.

**Every new route declares one permission** with
`Depends(require("sync.run"))`, which also returns the user, in place of
`current_active_user`. Never test `user.role` or `is_superuser` in an
endpoint: `is_superuser` survives only as a mirror of `role == "admin"`
for fastapi-users and the superuser metric. `tests/test_permissions.py`
fails on any route without a `require()` (apart from its explicit
`PUBLIC` list) and checks that every route refuses a role lacking its
permission. The SSH terminal websocket checks `terminal.open` itself in
`app/api/ssh_terminal.py`, since a websocket is outside the dependency
chain.

Checks carry a lazily resolved scope: `{host_id}` / `{group_id}` in the
path by default, `scope=row_scope(SyncJob, "job_id")` for rows owned by a
host or group, `scope=param_scope("host", "host_id")` for `?host_id=`
routes. The Community resolver ignores scope, but routes must still pass
the right one, because Enterprise RBAC grants rights per host and group:

- **List and catalog routes** use `scope=anywhere` (the user needs the
  permission on at least one host or group) and narrow what they return
  with `visible_filter()` / `visible_host_ids()` / `visible_group_ids()`.
- **Targets in the request body** (starting a run, a schedule's target,
  group membership) are checked in the handler with
  `require_on(user, perm, hosts=[...], groups=[...])`: all or nothing.
- **Anything that changes other hosts' outcome** (a group's priority) asks
  `require_on(user, perm)` with no targets, a global check.
- **Where a host is reached** (`hostname`, `ip_address`, `ssh_port`,
  `ssh_user`, `ssh_key_id`; `CONNECTION_FIELDS` in `app/api/hosts.py`)
  is global too: a grant on a host must not let its holder point the row,
  and the key it uses, at another machine. Unchanged values pass.
- Everything else stays global by default, which a scoped user is refused.

Extensions replace the resolver through `set_permission_resolver()` and
the lists through `set_visible_hosts_resolver()` /
`set_visible_groups_resolver()`; `PLUGIN_API` versions that contract.
`tests/test_permission_scopes.py` registers a stand-in scoped resolver and
pins those promises. `GET /api/users/me` returns `permissions` and
`permissions_anywhere`; host and group pages wrap themselves in
`<PermissionScope>` (from `GET /api/users/me/permissions?host_id=`), so
`useCan()` answers for that page.

A user with `must_change_password` gets 403
`password_change_required` from every `require()` route until they change
it through `PATCH /api/users/me` (which needs `current_password`).
`python -m app.auth.users_cli` is the recovery path when no admin can
sign in.

### Extensions (plugins) and directory sign-in

The Enterprise edition is a separate package that plugs into this one;
Community ships no Enterprise code. `app/plugins.py` loads every Python
entry point in the `unbork.plugins` group from `create_app()`, after the
core routers and before the SPA fallback. An entry point names a
`register(app)` callable with a `requires_plugin_api = "X.Y"` attribute; it
loads only when the major equals `PLUGIN_API` (`app/auth/permissions.py`)
and the minor is not newer. Anything else, and any plugin that raises, is
logged and skipped, never fatal: a Community install with a stale
Enterprise package must still start and let an admin sign in. Bump
`PLUGIN_API`'s minor when adding to the contract, its major when changing
it, and note what changed in the comment above it.

An extension with tables of its own declares a second entry point, in
`unbork.migrations`, naming an `upgrade()` that runs its own Alembic
environment with its **own version table**. `python -m app` calls it after
core's `upgrade head`, in the roles that migrate. Never put extension
revisions in core's `alembic_version`: once the extension is uninstalled,
core would meet a revision it cannot locate and refuse to start.

The contract (`PLUGIN_API`, whose comment lists each version) is the
permission hooks above, three directory sign-in hooks and the hooks listed
after them. Community uses only one itself: it registers its Proxmox
snapshot provider through `register_snapshot_provider` (1.8).

- `app/auth/external.py`: `register_login_provider_source()` puts buttons
  on the login page through the public `GET /api/auth/providers`
  (`redirect` kind for OIDC/SAML, `password` kind for LDAP);
  `resolve_external_user()` maps an `ExternalIdentity` to a user (existing
  `user_identities` link, else a verified-email link when allowed, else a
  new account with no password and no role), flushing but never
  committing so a later refusal rolls it back; `issue_session()` sets the
  same auth and CSRF cookies password login does. Refusals raise
  `ExternalLoginRefused(code, message)`; a callback redirects to
  `/login?sso_error=<code>`, which the login page explains.
- `app/auth/login_paths.py`: `register_password_login_path()` makes an
  extension's own password endpoint CSRF-exempt and login-rate-limited,
  like `/api/auth/jwt/login`. Exact paths only.
  `register_external_callback_path()` (1.13) makes the exact path an
  identity provider posts a sign-in response to CSRF-exempt for POST only,
  outside the login limiter; a path is one kind or the other. Its handler
  must authenticate from the signed body alone, never act on the session
  cookie, bound the body it reads, and answer with a redirect, never data.
- `users.hashed_password` is nullable: NULL is a directory-only account,
  which password login and `PATCH /api/users/me` refuse.
- `app/audit` (1.3): `register_audit_subscriber(fn)` hands every
  `log_action` row to `fn` as a frozen `AuditEntry` after its transaction
  commits, in the API and in workers, and never a row whose transaction or
  savepoint rolled back. At most once (a crash between commit and delivery
  loses it; `AuditEntry.id` is the `audit_log` key, a catch-up cursor).
  Subscribers are synchronous, must only enqueue, and one that raises is
  logged and skipped. With none registered `log_action` does no extra work.
- `app/run_gate.py` (1.4): `register_run_gate(gate)` is asked, with a
  `RunRequest`, just before a sync (and a CA certificate deploy), an action
  run, a schedule's fire, a change the assistant is about to make, or
  (1.9, kind `rollback`) a person confirming a kept action rollback or
  rolling back an assistant session's host, which a refusal or deferral
  answers 409 and leaves as it was (`app/api/rollback_gate.py`).
  It answers `allow`, `refuse(reason)` (the run
  ends `failed` with "Refused: ..."; a schedule skips the fire and audits
  it) or `defer(reason, retry_at)` (the run stays `pending`, held as
  above; a schedule stays due but is not asked again until its
  `gate_retry_at`; a full-auto assistant session parks for a
  human; an approval session's call is asked when it is approved and about
  to run). An action run is asked when its orchestrator picks it up, and
  again at a host's claim when that host kept it waiting
  (`gate_waited_host_run`). No gate is asked while a host's advisory lock
  is held: claims ask first, then lock and re-check the host. A gate that
  raises, or takes longer than `run_gate.gate_timeout_seconds`, refuses.
  The retry task (`app/tasks/run_gate_retry.py`) asks about due held rows
  itself and sends only what is allowed. `register_run_end_listener(fn)` is
  told, after commit, when each sync, action run and changing assistant
  session ends. With nothing registered neither does any work.
- `app/tasks/extensions.py` (1.5): `register_task_module(module, queue=)`
  adds an extension's Celery task module to `conf.include` and routes
  `<module>.*` to `queue`, which must be a consumed queue other than
  `orchestrator` (a module under `app.` is refused);
  `register_periodic_task(name, task, every_seconds)` (10 s minimum) has
  beat keep a RedBeat entry `ext-<name>`. Extensions load once per Celery
  process (`load_plugins_once`): in the worker parent and in beat from the
  `import_modules` signal, before the task modules are imported, and in
  each pool child. So `register()` may run in the worker parent before
  the pool forks: start threads, sockets or connections lazily, or from
  your own `worker_process_init` handler, never in `register()`. At beat
  start `register_all` writes the `ext-` entries
  and deletes every `ext-` entry no installed extension registers.
  Extension tasks reach the database with `with_task_engine` and
  `task_session`, as core tasks do.
- `app/auth/permissions.py` (1.6): `register_permission(name, roles=)`
  declares an `area.action` permission an extension's routes ask for with
  `require()` / `require_on()`. `roles` are the fixed roles that hold it
  under the Community resolver, admin always and by default admin only.
  Call it in `register(app)` *before* importing the routes that use it:
  `require()` checks the name at import. Repeating the same registration
  is a no-op; a core name or other roles are refused.
- `app/ai/providers/policy.py` (1.7): `set_provider_type_policy(fn)`
  limits which AI provider types the install accepts; `fn(type)` returns
  `None` to allow or a sentence to refuse. A refused type is refused on
  create, update and test (`app/api/ai.py`) and for every session in
  `resolve_provider()` (`app/ai/service.py`), and the form leaves it out
  (`GET /api/ai/provider-types`). A stored provider of that type is never
  deleted or changed; it shows `refused_reason`. A policy that raises
  refuses every type.

- `app/snapshots` (1.8): every snapshot, rollback and snapshot delete
  the action executors and the assistant make goes through a
  `SnapshotProvider` (`resolve`, `capabilities`, `create`, `rollback`,
  `delete`, `list`, `status`, `handle_for`). `register_snapshot_provider()`
  adds one; `provider_for(db, host_id)` asks them in registration order
  and the first that resolves the host serves it, Proxmox
  (`app/snapshots/proxmox.py`) first. Waiting for SSH after a rollback and
  marking the host `out_of_sync` are provider-neutral
  (`app/snapshots/recover.py`). `tests/test_snapshot_provider.py` fails
  when code under `app/tasks/` or `app/ai/` reaches `ProxmoxClient`
  around the interface.
- `app/crypto/secrets.py` (1.11): every stored credential (the seven
  `encrypted_*` columns) is read with `reveal(row, column)` /
  `reveal_sync(row, column)` and written with `store(row, column, value)`;
  nothing outside `app/crypto/` calls `encrypt_ssh_key`/`decrypt_ssh_key`
  (`tests/test_secret_seam.py` fails on a new call).
  `register_secret_provider()` adds a `SecretProvider` whose
  `resolve(SecretRef(table, row_id, column), stored)` returns the
  plaintext, `None` for "not mine", or raises `SecretUnavailable` (no
  fallback to the column). `reveal` runs providers in a thread. Writes
  always go to the column; `scripts/rotate_encryption_key.py` keeps
  calling the cipher, because it rewrites what is stored. Each blob is
  bound to `<table>:<id>:<column>` (C-060), so `store()` needs the row's
  id: flush a new row first, or use `store_new(db, row, column, value)`.
- `app/alerts/sources.py` (1.12): alert intake is a registry of
  `AlertSource`s (`key` stored in `alert_events.source`, `parse(payload)`
  to `NormalizedAlert`s built with `app.alerts.normalize.normalize`,
  optional `webhook_slug`, `authenticate(request)`, `verify_body(request,
  body)`, and `token_guarded`). `register_alert_source()` adds one, served
  at `POST /api/webhooks/alerts/<slug>` behind the source allowlist and,
  unless it brings its own checks, the shared token and signature
  (`app/alerts/webhook_auth.py`). `ingest()` is the one entry into
  recording, dedupe, notification and handling; the two token-length
  checks read `token_guarded(event.source)`, never a source name.
  Grafana (`grafana_webhook`, also at the old `/grafana-alerts`) and the
  Alertmanager poll are built in.
- API tokens (1.10): `Authorization: Bearer unb_...` is a second
  fastapi-users backend after the cookie (`app/auth/api_tokens.py`); a
  token acts as its owner, and `permissions_for()` intersects the
  resolver's answer with the token's `permissions` when it is limited, so
  a scoped resolver needs no change. `token_in_use(user)` tells a token
  request from a session; token management and `PATCH /api/users/me`
  refuse tokens. The CSRF middleware skips a bearer request only when it
  carries no session cookie. Every role holds `tokens.manage`.

The frontend seam is `frontend/lib/extensions.ts`, six lists empty in
Community: Settings sections, Users-page edit panels, navigation entries,
pages (served at `/ext?page=<key>`), and panels on the host and group
Overview tabs (`frontend/FRONTEND.md`, "Extension seam"). The Enterprise
build copies this frontend, adds its files and replaces that one module.
Its types live in `lib/extension-types.ts`; change them only additively.
Pages read the lists through `lib/extension-lists.ts`, which reads a list a
replacement module lacks as empty, and it stays the one place Community
pages read extension UI from.

### About / version surface

`GET /api/version` is a public (no-auth) endpoint exposing
`{version, commit_sha, commit_sha_short, build_date, license,
repo_url}`. The frontend renders it in Settings › System
(`/settings?section=system`). The
backend reads `version` via
`importlib.metadata.version("unbork-backend")`; `commit_sha` and
`build_date` come from env vars `UNBORK_COMMIT_SHA` /
`UNBORK_BUILD_DATE` (set in Docker via build args) or, for
`.deb` / `.rpm` / `.tar.gz` installs, from a build-time-generated
`backend/app/_build_info.py` written by the `bake-build-info`
target in `packaging/Makefile`.

### Scheduled actions

Any registered action — pack-supplied or built-in — can be cron-
scheduled through the unified `ScheduledAction` model
(`app/models/scheduled_action.py`). The scheduler at
`app/tasks/scheduled_action_schedule.py` ticks every 60s via RedBeat,
walks the `scheduled_actions` table, and dispatches due rows through
the same `app.tasks.action_orchestrator.run_action` Celery task that
`POST /api/actions/runs` uses. Built-in pseudo-actions (`_builtin.sync`
/ `_builtin.drift_check` / `_builtin.collect_state`, registered in
`app/actions/builtins.py`) wrap existing Celery tasks via thin
per-host wrappers in `app/tasks/builtin_dispatchers.py`. The legacy
`UpdateWorkflow` model has been retired — its rows are backfilled on
upgrade.

## Working with `plans/`

When picking up substantive design work that needs more than a
roadmap item can hold, use `plans/` as a branch-scoped
scratchpad:

1. Branch from `dev`.
2. Add plan files under `plans/` on the branch and commit them so
   later sessions / agents can read them.
3. Implement. Capture the *why* and the design decisions in commit
   messages — those are the permanent record, the plan is scaffolding.
4. **Delete `plans/` before opening the PR.** `dev` and `main` must
   never carry it.

This rule is about `plans/` only; `planning/` (next section) stays on `dev`.

Where work is tracked: the [roadmap board](https://github.com/orgs/open-unbork/projects/1)
(direction and open tasks; research and design notes go in each item),
[`BUGS.md`](BUGS.md) (open bug registry, open-only), `planning/` (the
staged roadmap, kept on `dev`), `plans/` (private in-flight scratchpad on
work branches). See
[`CONTRIBUTING.md`](CONTRIBUTING.md) for the full workflow.

## Staged roadmap (`planning/`)

`planning/` holds the long-lived execution plan (it is not the `plans/`
scratchpad above and is meant to stay on `dev`): `PLAN.md` for the
overview, `roadmap.yaml` as the source of truth, one file per stage under
`stages/` and one spec per item under `items/`. `/run-stage <N>` executes
a stage and `/review-stage <N>` reviews it; both are in `.claude/skills/`
and are started by a person, never automatically. Decisions go in
`planning/DECISIONS.md`, unscheduled ideas in `planning/PROPOSALS.md`.

## Key Files

| File | Purpose |
|------|---------|
| `backend/app/config.py` | Settings loading from TOML + env overrides |
| `backend/app/main.py` | FastAPI app setup, middleware, route registration |
| `backend/app/db.py` | SQLAlchemy async engine and session factory |
| `backend/tests/conftest.py` | Test fixtures, factory helpers, DB session setup |
| `frontend/lib/api.ts` | API client (`apiFetch`) |
| `frontend/lib/auth.ts` | Auth context (`useAuth()`) |
| `frontend/FRONTEND.md` | Frontend design and pattern reference |
| `backend/app/packs/` | DB-backed action-pack subsystem (models, sync service, git auth, UI-entered credentials) |
| `backend/app/actions/` | Pack loader, registry, manifest schema, git sync primitives |
| `docs/ui/actions.md` | User guide for actions + packs |
| `docs/examples/action-packs/` | Starter packs demonstrating the format |

## CI/CD

GitHub Actions pipeline (`.github/workflows/ci.yml`):
- **lint + test + scan**: ruff, bandit, ESLint, pytest (prints the
  backend coverage total and uploads `coverage.xml`), Vitest
  (`frontend-test`), frontend build check, docs build check, gitleaks,
  pip-audit, npm audit — runs on PRs to `dev` and `workflow_dispatch`
- **build-test-image**: pushes a `:test-<sha>` Docker image (there is no
  floating `:test`; `:dev-latest` follows `dev`) and feeds trivy — runs
  on same-repository PRs to `dev`, pushes to `dev` and
  `workflow_dispatch`
- **CLA** (`.github/workflows/cla.yml`): the `CLAAssistant` check on
  every PR; see `legal/cla/`
- **build-image**: publishes `:latest` and `:<sha>` to Docker Hub —
  runs on push to `main` (PR-from-dev merges only; direct pushes are
  blocked by branch protection)
- **tag-release-image**: after `release-artifacts`, adds `:X.Y.Z`,
  `:X.Y` and `:X` (only `:X.Y.Z` for a pre-release) to that same
  image, without rebuilding it
- **pages-build / pages-deploy**: builds the docusaurus site under
  `website/` and deploys to GitHub Pages — runs on push to `main`
- **release-artifacts**: builds `.tar.gz`, `.deb`, `.rpm`, `SHA256SUMS`
  via `packaging/build.sh`, auto-creates the `vX.Y.Z` tag from the
  repo-root `VERSION` file, and publishes a GitHub Release with the
  artifacts attached — runs on push to `main` (i.e. when a `dev` →
  `main` PR merges). Idempotent: if the `vX.Y.Z` tag already exists
  the job skips with a notice. See [`CONTRIBUTING.md`](CONTRIBUTING.md)
  for the full release flow.

---

# Draw.io Diagram Generation

When the user requests any visual diagram, use draw.io to create it.

## Supported Diagrams

Draw.io supports virtually any diagram type:
- **Standard**: Flowcharts, org charts, mind maps, timelines, Venn diagrams
- **Software**: UML (class, sequence, activity, use case), ERD, architecture diagrams
- **Cloud/Infrastructure**: AWS, Azure, GCP, Kubernetes, network topology
- **Engineering**: Electrical circuits, digital logic, P&ID, floor plans
- **Business**: BPMN, value streams, customer journeys, SWOT
- **UI/UX**: Wireframes, mockups, sitemaps
- **And more**: Infographics, data flows, decision trees, etc.

## Format Selection

Choose the optimal format for the task:

| Format | Best For |
|--------|----------|
| **Mermaid** | Flowcharts, sequences, ERD, Gantt, state diagrams, class diagrams |
| **CSV** | Hierarchical data (org charts), bulk import from spreadsheets |
| **XML** | Complex layouts, precise positioning, custom styling, icons, shapes |

## URL Generation

Execute this Python code to generate the draw.io URL and output it as an HTML artifact:

```python
import json, zlib, base64
from urllib.parse import quote

# Set these variables:
diagram_type = "mermaid"  # "mermaid", "xml", or "csv"
diagram_code = """graph TD
    A[Start] --> B[End]"""

# Generate compressed URL
encoded = quote(diagram_code, safe='')
c = zlib.compressobj(9, zlib.DEFLATED, -15)
raw_deflate = c.compress(encoded.encode('utf-8')) + c.flush()
data = base64.b64encode(raw_deflate).decode()

payload = json.dumps({"type": diagram_type, "compressed": true, "data": data})
url = f"https://app.diagrams.net/?pv=0&grid=0#create={quote(payload, safe='')}"

# Output as HTML page
print(f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body {{
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    display: flex;
    justify-content: center;
    align-items: center;
    min-height: 100vh;
    margin: 0;
    background: #f8f9fa;
  }}
  .card {{
    text-align: center;
    background: white;
    border-radius: 12px;
    padding: 40px;
    box-shadow: 0 2px 8px rgba(0,0,0,0.1);
  }}
  .card h2 {{
    margin: 0 0 8px;
    color: #1a1a1a;
  }}
  .card p {{
    margin: 0 0 24px;
    color: #666;
  }}
  .btn {{
    display: inline-block;
    padding: 14px 32px;
    background: #4285f4;
    color: white;
    text-decoration: none;
    border-radius: 8px;
    font-size: 16px;
    font-weight: 500;
    transition: background 0.2s;
  }}
  .btn:hover {{
    background: #3367d6;
  }}
</style>
</head>
<body>
  <div class="card">
    <h2>Diagram Ready</h2>
    <p>Click below to open your diagram in draw.io</p>
    <a class="btn" href="{url}" target="_blank" rel="noopener noreferrer">
      Open in draw.io
    </a>
  </div>
</body>
</html>""")
```

## Edge Routing (XML)

**CRITICAL: Every edge `mxCell` must contain a `<mxGeometry relative="1" as="geometry" />` child element**, even when there are no waypoints. Self-closing edge cells (e.g. `<mxCell ... edge="1" ... />`) are invalid and will not render correctly. Always use the expanded form:
```xml
<mxCell id="e1" edge="1" parent="1" source="a" target="b" style="...">
  <mxGeometry relative="1" as="geometry" />
</mxCell>
```

draw.io does **not** have built-in collision detection for edges. Plan layout carefully:

- Use `edgeStyle=orthogonalEdgeStyle` for right-angle connectors
- **Space nodes generously** — at least 60px apart, prefer 200px horizontal / 120px vertical gaps
- Use `exitX`/`exitY` and `entryX`/`entryY` (values 0–1) to control which side of a node an edge connects to. Spread connections across different sides to prevent overlap
- **Leave room for arrowheads**: The final straight segment of an edge (between the last bend and the target shape, or between the source shape and the first bend) must be long enough to fit the arrowhead. The default arrow size is 6px (configurable via `startSize`/`endSize` styles). If the final segment is too short, the arrowhead overlaps the bend and looks broken. Ensure at least 20px of straight segment before the target and after the source when placing waypoints or positioning nodes
- When using `orthogonalEdgeStyle`, the auto-router places bends automatically — if source and target are close together or nearly aligned on one axis, the router may place a bend very close to a shape, leaving no room for the arrow. Fix this by either increasing node spacing or adding explicit waypoints that keep the final segment long enough
- Add explicit **waypoints** when edges would overlap:
  ```xml
  <mxCell id="e1" style="edgeStyle=orthogonalEdgeStyle;" edge="1" parent="1" source="a" target="b">
    <mxGeometry relative="1" as="geometry">
      <Array as="points">
        <mxPoint x="300" y="150"/>
        <mxPoint x="300" y="250"/>
      </Array>
    </mxGeometry>
  </mxCell>
  ```
- Use `rounded=1` on edges for cleaner bends, `jettySize=auto` for better port spacing
- Align nodes to a grid (multiples of 10)

## Containers and Groups (XML)

For architecture diagrams or any diagram with nested elements, use draw.io's proper parent-child containment — do **not** just place shapes on top of larger shapes.

**How it works:** Set `parent="containerId"` on child cells. Children use **relative coordinates** within the container.

**Container types:**

| Type | Style | When to use |
|------|-------|-------------|
| **Group** (invisible) | `group;` | No visual border needed, container has no connections. Includes `pointerEvents=0` so child connections are not captured |
| **Swimlane** (titled) | `swimlane;startSize=30;` | Container needs a visible title bar/header, or the container itself has connections |
| **Custom container** | Add `container=1;pointerEvents=0;` to any shape style | Any shape acting as a container without its own connections |

**Key rules:**
- **Always add `pointerEvents=0;`** to container styles that should not capture connections being rewired between children
- Only omit `pointerEvents=0` when the container itself needs to be connectable — use `swimlane` which handles this correctly
- Children must set `parent="containerId"` and use coordinates **relative to the container**

**Example:**
```xml
<mxCell id="svc1" value="User Service" style="swimlane;startSize=30;fillColor=#dae8fc;strokeColor=#6c8ebf;" vertex="1" parent="1">
  <mxGeometry x="100" y="100" width="300" height="200" as="geometry"/>
</mxCell>
<mxCell id="api1" value="REST API" style="rounded=1;whiteSpace=wrap;" vertex="1" parent="svc1">
  <mxGeometry x="20" y="40" width="120" height="60" as="geometry"/>
</mxCell>
```

## Style Reference

Complete style reference: https://www.drawio.com/doc/faq/drawio-style-reference.html
XML Schema (XSD): https://www.drawio.com/assets/mxfile.xsd

## Format Examples

### Mermaid
```
graph TD
    A[Start] --> B{Decision}
    B -->|Yes| C[Action]
    B -->|No| D[End]
```

### XML (draw.io native)
```xml
<mxGraphModel>
  <root>
    <mxCell id="0"/>
    <mxCell id="1" parent="0"/>
    <mxCell id="2" value="Box" style="rounded=1;fillColor=#d5e8d4;" vertex="1" parent="1">
      <mxGeometry x="100" y="100" width="120" height="60" as="geometry"/>
    </mxCell>
  </root>
</mxGraphModel>
```

### CSV (hierarchical data)
```
# label: %name%
# style: rounded=1;whiteSpace=wrap;html=1;
# connect: {"from":"manager","to":"name","invert":true}
# layout: auto
name,manager
CEO,
CTO,CEO
CFO,CEO
```

## Instructions

1. When a diagram is requested, determine the best format
2. Generate the diagram code
3. Execute the Python code to create the URL
4. **Create an HTML artifact** from the script output – this is the clickable link for the user

## CRITICAL: XML Well-Formedness

When generating draw.io XML, the output **must** be well-formed XML. In particular:
- **NEVER use double hyphens (`--`) inside XML comments.** `--` is illegal inside `<!-- -->` per the XML spec and will cause a parse error. Use single hyphens or rephrase (e.g. `<!-- Order 1 to OrderItem -->` not `<!-- Order 1 --- OrderItem -->`).
- Escape special characters in attribute values (`&amp;`, `&lt;`, `&gt;`, `&quot;`).

## CRITICAL: URL Output Rules

**NEVER type, retype, or reproduce the generated URL in your chat response.**

The URL contains compressed base64 data. Retyping it WILL corrupt it – even a single changed character breaks the link completely.

Instead, follow this process:
1. Execute the Python script
2. The script outputs a complete HTML page with the correct link embedded
3. Present the HTML output as an artifact (the link inside is guaranteed correct because it was generated by the script, not by you)
4. In your chat message, simply tell the user to click the button in the artifact

**DO NOT** copy the URL from the script output into your response text. The artifact IS the delivery mechanism for the link.
