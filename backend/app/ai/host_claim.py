"""AI commands take part in the per-host queue (C-021).

A command that changes a host claims it for as long as it runs: a
``running`` :class:`~app.ai.models.AIHostClaim`, inserted under the host's
advisory lock when ``check_host_busy`` says the host is free. Syncs and
action runs requested meanwhile see it and wait (``pending``, "Waiting for
AI session N's command on host X"); when the command ends the claim is
released and the host's queue handed on. The command, in turn, waits up to
:data:`COMMAND_WAIT_SECONDS` for unbork's own work on the host, then is not
run.

Per command, not per session: the model's thinking between commands does
not hold the host. Read-only commands claim nothing, as drift sweeps'
reads do not.

A session driven by ``_builtin.ai_task`` already holds its host through
its own action run, so a command on that host claims nothing and does not
wait behind its own run.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import or_, select, update

from app.ai.models import TERMINAL_SESSION_STATUSES, AIHostClaim, AISession, AIToolCall

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.tasks.host_lock import BlockerInfo

logger = logging.getLogger(__name__)

#: How long a command waits for a sync, action run or rollback on its host.
COMMAND_WAIT_SECONDS = 120
POLL_SECONDS = 10.0

#: A running claim older than this whose session ended, or whose tool call
#: finished, was left by a worker that died: the SSH command's own timeout
#: (120 s) plus room for a snapshot.
ABANDONED_AFTER = timedelta(minutes=15)
#: Older than this, a claim is abandoned whatever its session says.
ABANDONED_HARD = timedelta(hours=1)


@dataclass
class Claim:
    """The outcome of asking for a host.

    ``row`` is the claim to release; None when nothing was claimed, either
    because the session's own run holds the host or because it was busy.
    ``busy`` is what held the host when it was busy.
    """

    row: AIHostClaim | None = None
    busy: BlockerInfo | None = None


async def _own_run_holds(db: AsyncSession, session: Any, host_id: int) -> bool:
    """Does the session's own action run (``_builtin.ai_task``) hold the host?"""
    run_id = getattr(session, "action_run_id", None)
    if run_id is None:
        return False
    from app.models.action_run import ActionHostRun, ActionRun  # noqa: PLC0415

    run_host = (
        await db.execute(select(ActionRun.host_id).where(ActionRun.id == run_id))
    ).scalar_one_or_none()
    if run_host == host_id:
        return True
    member = (
        await db.execute(
            select(ActionHostRun.id)
            .where(ActionHostRun.action_run_id == run_id, ActionHostRun.host_id == host_id)
            .limit(1)
        )
    ).scalar_one_or_none()
    return member is not None


async def claim(
    db: AsyncSession, session: Any, host_id: int, tool_call_id: int | None = None
) -> Claim:
    """Claim ``host_id`` for one command, or say what holds it. Commits."""
    from app.tasks.host_lock import acquire_host_lock, check_host_busy  # noqa: PLC0415

    if await _own_run_holds(db, session, host_id):
        return Claim()
    await acquire_host_lock(db, host_id)
    blocker = await check_host_busy(
        db, host_id, exclude_action_run_id=getattr(session, "action_run_id", None)
    )
    if blocker is not None:
        await db.commit()
        return Claim(busy=blocker)
    row = AIHostClaim(session_id=session.id, host_id=host_id, tool_call_id=tool_call_id)
    db.add(row)
    await db.commit()
    return Claim(row=row)


async def claim_or_wait(
    db: AsyncSession,
    session: Any,
    host_id: int,
    tool_call_id: int | None = None,
    *,
    wait_seconds: float | None = None,
) -> Claim:
    """:func:`claim`, polling for up to ``wait_seconds`` while the host is
    busy (:data:`COMMAND_WAIT_SECONDS` when None). Commits between looks,
    so the op it waits for can finish."""
    if wait_seconds is None:
        wait_seconds = COMMAND_WAIT_SECONDS
    deadline = time.monotonic() + wait_seconds
    while True:
        result = await claim(db, session, host_id, tool_call_id)
        if result.busy is None or time.monotonic() >= deadline:
            return result
        await asyncio.sleep(min(POLL_SECONDS, max(0.0, deadline - time.monotonic())))


async def release(db: AsyncSession, result: Claim | None) -> None:
    """Close the claim, commit, then hand the host to its next op. Never
    raises: it runs in ``finally`` blocks."""
    if result is None or result.row is None:
        return
    row = result.row
    host_id, session_id = row.host_id, row.session_id
    try:
        await db.execute(
            update(AIHostClaim)
            .where(AIHostClaim.id == row.id, AIHostClaim.status == "running")
            .values(status="released", released_at=datetime.now(UTC))
            .execution_options(synchronize_session=False)
        )
        await db.commit()
    except Exception:
        logger.exception("ai host claim %s: release failed; the sweep will reap it", row.id)
        return
    result.row = None
    await _release_queue(host_id, after=f"ai_session_id={session_id}")


