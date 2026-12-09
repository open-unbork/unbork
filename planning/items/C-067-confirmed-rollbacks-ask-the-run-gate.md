# C-067: Confirmed rollbacks ask the run gate

| | |
|---|---|
| Edition | community |
| Source | stage 4 review, D-56 option (a), decided 2026-12-09 (D-57) |
| Tier / score | P1 / 5.0 |
| Stage | 5 |
| Effort | S |
| Autonomy | B |
| Depends on | C-004, C-066 |

## Goal

Confirming a kept rollback reverts the VM, which is a write to the host. An Enterprise maintenance window
(E-003, this stage) that refuses every action run must also be able to refuse or defer that revert.
Stage 4 already refuses it on a protected host (D-56 (b), `api/actions.py::confirm_rollback`).

## Scope

In scope:
- A new `RunRequest` kind, `rollback`, asked in `confirm_rollback` before the compare-and-set, outside
  the host's advisory lock (as C-066 asks every other claim).
- `refuse` answers 409 with the gate's reason, and the row stays `awaiting_confirmation`. `defer`
  answers 409 with the reason and the time. Nothing is held: the person confirms again later.
- Bump `PLUGIN_API`'s minor (a new run kind is an addition to the contract) and note it in the
  comment above it and in `CLAUDE.md`.
- Docs: `docs/ui/actions.md` (confirming a rollback), the extension docs that list run kinds.

Out of scope:
- Declining a rollback: it writes nothing (an owed unquiesce only reopens the host).
- Automatic rollbacks inside a run: the run itself was already allowed.

## Acceptance criteria

- With a gate that refuses `rollback`, a confirm answers 409 with the reason and the task is not sent.
- With no gate registered, confirm behaves as in stage 4.
- An extension built for the previous minor still loads.

## Test plan

- `cd backend && pytest tests/test_rollback_policy.py tests/test_run_gate.py tests/test_plugins.py -q`.
