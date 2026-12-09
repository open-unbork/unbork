"""Whether a host can be snapshotted, asked before a destructive run.

A destructive action with snapshots on used to log "[snapshot] skipped"
for a host with no VM mapping and run anyway, with no rollback point; a
mapped VM on storage that cannot snapshot failed only when the snapshot was
attempted. :func:`check_snapshot_possible` asks first, through the host's
provider (:meth:`SnapshotProvider.capabilities`), and the executors refuse
the host when the answer is no and ``actions.unsnapshottable_host`` is
``refuse``. The default, ``warn``, logs the reasons and runs.

Each failure is a sentence in :attr:`PrecheckResult.reasons`. An exception
in a provider becomes a reason, never a crash, and the check is bounded by
a timeout because it makes live calls to the hypervisor.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Literal

from app.snapshots.provider import Capabilities, SnapshotProvider, VMRef

#: The reason for a host no provider resolves.
NO_MAPPING = "host has no VM mapping"

#: ``actions.unsnapshottable_host`` values.
REFUSE = "refuse"
WARN = "warn"

_GB = 1024**3

#: Seconds the executors give a provider to answer.
RUN_TIMEOUT = 30.0


@dataclass(frozen=True)
class PrecheckResult:
    """The answer: ``ok``, and why not."""

    ok: bool
    reasons: tuple[str, ...] = ()
    vm: VMRef | None = None
    provider: SnapshotProvider | None = None
    capabilities: Capabilities | None = field(default=None, compare=False)

    @property
    def provider_kind(self) -> str | None:
        return getattr(self.provider, "kind", None)

    @property
    def free_bytes(self) -> int | None:
        return self.capabilities.free_bytes if self.capabilities else None

    @property
    def can_include_ram(self) -> bool:
        return bool(self.capabilities and self.capabilities.can_include_ram)

    def describe(self) -> str:
        """The reasons as one clause: ``a; b``."""
        return "; ".join(self.reasons) or "no reason given"

    @property
    def notes(self) -> tuple[str, ...]:
        """What the check could not judge, for the run log of an allowed run.

        A storage the provider did not describe is let through, so a token
        that cannot see storage (Proxmox without ``Datastore.Audit``) used
        to skip the storage and free-space checks without a word.
        """
        details = self.capabilities.details if self.capabilities else None
        unknown = (details or {}).get("unknown_storage") or ()
        if not unknown:
            return ()
        return (
            f"storage {', '.join(unknown)} not checked: unbork cannot tell whether it "
            "can snapshot or how much space is free there (a Proxmox API token "
            "without Datastore.Audit sees no storage)",
        )


def min_free_bytes() -> int:
    """``workflow.snapshot_min_free_gb`` in bytes; 0 turns the space check off."""
    from app.settings_service import get_setting_cached_typed  # noqa: PLC0415

    try:
        gb = int(get_setting_cached_typed("workflow.snapshot_min_free_gb"))
    except Exception:
        gb = 2
    return max(0, gb) * _GB


def include_memory() -> bool:
    """``workflow.snapshot_include_memory``: whether action snapshots hold memory (C-044)."""
    from app.settings_service import get_setting_cached_typed  # noqa: PLC0415

    try:
        return bool(int(get_setting_cached_typed("workflow.snapshot_include_memory")))
    except Exception:
        return False


def unsnapshottable_policy() -> Literal["refuse", "warn"]:
    """``actions.unsnapshottable_host``: warn (the default) or refuse."""
    from app.settings_service import get_setting_cached_typed  # noqa: PLC0415

    try:
        value = str(get_setting_cached_typed("actions.unsnapshottable_host"))
    except Exception:
        value = WARN
    return WARN if value == WARN else REFUSE


def refusal(hostname: str, result: PrecheckResult) -> str:
    """The error a refused host run carries."""
    return (
        f"Refused: no snapshot is possible for {hostname} ({result.describe()}). "
        "Run with snapshots turned off to proceed without a rollback point."
    )


async def check_vm(
    provider: SnapshotProvider | None,
    vm: VMRef | None,
    *,
    timeout: float | None = RUN_TIMEOUT,
) -> PrecheckResult:
    """Check a machine the caller has already resolved (``None``: no mapping)."""
    if provider is None or vm is None:
        return PrecheckResult(ok=False, reasons=(NO_MAPPING,))
    kind = getattr(provider, "kind", "snapshot")
    try:
        caps = await asyncio.wait_for(
            provider.capabilities(vm, min_free_bytes=min_free_bytes()), timeout
        )
    except TimeoutError:
        return PrecheckResult(
            ok=False,
            reasons=(f"{kind} provider did not answer within {timeout:g} s",),
            vm=vm,
            provider=provider,
        )
    except Exception as exc:
        return PrecheckResult(
            ok=False,
            reasons=(f"{kind} capability check failed: {exc}",),
            vm=vm,
            provider=provider,
        )
    reasons = tuple(caps.reasons)
    if not caps.can_snapshot and not reasons:
        reasons = (f"{kind} provider says {vm.label} cannot be snapshotted",)
    return PrecheckResult(
        ok=bool(caps.can_snapshot),
        reasons=() if caps.can_snapshot else reasons,
        vm=vm,
        provider=provider,
        capabilities=caps,
    )


async def check_snapshot_possible(
    db: Any, host_id: int, *, timeout: float | None = RUN_TIMEOUT
) -> PrecheckResult:
    """Whether ``host_id`` can be snapshotted now, and why not."""
    from app.snapshots.registry import provider_for  # noqa: PLC0415

    try:
        found = await provider_for(db, host_id)
    except Exception as exc:
        return PrecheckResult(ok=False, reasons=(str(exc),))
    if found is None:
        return PrecheckResult(ok=False, reasons=(NO_MAPPING,))
    return await check_vm(*found, timeout=timeout)
