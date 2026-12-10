"""What a snapshot provider is: the types and the protocol.

A provider owns one kind of rollback point: Proxmox guest snapshots today,
another hypervisor or a VM operations service later. The executors and the
assistant ask :func:`app.snapshots.registry.provider_for` for the provider
that serves a host, and from then on talk only to it, through the methods
below.

The ``ref`` mappings on :class:`VMRef` and :class:`SnapshotHandle` are
opaque to every caller: only the provider that made one reads it.

Every coroutine returns once its operation has finished. A provider whose
backend answers with a job id (a Proxmox UPID, a remote service's job)
polls inside the call (D-19, "asynchronous completion").
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable


class SnapshotError(Exception):
    """A provider could not do what it was asked."""


class SnapshotBusy(SnapshotError):
    """The machine is locked by another operation (a backup, another snapshot)."""


@dataclass(frozen=True)
class VMRef:
    """One host's machine, as a provider resolved it.

    ``label`` is what log lines show (``pve1/101`` for Proxmox).
    """

    kind: str
    host_id: int
    ref: Mapping[str, Any]
    label: str


#: One gibibyte, for free-space figures.
GB = 1024**3


@dataclass(frozen=True)
class SnapshotHandle:
    """A snapshot a provider took or can find again by name."""

    kind: str
    host_id: int
    name: str
    ref: Mapping[str, Any]
    include_ram: bool = False
    created_at: datetime | None = None


@dataclass(frozen=True)
class Capabilities:
    """What a provider can do for one machine right now.

    ``reasons`` explains a ``can_snapshot`` of False in words an operator
    can act on. ``details`` carries anything else worth showing, such as a
    storage the provider does not know.
    """

    can_snapshot: bool
    can_include_ram: bool = False
    restore_points: bool = False
    free_bytes: int | None = None
    reasons: tuple[str, ...] = ()
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SnapshotInfo:
    """One snapshot on a machine, as :meth:`SnapshotProvider.list` reports it."""

    name: str
    created_at: int | None = None
    include_ram: bool = False
    parent: str | None = None
    description: str = ""


@runtime_checkable
class SnapshotProvider(Protocol):
    """The methods every provider implements.

    A provider may also define ``rollback_and_recover(handle, *, host,
    ssh_key_path, db) -> dict``; :func:`app.snapshots.recover.rollback_and_recover`
    uses it when present, and otherwise calls :meth:`rollback` and waits
    for SSH itself.

    Two more are optional, and used when present (C-068):
    ``resolve_many(db, host_ids) -> dict[int, VMRef | SnapshotError | None]``
    resolves a group's members at once, and a ``capabilities`` keyword on
    :meth:`create` takes the answer of the run's pre-check instead of
    asking the hypervisor again (:func:`create_kwargs`).
    """

    kind: str

    async def resolve(self, db: Any, host_id: int) -> VMRef | None:
        """The machine behind ``host_id``, or ``None`` when this provider has none.

        Raises :class:`SnapshotError` when the host should have one and the
        configuration behind it is broken.
        """
        ...

    async def capabilities(self, vm: VMRef, *, min_free_bytes: int = 0) -> Capabilities: ...

    async def create(
        self,
        vm: VMRef,
        *,
        label: str,
        run_id: int,
        name_prefix: str = "unbork",
        include_ram: bool = False,
        lock_wait_seconds: int = 0,
        on_wait: Callable[[str], None] | None = None,
    ) -> SnapshotHandle: ...

    async def rollback(self, handle: SnapshotHandle, *, start: bool = True) -> None: ...

    async def delete(
        self, handle: SnapshotHandle, *, lock_wait_seconds: float | None = None
    ) -> None: ...

    async def list(self, vm: VMRef) -> list[SnapshotInfo]: ...

    async def status(self, vm: VMRef) -> str: ...

    def handle_for(self, vm: VMRef, name: str, *, include_ram: bool = False) -> SnapshotHandle: ...


def create_kwargs(provider: Any, capabilities: Capabilities | None) -> dict[str, Any]:
    """``{"capabilities": ...}`` for a provider whose ``create`` takes it.

    The keyword is optional in the interface: a provider written before it
    must not be handed one it would reject.
    """
    if capabilities is None:
        return {}
    import inspect  # noqa: PLC0415

    try:
        params = inspect.signature(provider.create).parameters
    except (TypeError, ValueError):
        return {}
    accepts = "capabilities" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    return {"capabilities": capabilities} if accepts else {}
