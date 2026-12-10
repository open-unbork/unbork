"""Snapshot providers: one interface for every rollback point unbork takes.

Import from here: :class:`SnapshotProvider` and the types it uses,
:func:`register_snapshot_provider` for an extension, and
:func:`provider_for` for the code that takes, restores and deletes
snapshots. Proxmox is the built-in provider (:mod:`app.snapshots.proxmox`).
"""

from app.snapshots.provider import (
    Capabilities,
    SnapshotBusy,
    SnapshotError,
    SnapshotHandle,
    SnapshotInfo,
    SnapshotProvider,
    VMRef,
    create_kwargs,
)
from app.snapshots.registry import (
    provider_for,
    providers,
    providers_for,
    proxmox_provider,
    register_snapshot_provider,
    unregister_snapshot_provider,
)

__all__ = [
    "Capabilities",
    "SnapshotBusy",
    "SnapshotError",
    "SnapshotHandle",
    "SnapshotInfo",
    "SnapshotProvider",
    "VMRef",
    "create_kwargs",
    "provider_for",
    "providers_for",
    "providers",
    "proxmox_provider",
    "register_snapshot_provider",
    "unregister_snapshot_provider",
]