async def _release_queue(host_id: int, *, after: str) -> None:
    """``release_host_queue``, behind one name tests can replace."""
    from app.tasks.host_lock import release_host_queue  # noqa: PLC0415

    await release_host_queue(host_id, after=after)


def claim_target(session: Any, classification: str, arguments: dict) -> int | None:
    """The host a call would claim: a mutating call's ``host_id``, when it
    is one of the session's targets.

    ``host_id`` comes from the model. A made-up id would fail the claim's
    foreign key, and a host outside the session's targets is refused by
    the tool itself; neither is claimed, so the tool answers as before.
    """
    from app.ai.gate import target_host  # noqa: PLC0415

    if classification != "mutating":
        return None
    return target_host(arguments, getattr(session, "target_host_ids", None))


async def claim_for_call(
    db: AsyncSession,
    session: Any,
    *,
    classification: str,
    arguments: dict,
    tool_call_id: int | None = None,
    wait_seconds: float | None = None,
) -> tuple[Claim | None, str | None]:
    """Claim the host a tool call is about to change.

    Returns ``(claim, refusal)``. Nothing is claimed for a read-only call,
    or for one that names no host of the session's (:func:`claim_target`).
    A non-empty ``refusal`` means the host stayed busy for
    ``wait_seconds``: the caller does not run the command and hands the
    text to the model. Otherwise the caller runs it
    and passes ``claim`` to :func:`release` in a ``finally``.
    """
    host_id = claim_target(session, classification, arguments)
    if host_id is None:
        return None, None
    result = await claim_or_wait(db, session, host_id, tool_call_id, wait_seconds=wait_seconds)
    if result.busy is not None:
        return None, busy_refusal(session, result.busy)
    return result, None


def busy_label(blocker: BlockerInfo) -> str:
    """``sync 47 (k8s-upgrade)``: what holds the host, for messages."""
    what = {
        "sync": f"sync {blocker.id}",
        "action_host": f"action run {blocker.id}",
        "action_group": f"group action run {blocker.id}",
        "ai_rollback": f"rollback {blocker.id}",
        "action_rollback": f"rollback of action host run {blocker.id}",
        "ai_command": f"AI session {blocker.id}'s command",
    }.get(blocker.kind, f"{blocker.kind} {blocker.id}")
    if blocker.action_key:
        what += f" ({blocker.action_key})"
    return what


async def release_abandoned(db: AsyncSession, now: datetime | None = None) -> list[int]:
    """Release running claims a killed worker left behind; returns their
    hosts, whose queues the caller releases after committing."""
    now = now or datetime.now(UTC)
    finished_call = select(AIToolCall.id).where(
        AIToolCall.id == AIHostClaim.tool_call_id, AIToolCall.finished_at.is_not(None)
    )
    ended_session = select(AISession.id).where(
        AISession.id == AIHostClaim.session_id,
        AISession.status.in_(TERMINAL_SESSION_STATUSES),
    )
    rows = (
        await db.execute(
            update(AIHostClaim)
            .where(
                AIHostClaim.status == "running",
                or_(
                    AIHostClaim.claimed_at < now - ABANDONED_HARD,
                    (AIHostClaim.claimed_at < now - ABANDONED_AFTER)
                    & or_(finished_call.exists(), ended_session.exists()),
                ),
            )
            .values(status="released", released_at=now)
            .returning(AIHostClaim.id, AIHostClaim.host_id, AIHostClaim.session_id)
            .execution_options(synchronize_session=False)
        )
    ).all()
    for claim_id, host_id, session_id in rows:
        logger.warning(
            "ai host claim %s (session %s, host %s) left running by a dead worker; released",
            claim_id,
            session_id,
            host_id,
        )
    return [host_id for _, host_id, _ in rows]


def busy_refusal(session: Any, blocker: BlockerInfo) -> str:
    """The tool result for a change that was not run because unbork's own
    work held the host past :data:`COMMAND_WAIT_SECONDS`.

    An unattended remediation is told to report the change instead; anyone
    else may try again.
    """
    from app.ai.alert_autonomy import is_unattended_remediation  # noqa: PLC0415

    what = busy_label(blocker)
    minutes = COMMAND_WAIT_SECONDS // 60
    if is_unattended_remediation(session):
        return (
            f"Not run: unbork's {what} is working on this host and did not finish within "
            f"{minutes} minutes, and an automatic remediation does not change a host while "
            f"unbork is changing it. Report the change you would make instead."
        )
    return (
        f"Not run: unbork's {what} is working on this host and did not finish within "
        f"{minutes} minutes. Nothing was changed; try again once it has finished."
    )
