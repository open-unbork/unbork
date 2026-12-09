"""Ask again about syncs and action runs an extension's run gate held, once due.

``app.run_gate``: a gate that defers a sync or an action run leaves it
``pending`` with ``gate_retry_at`` set. The host queue skips such a row
until then (``host_lock._not_held``), so it never stalls the host, and
nothing else would wake it: a pending row is otherwise woken only when
another op on its host finishes.

Every minute this task loads the held rows that are due, one query per
table, and asks the gate about each itself (C-066). Only an ``allow``
costs a Celery task: the row is sent through the same dispatch helper the
host queue uses, and its claim asks once more. A ``defer`` writes the new
hold (the gate's ``retry_at``, or a backoff up to 15 minutes when it named
none) and a ``refuse`` ends the row, both without a send. Rows not yet
due are not looked at at all, so a long freeze costs nothing while it
holds. A row whose host is busy by the time it is sent waits as an
ordinary pending row.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from app.db import with_task_engine
from app.tasks import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.run_gate_retry.retry_held")
def retry_held() -> dict:
    return asyncio.run(with_task_engine(_retry_held_async()))


async def _retry_held_async() -> dict:
    from sqlalchemy import func, select, update

    from app.db import task_session
    from app.models.action_run import ActionHostRun, ActionRun
    from app.models.sync_job import JobStatus, SyncJob
    from app.tasks.host_lock import (
        _dispatch_pending_action_run,
        _dispatch_pending_sync_job,
        release_host_queue,
    )
    from app.tasks.run_gate_points import gate_held_run, gate_sync_job

    counts = {"syncs": 0, "action_runs": 0}
    async with task_session() as db:
        # Due by the wall clock, not now(): now() is when the transaction
        # began, and holds are stamped from the wall clock.
        # Claim each due row by clearing its hold in a conditional UPDATE,
        # so two beats (or a beat racing a host release) take it once. The
        # same statement returns what the gate is asked about.
        jobs = (
            await db.execute(
                update(SyncJob)
                .where(
                    SyncJob.status == JobStatus.pending,
                    SyncJob.gate_retry_at.is_not(None),
                    SyncJob.gate_retry_at <= func.clock_timestamp(),
                )
                .values(gate_retry_at=None)
                .returning(SyncJob.id, SyncJob.created_at)
            )
        ).all()
        # A run held at pick-up is ``pending`` with no members; one whose
        # member was held after waiting for its host (C-066) may be
        # ``running`` with that member ``pending``.
        runs = (
            await db.execute(
                update(ActionRun)
                .where(
                    ActionRun.status.in_(("pending", "running")),
                    ActionRun.gate_retry_at.is_not(None),
                    ActionRun.gate_retry_at <= func.clock_timestamp(),
                )
                .values(gate_retry_at=None)
                .returning(ActionRun.id)
            )
        ).all()
        await db.commit()

        for job_id, created_at in jobs:
            try:
                if not await gate_sync_job(db, job_id, modules=(), held_since=created_at):
                    continue
                job = await db.get(SyncJob, job_id)
                if job is not None and await _dispatch_pending_sync_job(db, job):
                    counts["syncs"] += 1
            except Exception:
                logger.exception("run_gate_retry: could not send held sync job %s", job_id)
                await _hold_again(db, SyncJob, job_id, status=JobStatus.pending)
        for (run_id,) in runs:
            try:
                run = await db.get(ActionRun, run_id)
                if run is None or not await gate_held_run(db, run):
                    continue
                members = (
                    (
                        await db.execute(
                            select(ActionHostRun.host_id).where(
                                ActionHostRun.action_run_id == run_id,
                                ActionHostRun.status == "pending",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if members:
                    # Members waiting on their hosts go back through the
                    # host queue, which sends each as its host's next op.
                    await db.commit()
                    await release_host_queue(sorted(set(members)), after=f"action_run_id={run_id}")
                    counts["action_runs"] += 1
                elif run.status == "pending" and await _dispatch_pending_action_run(db, run):
                    counts["action_runs"] += 1
            except Exception:
                logger.exception("run_gate_retry: could not send held action run %s", run_id)
                await _hold_again(db, ActionRun, run_id, status=("pending", "queued"))
    if counts["syncs"] or counts["action_runs"]:
        logger.info("run_gate_retry: sent %s", counts)
    return counts


async def _hold_again(db, model, row_id: int, *, status) -> None:  # noqa: ANN001
    """Put a row whose send failed (a broker outage, say) back on hold, so
    the next tick tries again instead of leaving it pending, or queued with
    no task, until something else frees its host."""
    from sqlalchemy import func, update

    from app.run_gate import DEFAULT_HOLD_SECONDS

    statuses = status if isinstance(status, tuple) else (status,)
    values = {"gate_retry_at": func.now() + timedelta(seconds=DEFAULT_HOLD_SECONDS)}
    if model.__name__ == "ActionRun":
        values["status"] = "pending"
    try:
        await db.rollback()
        await db.execute(
            update(model).where(model.id == row_id, model.status.in_(statuses)).values(**values)
        )
        await db.commit()
    except Exception:
        logger.exception("run_gate_retry: could not hold %s %s again", model.__name__, row_id)


RETRY_ENTRY = "retry-held-runs"


def _register_beat_schedule() -> None:
    """Only while an extension has registered a run gate: nothing else holds
    a row, and a Community install should not run this every minute. Beat
    loads extensions before it registers schedules, so this knows."""
    from app.run_gate import has_run_gates
    from app.tasks.beat_registry import ensure_entry, remove_entry

    if not has_run_gates():
        remove_entry(RETRY_ENTRY, celery_app)
        return
    ensure_entry(
        name=RETRY_ENTRY,
        task="app.tasks.run_gate_retry.retry_held",
        run_every_seconds=60,
        app=celery_app,
    )
