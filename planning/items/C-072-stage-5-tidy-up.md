# C-072: Stage 5 tidy-up: shared test fixtures, a public rollback surface, one duration format

| | |
|---|---|
| Edition | community |
| Source | proposal PR-44 (stage 5 review, R-9, and leftovers of C-069), accepted by D-58 |
| Tier / score | P3 / 2.0 |
| Stage | 6 |
| Effort | S |
| Autonomy | A |
| Depends on | C-069 |

## Goal
Three readability leftovers, no behaviour change apart from the duration wording below.

## Scope
- `tests/test_rollback_record.py` imports its helpers from `tests/action_fixtures.py`, not from another test module.
- `app/tasks/action_rollback.py` uses a small public surface of `app/tasks/action_host.py` instead of a dozen private helpers.
- `frontend/components/rollback.tsx` uses the shared duration formatter. That changes the string the run page shows for a rollback's duration; the e2e and unit tests that pin it change with it.

## Acceptance criteria
- The suite passes unchanged apart from the moved imports and the duration string.

## Definition of done
- [ ] Tests pass; roadmap and PROGRESS updated.
