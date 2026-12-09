"""Which provider serves which host.

Providers are asked in registration order and the first that resolves a
host serves it. Proxmox is registered first, at import, so an extension
cannot take over a host that has a Proxmox mapping; it serves hosts that
Proxmox does not.
"""

from __future__ import annotations

import logging
from typing import Any

from app.snapshots.provider import SnapshotProvider, VMRef

logger = logging.getLogger(__name__)

_providers: list[SnapshotProvider] = []


def register_snapshot_provider(provider: SnapshotProvider) -> None:
    """Add ``provider`` after the ones already registered.

    Registering the same object twice is a no-op, so an extension's
    ``register()`` may run more than once in a process.
    """
    if any(p is provider for p in _providers):
        return
    if not isinstance(provider, SnapshotProvider):
        raise TypeError(f"{provider!r} does not implement SnapshotProvider")
    _providers.append(provider)
    logger.info("snapshots: registered provider %r", getattr(provider, "kind", provider))


def unregister_snapshot_provider(provider: SnapshotProvider) -> None:
    """Remove ``provider``. For tests; core never calls it."""
    _providers[:] = [p for p in _providers if p is not provider]


def providers() -> list[SnapshotProvider]:
    """The registered providers, in the order they are asked."""
    return list(_providers)


def proxmox_provider() -> SnapshotProvider:
    """The built-in Proxmox provider."""
    from app.snapshots.proxmox import PROXMOX  # noqa: PLC0415

    return PROXMOX


async def provider_for(db: Any, host_id: int) -> tuple[SnapshotProvider, VMRef] | None:
    """The first provider that resolves ``host_id``, with its machine.

    ``None`` when no provider has a machine for the host. A provider that
    raises :class:`~app.snapshots.provider.SnapshotError` stops the search:
    the host should have a machine and its configuration is broken, which
    is not the same as having none.
    """
    for provider in providers():
        vm = await provider.resolve(db, host_id)
        if vm is not None:
            return provider, vm
    return None


def _register_builtin() -> None:
    register_snapshot_provider(proxmox_provider())


_register_builtin()
