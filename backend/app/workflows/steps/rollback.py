"""Rollback step: restore a VM to its pre-update snapshot after a failed run."""

import logging
from typing import Any

from app.snapshots.recover import mark_out_of_sync, wait_for_host

logger = logging.getLogger(__name__)

_SSH_POLL_INTERVAL = 10  # seconds between SSH connectivity attempts
_SSH_WAIT_TIMEOUT = 300  # seconds before giving up on SSH recovery


async def rollback_to_snapshot(
    proxmox_client: Any,
    pve_node: str,
    vmid: int,
    snapshot_name: str,
    host: Any,
    ssh_key_path: str,
    db: Any,
    vm_type: str = "qemu",
) -> dict[str, Any]:
    """Roll a VM back to its pre-update snapshot and wait for SSH to recover.

    Performs the following steps in order:

    1. Issues a Proxmox rollback task and waits for it to complete.
    2. Starts the VM (rollback leaves the VM stopped) and waits for the
       start task to complete.
    3. Polls SSH connectivity every 10 seconds until the host responds or
       the 300-second deadline expires.
    4. Marks the host record as ``out_of_sync`` in the database and commits.

    Args:
        proxmox_client: Authenticated
            :class:`~app.proxmox.client.ProxmoxClient` instance.
        pve_node: Proxmox node name that owns the VM.
        vmid: VM identifier.
        snapshot_name: Name of the snapshot to restore.
        host: Host ORM object with ``ip_address``, ``ssh_port``,
            ``ssh_user``, and ``ssh_host_key_entry`` attributes.
        ssh_key_path: Absolute path to the decrypted SSH private key on
            tmpfs.
        db: Active async SQLAlchemy session used to update the host
            sync status and persist TOFU key.

    Returns:
        ``{"success": True}`` on success, or
        ``{"success": False, "error": "<description>"}`` when the SSH
        wait times out or any step raises an unexpected exception.
    """
    try:
        await revert_and_start(proxmox_client, pve_node, vmid, snapshot_name, vm_type=vm_type)
        return await wait_for_host(
            host, ssh_key_path, db, timeout=_SSH_WAIT_TIMEOUT, interval=_SSH_POLL_INTERVAL
        )
    except Exception as exc:
        logger.exception(
            "rollback: unexpected error during rollback for host %s: %s",
            getattr(host, "ip_address", "unknown"),
            exc,
        )
        return {"success": False, "error": str(exc)}


async def revert_and_start(
    proxmox_client: Any,
    pve_node: str,
    vmid: int,
    snapshot_name: str,
    *,
    vm_type: str = "qemu",
    start: bool = True,
) -> None:
    """Roll a guest back to ``snapshot_name`` and start it; the Proxmox half.

    Raises on a failed task. The provider-neutral half (waiting for SSH,
    marking the host out of sync) is :func:`app.snapshots.recover.wait_for_host`.
    """
    logger.info(
        "rollback: restoring vmid %d on %s to snapshot %r",
        vmid,
        pve_node,
        snapshot_name,
    )
    upid: str = await proxmox_client.rollback_snapshot(
        pve_node, vmid, snapshot_name, vm_type=vm_type
    )
    await proxmox_client.wait_for_task(pve_node, upid)
    logger.info(
        "rollback: rollback task completed for vmid %d on %s",
        vmid,
        pve_node,
    )
    if not start:
        return

    # A rollback to a disk-only snapshot leaves the guest stopped; one to a
    # snapshot that holds memory resumes it, and starting a running guest is
    # an error. Ask, rather than trust what the snapshot was taken with: a
    # handle rebuilt from a stored name does not know.
    status = await _guest_status(proxmox_client, pve_node, vmid, vm_type)
    if status == "running":
        logger.info(
            "rollback: vmid %d on %s is running after rollback (memory restored); not starting it",
            vmid,
            pve_node,
        )
        return
    logger.info(
        "rollback: starting vmid %d on %s after rollback",
        vmid,
        pve_node,
    )
    upid = await proxmox_client.start_vm(pve_node, vmid, vm_type=vm_type)
    await proxmox_client.wait_for_task(pve_node, upid)
    logger.info(
        "rollback: VM start task completed for vmid %d on %s",
        vmid,
        pve_node,
    )


async def _guest_status(proxmox_client: Any, pve_node: str, vmid: int, vm_type: str) -> str | None:
    """The guest's status after a rollback, or ``None`` when it cannot be read.

    ``None`` starts the guest, as every rollback did before memory
    snapshots: a guest whose status is unknown is most likely stopped.
    """
    try:
        answer = await proxmox_client.get_vm_status(pve_node, vmid, vm_type=vm_type)
    except Exception as exc:
        logger.info("rollback: could not read the status of vmid %d: %s", vmid, exc)
        return None
    return str((answer or {}).get("status") or "") or None


async def _mark_out_of_sync(host: Any, db: Any) -> None:
    """Set the host sync_status to out_of_sync and flush to the DB."""
    await mark_out_of_sync(host, db)
