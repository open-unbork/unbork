"""What a rollback discarded, said in the run output and the audit log (C-006).

A rollback returns the host to the moment its snapshot was taken. unbork
does not know what was written on the host since then, only how long that
was, so the record is a time window: the snapshot's time, the rollback's
time and the seconds between them, plus whether the machine's memory came
back with its disks (C-044).

:func:`summary_lines` is the run output; :func:`record_rollback` writes one
``action_rollback`` audit row per rolled-back host, against the action run.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Literal

logger = logging.getLogger(__name__)

AUTOMATIC = "automatic"
CONFIRMED = "confirmed"

_TRAILING_TS = re.compile(r"-(\d{9,11})$")


@dataclass
class RollbackRecord:
    host_id: int
    hostname: str
    snapshot_name: str
    snapshot_taken_at: datetime | None
    rolled_back_at: datetime
    discarded_seconds: int | None
    memory_restored: bool
    trigger: Literal["automatic", "confirmed"]
    succeeded: bool
    error: str | None = None

    def audit_state(self) -> dict[str, Any]:
        state = asdict(self)
        for key in ("snapshot_taken_at", "rolled_back_at"):
            value = state[key]
            state[key] = value.isoformat() if value is not None else None
        return state


def snapshot_time(name: str | None, handle: Any = None) -> datetime | None:
    """When the snapshot was taken: the handle's ``created_at``, else the
    Unix time at the end of its name (``unbork-<run>-<ts>``), else ``None``."""
    created = getattr(handle, "created_at", None)
    if isinstance(created, datetime):
        return created if created.tzinfo else created.replace(tzinfo=UTC)
    if isinstance(created, (int, float)) and created > 0:
        return datetime.fromtimestamp(created, UTC)
    match = _TRAILING_TS.search(name or "")
    if match is None:
        return None
    return datetime.fromtimestamp(int(match.group(1)), UTC)


def build_record(
    *,
    host_id: int,
    hostname: str,
    snapshot_name: str,
    handle: Any = None,
    rolled_back_at: datetime,
    memory_restored: bool,
    trigger: Literal["automatic", "confirmed"],
    succeeded: bool,
    error: str | None = None,
) -> RollbackRecord:
    """A record, with the discarded window worked out from the snapshot's time."""
    taken = snapshot_time(snapshot_name, handle)
    discarded = None
    if succeeded and taken is not None:
        discarded = max(0, int((rolled_back_at - taken).total_seconds()))
    return RollbackRecord(
        host_id=host_id,
        hostname=hostname,
        snapshot_name=snapshot_name,
        snapshot_taken_at=taken,
        rolled_back_at=rolled_back_at,
        discarded_seconds=discarded,
        memory_restored=bool(memory_restored and succeeded),
        trigger=trigger,
        succeeded=succeeded,
        error=error,
    )


def _duration(seconds: int) -> str:
    """``872`` → ``14m32s``; ``7322`` → ``2h02m02s``."""
    hours, rest = divmod(max(0, seconds), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{secs:02d}s"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def summary_lines(record: RollbackRecord) -> list[str]:
    """The run-output lines that say what the rollback discarded."""
    if not record.succeeded:
        return [
            f"[rollback] rollback of {record.hostname} to {record.snapshot_name} failed; "
            "nothing was discarded, and the host is as the run left it."
        ]
    if record.snapshot_taken_at is None:
        lines = [
            f"[rollback] {record.hostname} is back at snapshot {record.snapshot_name}. Its time "
            "is unknown, so how much was discarded is unknown; everything written since the "
            "snapshot, including this run's changes, is gone."
        ]
    else:
        taken = record.snapshot_taken_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
        lines = [
            f"[rollback] {record.hostname} is back at {taken} UTC. Everything written to it in "
            f"the {_duration(record.discarded_seconds or 0)} since then was discarded, including "
            "this run's changes."
        ]
    if record.memory_restored:
        lines.append("[rollback] running processes were restored from the snapshot's memory.")
    else:
        lines.append("[rollback] the machine was started fresh from the snapshot's disks.")
    return lines


async def record_rollback(
    db: Any,
    record: RollbackRecord,
    *,
    action_run_id: int,
    host_run_id: int,
    action_key: str,
    user_id: int | None,
) -> None:
    """Write the ``action_rollback`` audit row and the host run's three columns.

    Never raises: an audit write must not change the rollback's result. The
    caller commits.
    """
    from sqlalchemy import update  # noqa: PLC0415

    from app.audit.logger import log_action  # noqa: PLC0415
    from app.models.action_run import ActionHostRun  # noqa: PLC0415

    try:
        async with db.begin_nested():
            await db.execute(
                update(ActionHostRun)
                .where(ActionHostRun.id == host_run_id)
                .values(
                    rolled_back_at=record.rolled_back_at if record.succeeded else None,
                    snapshot_taken_at=record.snapshot_taken_at if record.succeeded else None,
                    rollback_discarded_seconds=record.discarded_seconds,
                )
            )
            await log_action(
                db,
                "action_rollback",
                "action_run",
                action_run_id,
                user_id,
                after_state={
                    **record.audit_state(),
                    "host_run_id": host_run_id,
                    "action_key": action_key,
                },
            )
    except Exception:
        logger.exception(
            "rollback_record: could not record the rollback of host run %d", host_run_id
        )


async def finish_rollback_record(
    *,
    log: Callable[[str], None],
    host_id: int,
    hostname: str,
    snapshot_name: str,
    handle: Any,
    rolled_back_at: datetime,
    memory_restored: bool,
    trigger: Literal["automatic", "confirmed"],
    succeeded: bool,
    error: str | None,
    action_run_id: int,
    host_run_id: int,
    action_key: str,
    user_id: int | None,
) -> RollbackRecord:
    """Build the record of a rollback, log its summary through ``log`` and
    store it, in its own session (C-069: one place for both executors).

    Never raises: a failed write is logged, and the rollback's result
    stands.
    """
    from app.db import task_session  # noqa: PLC0415

    record = build_record(
        host_id=host_id,
        hostname=hostname,
        snapshot_name=snapshot_name,
        handle=handle,
        rolled_back_at=rolled_back_at,
        memory_restored=memory_restored,
        trigger=trigger,
        succeeded=succeeded,
        error=error,
    )
    for line in summary_lines(record):
        log(line)
    try:
        async with task_session() as db:
            await record_rollback(
                db,
                record,
                action_run_id=action_run_id,
                host_run_id=host_run_id,
                action_key=action_key,
                user_id=user_id,
            )
            await db.commit()
    except Exception:
        logger.exception("could not record the rollback of host run %d", host_run_id)
    return record
