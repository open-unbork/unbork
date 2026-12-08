# C-065: Audit host create, edit and delete

| | |
|---|---|
| Edition | community |
| Source | proposed, accepted proposal PR-28 (`planning/PROPOSALS.md`, D-52), scheduled in stage 4 by D-55 |
| Tier / score | P1 / 8.0 |
| Stage | 4 |
| Effort | S |
| Autonomy | A |
| Depends on | none |

## Goal

Creating, editing and deleting a host each write one audit row naming the user, with the
changed fields before and after and no secrets. An audit subscriber (S-001) hears about every
new host.

## Scope

In scope:
- `POST /api/hosts`, `PUT /api/hosts/{host_id}` and `DELETE /api/hosts/{host_id}` in
  `backend/app/api/hosts.py`.
- A helper that C-004 (rollback policy) and C-016 (protected flag) call for their own action
  names, so a host edit never writes two rows for one change.

Out of scope:
- Bulk add from discovery and GitOps imports (they have audit rows or their own path; check and
  note any gap in `BUGS.md` rather than fix it here).
- Fact refresh, firewall detection and rule import (they do not change the host row's settings).

## Context

- `backend/app/api/hosts.py`: create at `@router.post("")` (about line 139), update at
  `@router.put("/{host_id}")` (about 351), delete at `@router.delete("/{host_id}")` (about 451).
  The only `log_action` call is `trust_host_key` (about line 607).
- `CONNECTION_FIELDS` (about line 348) lists the fields that say where a host is reached. They
  belong in the row; `ssh_key_id` is an id, not a secret, and no key material is on `Host`.
- `backend/app/audit/logger.py::log_action(db, action, entity_type, entity_id, user_id,
  before_state, after_state, ip_address)` writes the row inside the caller's transaction.
- Groups, users and SSH keys are audited already; `backend/app/api/groups.py` is the closest
  example of before and after state.

## Implementation steps

1. In `hosts.py`, a small `_audit_state(host) -> dict` with the editable columns (name,
   connection fields, group ids, firewall backend, notes and whatever `HostUpdate` accepts),
   excluding any column that holds secret or key material (read `Host` to confirm none does).
2. Create: `log_action(db, "host_created", "host", host.id, user.id, None, _audit_state(host))`
   before the commit.
3. Update: capture the state before applying, compute the changed keys, and write
   `host_updated` with only those keys in before and after. No row when nothing changed.
   Expose `changed_fields` so C-004 and C-016 can write their dedicated action name
   (`host_rollback_policy_changed`, `host_protection_changed`) for their keys and leave the
   rest to `host_updated`.
4. Delete: `host_deleted` with the full state in `before_state`, written before the row goes.
5. Tests in `backend/tests/test_host_audit.py`: one row per create, edit and delete with the
   expected states; an edit that changes nothing writes none; no field named like a secret
   appears; an audit subscriber registered in the test receives the create entry after commit.

## Acceptance criteria

- Each of the three routes writes exactly one audit row per successful call, naming the user.
- An edit row holds only the changed fields.
- No row is written for a refused or failed request.

## Test plan

- `cd backend && pytest tests/test_host_audit.py tests/test_hosts.py tests/test_audit_subscribers.py -q`.

## Docs and changelog

- `docs/ui/audit.md` (or the audit section that exists): list the three action names.
- `CHANGELOG.md` `[Unreleased]`, Added: "Creating, editing and deleting a host is recorded in the audit log."

## Risks and rollback

- An audit row with a secret in it would leak to SIEM subscribers. Step 1 and its test pin the
  excluded columns. Back out by reverting the commit.

## Definition of done

- [ ] Three routes audited, helper used by C-004 and C-016.
- [ ] Tests green; ruff clean.
- [ ] Docs and `CHANGELOG.md` updated; PR-28 marked done in `PROPOSALS.md`.
- [ ] `planning/roadmap.yaml` status set, one line added to `planning/PROGRESS.md`.
