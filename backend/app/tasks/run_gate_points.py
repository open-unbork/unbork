"""Where syncs and action runs ask the extension run gate (``app.run_gate``).

Each is asked at the moment the work is about to start, which is the one
place every creator passes: a sync just before its claim; an action run
when its orchestrator picks it up, before it claims hosts, and again at a
host's claim when that host had kept it waiting. With no gate registered
these return at once and change nothing.

No gate is asked while a host's advisory lock is held (C-066): a claim
asks first, then takes the lock and checks again that the host is free.
A slow gate then holds up only the run it was asked about.

Either way, work the gate refuses or holds is not taking its hosts, so
those hosts go on to their next op here or in the caller: a held op must
never stall the ops queued behind it.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.run_gate import (
    MIN_HOLD_SECONDS,
    RunEnded,
    RunRequest,
    Verdict,
    check_run,
    has_run_gates,
    hold_until,
    notify_run_ended,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

#: ``pending_reason`` is a ``String(255)`` on both tables.
_REASON_MAX = 255


def _refused(reason: str) -> str:
    return f"Refused: {reason}"[:2000]


def _held_reason(verdict: Verdict) -> str:
    return (verdict.reason or "Held by an extension")[:_REASON_MAX]


#: The longest hold the retry task picks on its own, for a gate that keeps
#: deferring without naming a time (C-066).
MAX_BACKOFF_SECONDS = 15 * 60


def backoff_hold(verdict: Verdict, held_since: datetime | None) -> Verdict:
    """The verdict a repeated deferral is held by. A gate that named a
    ``retry_at`` is taken at its word; one that did not is held for as long
    as the row has waited so far, at least the default minute and at most
    ``MAX_BACKOFF_SECONDS``, so a long freeze is asked about less and less
    often instead of every minute."""
    if verdict.retry_at is not None or held_since is None:
        return verdict
    from app.run_gate import DEFAULT_HOLD_SECONDS  # noqa: PLC0415

    if held_since.tzinfo is None:
        held_since = held_since.replace(tzinfo=UTC)
    waited = (datetime.now(UTC) - held_since).total_seconds()
    seconds = min(max(waited, DEFAULT_HOLD_SECONDS), MAX_BACKOFF_SECONDS)
    return Verdict(verdict.outcome, verdict.reason, datetime.now(UTC) + timedelta(seconds=seconds))


def _hold_expr(verdict: Verdict) -> Any:
    """``gate_retry_at`` for a deferral, at least ``MIN_HOLD_SECONDS`` from
    now *by the database's clock*, which is the clock the host queue's
    ``gate_retry_at <= now()`` filter reads. A gate that answers "retry
    now", or an app server whose clock runs ahead, would otherwise leave
    the row a queue candidate at once, and two deferred ops on one host
    would hand the host to each other in a tight loop."""
    from sqlalchemy import func

    return func.greatest(hold_until(verdict), func.now() + timedelta(seconds=MIN_HOLD_SECONDS))


async def gate_sync_before_claim(
    db: AsyncSession, job_id: int, host_id: int, *, modules: tuple[str, ...]
) -> bool:
    """Ask the gate before a sync's claim takes the host's lock. True: claim.

    False when the gate refused or held the job (committed by
    :func:`gate_sync_job`); the host is then handed on if nothing else
    holds it, since this job is not taking it. A job no longer pending is
    not asked; the claim, under the lock, finds that out itself.
    """
    if not has_run_gates():
        return True
    if await gate_sync_job(db, job_id, modules=modules):
        return True
    from app.tasks.host_lock import check_host_busy, release_host_queue

    if await check_host_busy(db, host_id) is None:
        await release_host_queue(host_id, after=f"job_id={job_id}", exclude_sync_job_id=job_id)
    return False


async def gate_sync_job(
    db: AsyncSession,
    job_id: int,
    *,
    modules: tuple[str, ...],
    held_since: datetime | None = None,
) -> bool:
    """Ask the gate about a pending sync job. True: go ahead.

    False when the gate refused (the job is ``failed``, with an audit row)
    or deferred it (the job stays ``pending``, held until
    ``gate_retry_at``). Either way the write is committed here, and the
    caller must hand the host on, since it is not taking it.

    The inner sync of ``_builtin.sync`` is not asked: its parent run was.
    """
    if not has_run_gates():
        return True
    from sqlalchemy import select

    from app.audit.logger import log_action
    from app.models.sync_job import JobStatus, SyncJob

    job = (await db.execute(select(SyncJob).where(SyncJob.id == job_id))).scalar_one_or_none()
    if job is None or job.origin_action_host_run_id is not None:
        return True
    if str(getattr(job.status, "value", job.status)) != JobStatus.pending:
        return True
    from app.ca_certs.actions import CA_CERT_MODULE_TYPE

    if job.module_filter:
        modules = tuple(job.module_filter)
    elif job.module_type == CA_CERT_MODULE_TYPE:
        # A CA deploy carries no filter. The retry task knows nothing of
        # the job's kind, so without this a held CA deploy came back to
        # the gate as a sync of every module (stage 4 review).
        modules = ("ca_certs",)
    verdict = await check_run(
        db,
        RunRequest(
            kind="sync",
            host_ids=(job.host_id,),
            group_id=job.group_id,
            modules=modules,
            user_id=job.triggered_by_user_id,
            sync_job_id=job.id,
        ),
    )
    if verdict.allowed:
        job.gate_retry_at = None
        return True
    if verdict.outcome == "refuse":
        job.status = JobStatus.failed
        job.error_message = _refused(verdict.reason)
        job.completed_at = datetime.now(UTC)
        job.pending_reason = None
        job.gate_retry_at = None
        await log_action(
            db,
            action="sync_job.gate_refused",
            entity_type="sync_job",
            entity_id=job.id,
            user_id=None,
            after_state={"host_id": job.host_id, "reason": verdict.reason},
        )
    else:
        job.pending_reason = _held_reason(verdict)
        job.gate_retry_at = _hold_expr(backoff_hold(verdict, held_since))
    await db.commit()
    return False


async def gate_action_run(action_run_id: int) -> bool:
    """Ask the gate about a ``queued`` action run before it starts.

    True: go ahead (also when the run is gone or no longer ``queued``; the
    orchestrator's own checks handle that). False when the gate refused it
    (the run is ``failed``, with no per-host rows and an audit row) or
    deferred it (the run is ``pending``, held until ``gate_retry_at``, and
    the retry task sends it to the orchestrator again). Covers the
    per-host and the group-dispatch shapes, which both start here.

    The verdict is given here, before the run waits for any host. A host
    that then keeps it waiting asks again at its claim
    (:func:`gate_waited_host_run`).

    The gate is asked without a row lock (it may call out, and a cancel or
    the sweeper must not wait on it); the verdict is written only if the
    run is still ``queued``. On False the run's hosts are handed on, since
    the host queue may have sent this run as a host's next op.
    """
    if not has_run_gates():
        return True
    from sqlalchemy import select, update

    from app.actions.validation import DRY_RUN_PARAM
    from app.audit.logger import log_action
    from app.db import task_session
    from app.models.action_run import ActionRun
    from app.tasks.action_orchestrator import _resolve_target_host_ids
    from app.tasks.host_lock import release_host_queue

    async with task_session() as db:
        run = (
            await db.execute(select(ActionRun).where(ActionRun.id == action_run_id))
        ).scalar_one_or_none()
        if run is None or run.status != "queued":
            return True
        host_ids = await _resolve_target_host_ids(db, run)
        verdict = await check_run(
            db,
            RunRequest(
                kind="action_run",
                host_ids=tuple(host_ids),
                group_id=run.group_id,
                action_key=run.action_key,
                user_id=run.triggered_by_user_id,
                action_run_id=run.id,
                scheduled_action_id=run.scheduled_action_id,
                dry_run=bool((run.parameters or {}).get(DRY_RUN_PARAM, False)),
            ),
        )
        if verdict.allowed:
            if run.gate_retry_at is not None:
                run.gate_retry_at = None
                await db.commit()
            return True
        if verdict.outcome == "refuse":
            values: dict[str, Any] = {
                "status": "failed",
                "error_message": _refused(verdict.reason),
                "finished_at": datetime.now(UTC),
                "pending_reason": None,
                "gate_retry_at": None,
            }
        else:
            values = {
                "status": "pending",
                "pending_reason": _held_reason(verdict),
                "gate_retry_at": _hold_expr(verdict),
                "started_at": None,
                "orchestrator_id": None,
                "heartbeat_at": None,
            }
        # Conditional, so a cancel that got there first wins.
        written = (
            await db.execute(
                update(ActionRun)
                .where(ActionRun.id == action_run_id, ActionRun.status == "queued")
                .values(**values)
                .returning(ActionRun.id)
                .execution_options(synchronize_session="fetch")
            )
        ).scalar_one_or_none()
        if written is None:
            await db.rollback()
            return False
        if verdict.outcome == "refuse":
            # A Core UPDATE is not seen by the flush listener that announces
            # ends, so this one is announced here.
            notify_run_ended(
                db,
                RunEnded(
                    kind="action_run",
                    status="failed",
                    finished_at=values["finished_at"],
                    host_ids=(run.host_id,) if run.host_id is not None else (),
                    group_id=run.group_id,
                    action_key=run.action_key,
                    user_id=run.triggered_by_user_id,
                    action_run_id=action_run_id,
                    scheduled_action_id=run.scheduled_action_id,
                ),
            )
            await log_action(
                db,
                action="action_run.gate_refused",
                entity_type="action_run",
                entity_id=action_run_id,
                user_id=None,
                after_state={"action_key": run.action_key, "reason": verdict.reason},
            )
        await db.commit()
    logger.info("action_run %d %s by the run gate", action_run_id, verdict.outcome)
    await release_host_queue(
        host_ids, after=f"action_run_id={action_run_id}", exclude_action_run_id=action_run_id
    )
    return False


def _run_request(run: Any, host_ids: tuple[int, ...]) -> RunRequest:
    from app.actions.validation import DRY_RUN_PARAM  # noqa: PLC0415

    return RunRequest(
        kind="action_run",
        host_ids=host_ids,
        group_id=run.group_id,
        action_key=run.action_key,
        user_id=run.triggered_by_user_id,
        action_run_id=run.id,
        scheduled_action_id=run.scheduled_action_id,
        dry_run=bool((run.parameters or {}).get(DRY_RUN_PARAM, False)),
    )


async def _refuse_host_runs(db: AsyncSession, run: Any, rows: list, reason: str) -> None:
    """Fail ``rows`` (host runs not yet started) as refused, with an audit row."""
    from app.audit.logger import log_action  # noqa: PLC0415

    now = datetime.now(UTC)
    for hr in rows:
        hr.status = "failed"
        hr.error_message = _refused(reason)
        hr.finished_at = now
        hr.pending_reason = None
    await log_action(
        db,
        action="action_run.gate_refused",
        entity_type="action_run",
        entity_id=run.id,
        user_id=None,
        after_state={
            "action_key": run.action_key,
            "reason": reason,
            "host_ids": sorted(hr.host_id for hr in rows),
        },
    )


async def gate_waited_host_run(action_run_id: int, host_run_id: int) -> bool:
    """Ask the gate again for a host run that waited for its host (C-066).

    The run was allowed when its orchestrator picked it up, but a host
    that was busy may have kept it waiting past a window's end. True: go on
    and claim (also with no gate, or for a row that never waited). On a
    refusal the row ends ``failed`` with the reason, the run closes if it
    was the last member, and the host is handed on; members already done
    keep their results. On a deferral the row goes back to ``pending`` and
    the run is held until ``gate_retry_at``, when the retry task asks again.
    """
    if not has_run_gates():
        return True
    from sqlalchemy import select

    from app.db import task_session
    from app.models.action_run import ActionHostRun, ActionRun
    from app.tasks.host_lock import release_host_queue

    async with task_session() as db:
        hr = await db.get(ActionHostRun, host_run_id)
        if hr is None or hr.pending_reason is None or hr.status not in ("queued", "pending"):
            return True
        run = (
            await db.execute(select(ActionRun).where(ActionRun.id == action_run_id))
        ).scalar_one_or_none()
        if run is None:
            return True
        host_id = hr.host_id
        verdict = await check_run(db, _run_request(run, (host_id,)))
        if verdict.allowed:
            return True
        if verdict.outcome == "refuse":
            await _refuse_host_runs(db, run, [hr], verdict.reason)
        else:
            reason = _held_reason(verdict)
            hr.status = "pending"
            hr.pending_reason = reason
            run.gate_retry_at = _hold_expr(verdict)
            if run.host_id is not None:
                run.status = "pending"
                run.pending_reason = reason
        await db.commit()
    logger.info("host_run %d %s by the run gate after waiting", host_run_id, verdict.outcome)
    if verdict.outcome == "refuse":
        from app.tasks.action_orchestrator import finalise_run_if_complete  # noqa: PLC0415

        await finalise_run_if_complete(action_run_id)
    await release_host_queue(
        host_id, after=f"action_run_id={action_run_id}", exclude_action_run_id=action_run_id
    )
    return False


async def gate_held_run(db: AsyncSession, run: Any) -> bool:
    """Ask the gate about a held action run that is due (the retry task).

    True: send it. Otherwise the refusal or the new hold is committed here
    and nothing is sent: a run still held costs no Celery task. A run
    whose members were waiting fails those members on a refusal; one with
    no members yet fails as a whole, as at pick-up.
    """
    from sqlalchemy import select

    from app.models.action_run import ActionHostRun
    from app.tasks.action_orchestrator import _resolve_target_host_ids

    waiting = list(
        (
            await db.execute(
                select(ActionHostRun).where(
                    ActionHostRun.action_run_id == run.id,
                    ActionHostRun.status == "pending",
                )
            )
        ).scalars()
    )
    host_ids = (
        tuple(hr.host_id for hr in waiting)
        if waiting
        else tuple(await _resolve_target_host_ids(db, run))
    )
    verdict = await check_run(db, _run_request(run, host_ids))
    if verdict.allowed:
        return True
    if verdict.outcome == "refuse":
        if waiting:
            await _refuse_host_runs(db, run, waiting, verdict.reason)
        else:
            from app.audit.logger import log_action  # noqa: PLC0415

            run.status = "failed"
            run.error_message = _refused(verdict.reason)
            run.finished_at = datetime.now(UTC)
            run.pending_reason = None
            await log_action(
                db,
                action="action_run.gate_refused",
                entity_type="action_run",
                entity_id=run.id,
                user_id=None,
                after_state={"action_key": run.action_key, "reason": verdict.reason},
            )
    else:
        run.gate_retry_at = _hold_expr(backoff_hold(verdict, run.created_at))
        run.pending_reason = _held_reason(verdict)
    await db.commit()
    if verdict.outcome == "refuse":
        from app.tasks.action_orchestrator import finalise_run_if_complete  # noqa: PLC0415

        if waiting:
            await finalise_run_if_complete(run.id)
        else:
            from app.notifications.service import notify_if_run_failed  # noqa: PLC0415

            await notify_if_run_failed(db, run.id)
    return False
