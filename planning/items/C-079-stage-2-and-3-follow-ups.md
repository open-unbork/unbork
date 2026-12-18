# C-079: Assistant and packaging follow-ups: install off the event loop, snapshot pruning with the assistant off, fresh backend copy in packages

| | |
|---|---|
| Edition | community |
| Source | proposals PR-31, PR-32 (stage 2 review), PR-34 (stage 3), accepted by D-59 |
| Tier / score | P3 / 2.0 |
| Stage | 7 |
| Effort | S |
| Autonomy | A |
| Depends on | S-009, C-026 |

## Goal
Three leftovers with no change to what users see apart from the fixed behaviour.

## Scope
- PR-31: `build_runner` becomes async and installs Claude Code with `asyncio.to_thread`, so the one session that downloads it does not block the worker's event loop.
- PR-32: the assistant's snapshot retention moves to a base task module, `app.tasks.assistant_snapshot_retention` (renamed from `app.tasks.ai_snapshots`, so the "no `ai_*` module without the assistant" rule still holds); `prune-ai-snapshots` leaves `AI_ENTRY_NAMES`. The RedBeat entry keeps its name and is updated to the new task name at the next beat start.
- PR-34: `packaging/Makefile` copies the backend source in a `copy-backend` target that runs on every build, after removing the previous copy.

## Acceptance criteria
- A test that the install runs off the event loop; the task-module tests list the retention module with the assistant off; `make copy-backend` twice over a staged stale module leaves a copy identical to `backend/app`.

## Definition of done
- [ ] Tests pass; CHANGELOG updated; roadmap and PROGRESS updated.
