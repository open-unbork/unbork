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


async def providers_for(db: Any, host_ids: list[int]) -> dict[int, tuple[Any, VMRef] | str]:
    """:func:`provider_for` for many hosts, by host id.

    A host no provider resolves is left out; one whose provider raised
    :class:`~app.snapshots.provider.SnapshotError` maps to its message. A
    provider with ``resolve_many`` (Proxmox: one joined query) is asked for
    every remaining host at once, any other host by host.
    """
    from app.snapshots.provider import SnapshotError  # noqa: PLC0415

    found: dict[int, tuple[Any, VMRef] | str] = {}
    remaining = list(dict.fromkeys(host_ids))
    for provider in providers():
        if not remaining:
            break
        many = getattr(provider, "resolve_many", None)
        if many is not None:
            answers = await many(db, remaining)
        else:
            answers = {}
            for host_id in remaining:
                try:
                    answers[host_id] = await provider.resolve(db, host_id)
                except SnapshotError as exc:
                    answers[host_id] = exc
        left: list[int] = []
        for host_id in remaining:
            answer = answers.get(host_id)
            if isinstance(answer, SnapshotError):
                found[host_id] = str(answer) or "the snapshot provider could not resolve the host"
            elif answer is not None:
                found[host_id] = (provider, answer)
            else:
                left.append(host_id)
        remaining = left
    return found


def _register_builtin() -> None:
    register_snapshot_provider(proxmox_provider())


_register_builtin()
