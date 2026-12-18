# Operations

The Operations zone holds the things that *happen* to the fleet: plans,
drift findings, actions, runs, alerts and the audit trail. The rule the zone is
built on: an operation you start is contextual (every **Plan sync** button
in the app lands here), and an operation that happened is an object with a
URL.

## Plans

![Plan review for the web group](screenshots/plan.png)

**Path:** `/plans`, `/plans?scope=group:<id>&modules=firewall,services`,
`/plans?hosts=1,2,3`

Plan → apply as a screen rather than a dialog. A plan is a scope (a group,
or a hand-picked set of hosts) and a set of modules.

1. **Define** — pick a group or tick hosts, tick the modules (all seven
   sync modules by default; CA certificates are applied by their own action
   and are not part of a plan). **Compute plan** runs the dry run.
2. **Review** — every host in scope gets a row: `+n −n ~n` change counts,
   *no change*, *skipped* (no SSH key — skipped, not failed) or *preview
   failed*. Expand a row for the per-module diff. Each changing host has a
   checkbox; the blast radius, the acknowledgements and the run itself are
   derived from that **selection**, so a partial run is never described with
   the whole plan's numbers. Pre-flight checks on the right: SSH lockout
   prevention, reachability, firewall backend detection, and whether
   rollback is possible. Apply is armed only after ticking every
   acknowledgement and typing the number of hosts that will change.
3. **Apply** — one coalesced playbook per selected host, queued through the
   per-host serialisation so a busy host waits its turn. The screen polls the
   jobs and shows each host's outcome; the global sync tray follows along.
   A job (or an action run) can also wait, or end refused, because an
   installed extension such as a change-window policy said so; its pending
   reason or its error then gives that extension's reason.
4. **Result** — applied / failed / excluded / unchanged / skipped, a card
   per failed host with the error and a jump to the host or the assistant,
   and **Plan the remaining** when hosts were excluded.

The URL carries the definition, so a second pair of eyes can open exactly
the same plan and see the same diff before anyone clicks Apply. **Re-plan**
recomputes; **Discard** starts over.

## Drift

**Path:** `/drift`

What the fleet actually looks like versus what it was told to look like, as
a findings list. A finding is one (host, module) whose last collection
disagreed with desired state; a failed collection is a high-severity
finding of its own. Group by host or by module, filter by severity.

- **Remediate** writes a plan for exactly that host and module (or every
  finding in the panel) — nothing here applies anything directly.
- **Re-check** queues a state collection for the host(s); **Re-check fleet**
  does it for everyone.
- **Inspect** opens the host's Config tab on that module to compare desired
  and effective state.

When drift checking is off on every host the page says so instead of
showing an empty list as good news. See [drift detection](drift-detection.md)
for what a check is and the two `drift_check_enabled` flags.

## Actions

**Path:** `/actions` (`?tab=library|packs|schedules`)

- **Library** — every registered action (pack-supplied; built-ins are not
  listed), its pack, what it does, whether it is destructive, contested
  (*unresolved* — pick a winning pack under Packs first) or re-syncs
  modules afterwards, and how often it has run. **run…** asks for a host or
  group target and then opens the run dialog; **schedule…** opens the
  schedule wizard preselected on the action.
