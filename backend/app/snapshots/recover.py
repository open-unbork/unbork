"""After a rollback: wait for the host and mark it out of sync.

The provider reverts the machine and starts it
(:meth:`~app.snapshots.provider.SnapshotProvider.rollback`). Waiting until
SSH answers again and marking the host ``out_of_sync`` is the same for
every provider, so it lives here.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.snapshots.provider import SnapshotHandle, SnapshotProvider

logger = logging.getLogger(__name__)

#: Seconds between SSH connectivity attempts.
SSH_POLL_INTERVAL = 10
#: Seconds before giving up on SSH recovery.
SSH_WAIT_TIMEOUT = 300


async def wait_for_host(
    host: Any,
    ssh_key_path: str,
    db: Any,
    *,
    timeout: float = SSH_WAIT_TIMEOUT,
    interval: float = SSH_POLL_INTERVAL,
) -> dict[str, Any]:
    """Poll SSH until ``host`` answers, then mark it ``out_of_sync``.

    The host is marked either way: what is on it is no longer what unbork
    last wrote. Returns ``{"success": True}`` or ``{"success": False,
    "error": ...}``.
    """
    from app.ssh_utils import ssh_connect_host  # noqa: PLC0415

    deadline = time.monotonic() + timeout
    recovered = False
    while time.monotonic() < deadline:
        await asyncio.sleep(interval)
        try:
            async with ssh_connect_host(host, db, client_keys=[ssh_key_path], connect_timeout=8):
                pass
            recovered = True
            logger.info("rollback: SSH recovered for host %s after rollback", host.ip_address)
            break
        except Exception:
            logger.debug(
                "rollback: SSH not yet reachable for host %s, retrying...", host.ip_address
            )

    await mark_out_of_sync(host, db)
    if not recovered:
        error = (
            f"SSH did not recover within {int(timeout)}s after rollback for host {host.ip_address}"
        )
        logger.error("rollback: %s", error)
        return {"success": False, "error": error}
    return {"success": True}


async def mark_out_of_sync(host: Any, db: Any) -> None:
    """Set the host's sync status to ``out_of_sync`` and flush."""
    from app.models.host import SyncStatus  # noqa: PLC0415

    host.sync_status = SyncStatus.out_of_sync
    await db.flush()
    logger.debug("rollback: host %s marked out_of_sync", getattr(host, "ip_address", "unknown"))


async def rollback_and_recover(
    provider: SnapshotProvider,
    handle: SnapshotHandle,
    *,
    host: Any,
    ssh_key_path: str,
    db: Any,
) -> dict[str, Any]:
    """Restore ``handle``, start the machine, wait for SSH, mark the host.

    Uses the provider's own ``rollback_and_recover`` when it has one (the
    Proxmox provider does). Never raises: a failure comes back as
    ``{"success": False, "error": ...}``.
    """
    own = getattr(provider, "rollback_and_recover", None)
    if own is not None:
        return await own(handle, host=host, ssh_key_path=ssh_key_path, db=db)
    try:
        await provider.rollback(handle, start=True)
    except Exception as exc:
        logger.exception("rollback: %s could not restore %s", provider.kind, handle.name)
        return {"success": False, "error": str(exc)}
    return await wait_for_host(host, ssh_key_path, db)
