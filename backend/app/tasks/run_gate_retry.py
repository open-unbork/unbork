"""Ask again about syncs and action runs an extension's run gate held, once due.

``app.run_gate``: a gate that defers a sync or an action run leaves it
``pending`` with ``gate_retry_at`` set. The host queue skips such a row
until then (``host_lock._not_held``), so it never stalls the host, and
nothing else would wake it: a pending row is otherwise woken only when
another op on its host finishes.

Every minute this task claims the held rows that are due and asks the gate
about each itself (C-066). Only an ``allow`` costs a Celery task: the row
is sent through the same dispatch helper the host queue uses, and its
claim asks once more. A ``defer`` writes the new hold (the gate's
``retry_at``, or a backoff up to 15 minutes when it named none) and a
``refuse`` ends the row, both without a send. Rows not yet due are not
looked at at all, so a long freeze costs nothing while it holds. A row
whose host is busy by the time it is sent waits as an ordinary pending row.

A slow gate must not strand rows (C-068, PR-36). Rows are claimed in
batches of :data:`BATCH` with ``FOR UPDATE SKIP LOCKED``, and claiming one
moves its hold forward by :data:`LEASE_SECONDS` instead of clearing it: a
row stays held until its own verdict is written, and one the task never
reached (it ran out of :data:`BUDGET_SECONDS`, or died) comes due again
when the lease ends. Each claimed row is asked in its own session, at most
:data:`CONCURRENCY` at once. A new batch is claimed only while the budget
lasts.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta

from app.db import with_task_engine
from app.tasks import celery_app

logger = logging.getLogger(__name__)

#: Rows claimed per table in one batch.
BATCH = 50
#: Rows asked about at once, each in its own session.
CONCURRENCY = 8
#: How long a claimed row stays held while it waits for its verdict.
LEASE_SECONDS = 5 * 60
#: No new round of batches is claimed after this many seconds of one tick.
BUDGET_SECONDS = 45.0


@celery_app.task(name="app.tasks.run_gate_retry.retry_held", soft_time_limit=LEASE_SECONDS)
def retry_held() -> dict:
    return asyncio.run(with_task_engine(_retry_held_async()))


async def _claim(model, statuses: tuple[str, ...]) -> list[int]:  # noqa: ANN001
    """Claim up to :data:`BATCH` due rows of ``model`` by moving their hold
    :data:`LEASE_SECONDS` forward. Two beats, or a beat racing a host
    release, never take the same row: the inner select skips locked rows."""
    from sqlalchemy import any_, func, select, update

    from app.db import task_session

    # Due by the wall clock, not now(): now() is when the transaction
    # began, and holds are stamped from the wall clock.
    due = (
        select(model.id)
        .where(
            model.status.in_(statuses),
            model.gate_retry_at.is_not(None),
            model.gate_retry_at <= func.clock_timestamp(),
        )
        .order_by(model.gate_retry_at, model.id)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    async with task_session() as db:
        ids = (
            await db.execute(
                update(model)
                # ANY(ARRAY(...)), not IN (...): the array is an InitPlan,
                # run once. An IN subquery may be planned on the inner side
                # of a join and run again per row, each run locking and
                # returning another LIMIT's worth, so one claim took every
                # due row.
                .where(model.id == any_(func.array(due)))
                .values(gate_retry_at=func.clock_timestamp() + timedelta(seconds=LEASE_SECONDS))
                .returning(model.id)
                .execution_options(synchronize_session=False)
            )
        ).scalars()
        claimed = sorted(ids)
        await db.commit()
    return claimed


async def _retry_held_async() -> dict:
    from app.models.action_run import ActionRun
    from app.models.sync_job import JobStatus, SyncJob

    counts = {"syncs": 0, "action_runs": 0}
    limit = asyncio.Semaphore(CONCURRENCY)
    started = time.monotonic()

    async def bounded(fn, row_id: int, key: str) -> None:  # noqa: ANN001
        async with limit:
            if await fn(row_id):
                counts[key] += 1

    # A run held at pick-up is ``pending`` with no members; one whose
    # member was held after waiting for its host (C-066) may be
    # ``running`` with that member ``pending``.
    tables = (
        (SyncJob, (JobStatus.pending.value,), _retry_sync_job, "syncs"),
        (ActionRun, ("pending", "running"), _retry_action_run, "action_runs"),
    )
    # Each round takes one batch from every table that still has due rows,
    # so a backlog of held syncs cannot spend the budget while held action
    # runs wait. The budget is checked between rounds.
    active = list(tables)
    while active and time.monotonic() - started < BUDGET_SECONDS:
        for entry in list(active):
            model, statuses, fn, key = entry
            ids = await _claim(model, statuses)
            if ids:
                await asyncio.gather(*(bounded(fn, row_id, key) for row_id in ids))
            if len(ids) < BATCH:
                active.remove(entry)
    if counts["syncs"] or counts["action_runs"]:
        logger.info("run_gate_retry: sent %s", counts)
    return counts


async def _retry_sync_job(job_id: int) -> bool:
    """Ask about one claimed sync job and send it on an allow. True: sent."""
    from app.db import task_session
    from app.models.sync_job import JobStatus, SyncJob
    from app.tasks.host_lock import _dispatch_pending_sync_job
    from app.tasks.run_gate_points import gate_sync_job

    try:
        async with task_session() as db:
            job = await db.get(SyncJob, job_id)
            if job is None or str(getattr(job.status, "value", job.status)) != JobStatus.pending:
                return False
            if not await gate_sync_job(db, job_id, modules=(), held_since=job.created_at):
                return False  # the refusal or the new hold is committed
            # Allowed: the lease ends here, then the job goes to its host.
            job.gate_retry_at = None
            await db.commit()
            return bool(await _dispatch_pending_sync_job(db, job))
    except Exception:
        logger.exception("run_gate_retry: could not send held sync job %s", job_id)
        await _hold_again(SyncJob, job_id, status=JobStatus.pending)
        return False


async def _retry_action_run(run_id: int) -> bool:
    """Ask about one claimed action run and send it on an allow. True: sent."""
    from sqlalchemy import select

    from app.db import task_session
    from app.models.action_run import ActionHostRun, ActionRun
    from app.tasks.host_lock import _dispatch_pending_action_run, release_host_queue
    from app.tasks.run_gate_points import gate_held_run

    try:
        async with task_session() as db:
            run = await db.get(ActionRun, run_id)
            if run is None or run.status not in ("pending", "running"):
                return False
            if not await gate_held_run(db, run):
                return False  # the refusal or the new hold is committed
            run.gate_retry_at = None
            await db.commit()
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
                await release_host_queue(sorted(set(members)), after=f"action_run_id={run_id}")
                return True
            return run.status == "pending" and bool(await _dispatch_pending_action_run(db, run))
    except Exception:
        logger.exception("run_gate_retry: could not send held action run %s", run_id)
        await _hold_again(ActionRun, run_id, status=("pending", "queued", "running"))
        return False


async def _hold_again(model, row_id: int, *, status) -> None:  # noqa: ANN001
    """Put a row whose send failed (a broker outage, say) back on hold, so
    the next tick tries again instead of leaving it pending, or queued with
    no task, until something else frees its host."""
    from sqlalchemy import case, func, update

    from app.db import task_session
    from app.run_gate import DEFAULT_HOLD_SECONDS

    statuses = status if isinstance(status, tuple) else (status,)
    values = {"gate_retry_at": func.now() + timedelta(seconds=DEFAULT_HOLD_SECONDS)}
    if model.__name__ == "ActionRun":
        # A queued run has no task behind it any more; a running one
        # (a member was held) keeps its status and only gets the hold.
        values["status"] = case((model.status == "queued", "pending"), else_=model.status)
    try:
        async with task_session() as db:
            await db.rollback()  # whatever the failed attempt left open
            await db.execute(
                update(model)
                .where(model.id == row_id, model.status.in_(statuses))
                .values(**values)
                .execution_options(synchronize_session=False)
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