- **Packs** — the pack registry and its sources, with per-key resolution
  when two packs contribute the same action. The former `/action-packs`
  page redirects here. See [Action packs](actions.md#action-packs).
- **Schedules** — cron-driven runs of any action. The former `/schedules`
  page redirects here. See [Scheduled actions](scheduled-actions.md).

## Runs

**Path:** `/runs`

One stream, newest first: sync jobs (applies), action runs, scheduled runs
and state collections, with kind and status filters. A run with a page of
its own (action runs, including scheduled ones) opens it; a sync job opens
its host.

The whole history is there, 50 runs a page by default (25 and 100 are the
other choices, under the pager at the top right). The filters and their
counts cover every run, not only the page, and the page, its size and the
filters are in the address (`/runs?status=failed&page=2`), so a link or a
reload lands on the same rows. The server merges, filters and pages the
stream (`GET /api/activity/runs`).

## Alerts

**Path:** `/alerts` (`?tab=handling`)

Alerts received from Grafana and Alertmanager, and what each one set off:
the action its `unbork_action` label named, an AI investigation, or
nothing. The Handling tab holds the actions alerts may run. See
[Alerts](alerts.md).

## Audit

**Path:** `/audit`

An append-only record of every change made through unbork. Events come
from API writes (hosts, groups and every module's items, Git repositories,
action packs, SSH keys, settings…), sync and action runs (ad-hoc and
scheduled), discovery, assistant commands, and terminal sessions.

Most entries are a plain verb on a typed object — `create`, `update` or
`delete` of a `host_group`, a `package_rule`, a `firewall_rule`, a
`scan_config` (plus `reorder` of a group's firewall rules and `update` of
its `firewall_policy`) —
and the rest name a domain event: `sync_triggered` / `sync_completed` /
`sync_failed`, `scheduled_action.dispatched`, `action_run.started` /
`action_run.cancelled`, `scheduled_action.gate_refused` /
`sync_job.gate_refused` / `action_run.gate_refused` (an installed
extension refused it, with its reason), `gitops.import.firewall`, `ai_command`,
`session_start` / `session_end`, `trust_host_key`.

A change on the Settings page is `setting_updated`, with the setting's key
and its value before and after. Saving the value it already has writes
nothing.

Hosts have their own names: `host_created` (the new host's settings and
groups), `host_updated` (only the fields that changed, before and after,
with the hostname) and `host_deleted` (the settings it had). No SSH key
material is ever in them; `ssh_key_id` names the key.

Every action run has one `action_run.started` entry, written when the run
is created, whose `origin` says where it came from (`api`, `run_now`,
`schedule` or `alert`; `assistant` is reserved for runs the assistant
will start) and whose user is whoever started it
(a schedule's owner for a scheduled run, nobody for an alert). It records
the action, the target and the names of the parameters, never their
values. Cancelling a run writes `action_run.cancelled`.

A host that a run rolled back gets one `action_rollback` entry against
the run: the snapshot restored, when it was taken, when the rollback ran,
the seconds of writes discarded in between, whether memory was restored,
`trigger` (`automatic`, or `confirmed` with the confirming user) and
whether it succeeded. Changing a host's stateful flag or rollback mode
writes `host_rollback_policy_changed`; confirming or declining a kept
rollback writes `action_rollback_confirmed` / `action_rollback_declined`.
Protecting a host or lifting its protection writes
`host_protection_changed`; a sync refused because the host is protected
ends with a `sync_completed` entry whose outcome is `refused_protected`.

Sync events come in pairs: `sync_triggered` (at API entry — records the
operator's intent and the requested `module_filter`) and `sync_completed` or
`sync_failed` (when the orchestrator finishes — a `{module: outcome}` payload
covering every module that ran). One pair per sync job, whether it covered
every module or one.

| Column | Description |
|--------|-------------|
| when | When it happened |
| user | The acting user's email; `system` for events nobody started, like scheduled drift checks |
| action | What happened (`create`, `sync_triggered`, `session_start` …), coloured by kind |
| entity | What it happened to, as type and id (`host group #4`, `ssh session #…`) |
| ip address | Where the request came from |

Each entry also stores the object's state before and after the change
(JSON, secrets scrubbed). The screen lists the entries; the full record is
available from the API (`GET /api/audit-log`).

### Filtering

The search box matches user, entity or IP address; the **from** / **to**
dates and the **action** and **entity** chips narrow further. All of them
apply to the entries loaded so far — **load more** fetches the next 100.

### SSH session transcripts

A `session_start` entry for a terminal session has **view transcript**,
which opens what the operator typed during the session (stdin only — not
the host's output).

### Retention

Entries — and terminal transcripts — older than the retention period are
pruned daily. The period is `logging.audit_retention_days` in
[Settings](settings.md) (default 90 days; `0` keeps them forever).
