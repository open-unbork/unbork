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
import logging
from dataclasses import dataclass, field
from typing import Any, Literal

from app.snapshots.provider import GB as _GB
from app.snapshots.provider import Capabilities, SnapshotProvider, VMRef

logger = logging.getLogger(__name__)

#: The reason for a host no provider resolves.
NO_MAPPING = "host has no VM mapping"

#: ``actions.unsnapshottable_host`` values.
REFUSE = "refuse"
WARN = "warn"


#: Seconds the executors give a provider to answer.
RUN_TIMEOUT = 30.0

#: Guests checked at once, and snapshots taken at once, for one group run
#: or readiness list (C-068): 200 members used to mean 600 calls at once.
MAX_CONCURRENT = 8
#: Seconds a whole group's pre-check may take (the readiness list has its
#: own, ``snapshot_readiness.LIST_DEADLINE``). A member not checked by then
#: is refused with :data:`NOT_CHECKED`.
GROUP_DEADLINE = 90.0
NOT_CHECKED = "the snapshot check did not finish within {seconds:g} s"
#: A check that raised: the error is logged, the host is refused.
CHECK_FAILED = "the snapshot check failed (see the server log)"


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


async def check_many(
    resolved: dict[int, tuple[SnapshotProvider, VMRef] | str | None],
    *,
    timeout: float | None = RUN_TIMEOUT,
    deadline: float = GROUP_DEADLINE,
    concurrency: int = MAX_CONCURRENT,
) -> dict[int, PrecheckResult]:
    """Check many hosts, at most ``concurrency`` at once and all within
    ``deadline`` seconds, by host id.

    ``resolved`` maps each host to its provider and machine, to a reason
    (a broken mapping) or to ``None`` (no mapping). Node storage is read
    once per node meanwhile (:func:`app.snapshots.proxmox.shared_reads`).
    Then the memory of guests sharing a storage is totalled
    (:func:`allot_memory`).
    """
    from app.snapshots.proxmox import shared_reads  # noqa: PLC0415

    limit = asyncio.Semaphore(max(1, concurrency))

    async def one(found: tuple[SnapshotProvider, VMRef] | str | None) -> PrecheckResult:
        if isinstance(found, str):
            return PrecheckResult(ok=False, reasons=(found,))
        if found is None:
            return await check_vm(None, None)
        async with limit:
            return await check_vm(*found, timeout=timeout)

    results: dict[int, PrecheckResult] = {}
    with shared_reads():
        tasks = {host_id: asyncio.ensure_future(one(found)) for host_id, found in resolved.items()}
        if tasks:
            await asyncio.wait(tasks.values(), timeout=deadline)
        late = PrecheckResult(ok=False, reasons=(NOT_CHECKED.format(seconds=deadline),))
        for host_id, task in tasks.items():
            if not task.done():
                task.cancel()
                results[host_id] = late
            elif task.cancelled() or task.exception() is not None:
                if not task.cancelled():
                    logger.error(
                        "snapshot pre-check of host %s failed",
                        host_id,
                        exc_info=task.exception(),
                    )
                results[host_id] = PrecheckResult(ok=False, reasons=(CHECK_FAILED,))
            else:
                results[host_id] = task.result()
    return allot_memory(results)


def allot_memory(results: dict[int, PrecheckResult]) -> dict[int, PrecheckResult]:
    """Keep memory snapshots only while their storage holds them all.

    Each guest's own check let its memory in when its state storage had
    room for that guest alone; twenty 16 GB guests on 100 GB free each
    passed and together filled it. Here the memory of every guest whose
    memory would go to one storage is added up, in host order, with the
    free-space floor counted once; a guest past what the storage holds
    gets ``can_include_ram`` False with the reason, and its snapshot is
    taken without memory. A provider that does not report where memory
    goes (``details["ram_storage"]``) is left as it answered.
    """
    import dataclasses  # noqa: PLC0415

    floor = min_free_bytes()
    used: dict[str, int] = {}
    counted: dict[str, int] = {}
    out = dict(results)
    for host_id in sorted(results):
        result = results[host_id]
        caps = result.capabilities
        details = dict(caps.details) if caps else {}
        key = details.get("ram_storage")
        avail = details.get("ram_avail")
        memory = details.get("ram_bytes")
        if not (result.ok and caps and caps.can_include_ram and key):
            continue
        if not isinstance(avail, int) or not isinstance(memory, int):
            continue
        total = used.get(key, 0) + memory
        if total + floor < avail:
            used[key] = total
            counted[key] = counted.get(key, 0) + 1
            continue
        storage = str(key).rsplit("/", 1)[-1]
        details["ram_reason"] = (
            f"storage {storage} has {avail / _GB:.1f} GB free, and the memory of "
            f"{counted.get(key, 0) + 1} guests snapshotting there in this run and the floor "
            f"need {(total + floor) / _GB:.1f} GB"
        )
        out[host_id] = dataclasses.replace(
            result,
            capabilities=dataclasses.replace(caps, can_include_ram=False, details=details),
        )
    return out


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


# ---------------------------------------------------------------------------
# One pre-check per run for per-host fan-out (C-071)
# ---------------------------------------------------------------------------


def is_not_checked(reasons: tuple[str, ...] | list[str]) -> bool:
    """Whether a refusal only says the check did not finish (:data:`NOT_CHECKED`)."""
    prefix = NOT_CHECKED.split("{", 1)[0]
    return any(reason.startswith(prefix) for reason in reasons)


#: Redis hash of a run's pre-check answers, by host id.
RUN_PRECHECK_KEY = "action_precheck:{run_id}"

#: How long a run-level answer stands for a host's task (PR-46). A rolling
#: run's late batches start long after the orchestrator checked: a host
#: whose answer is older than this checks itself again, alone, with the
#: storage it finds then. Ten minutes covers the first batches of most
#: runs, where the shared check (memory allotted across the run) matters.
RUN_PRECHECK_MAX_AGE_SECONDS = 600


def _to_json(result: PrecheckResult, checked_at: float | None = None) -> str:
    import json  # noqa: PLC0415
    import time  # noqa: PLC0415

    caps = result.capabilities
    return json.dumps(
        {
            "checked_at": time.time() if checked_at is None else checked_at,
            "ok": result.ok,
            "reasons": list(result.reasons),
            "capabilities": (
                None
                if caps is None
                else {
                    "can_snapshot": caps.can_snapshot,
                    "can_include_ram": caps.can_include_ram,
                    "restore_points": caps.restore_points,
                    "free_bytes": caps.free_bytes,
                    "reasons": list(caps.reasons),
                    "details": dict(caps.details),
                }
            ),
        }
    )


def _from_json(raw: str | bytes, provider: Any, vm: Any) -> PrecheckResult:
    import json  # noqa: PLC0415

    from app.snapshots.provider import Capabilities  # noqa: PLC0415

    data = json.loads(raw)
    caps = data.get("capabilities")
    return PrecheckResult(
        ok=bool(data["ok"]),
        reasons=tuple(data.get("reasons") or ()),
        vm=vm,
        provider=provider,
        capabilities=(
            None
            if caps is None
            else Capabilities(
                can_snapshot=bool(caps["can_snapshot"]),
                can_include_ram=bool(caps.get("can_include_ram")),
                restore_points=bool(caps.get("restore_points")),
                free_bytes=caps.get("free_bytes"),
                reasons=tuple(caps.get("reasons") or ()),
                details=caps.get("details") or {},
            )
        ),
    )


async def check_run(host_ids: list[int]) -> dict[int, PrecheckResult]:
    """Pre-check a per-host run's hosts together, as group dispatch does.

    The members of a group target of an ordinary (``supports_host: true``)
    action each ran their own check, so the storage reads were not shared
    and nothing totalled their memory snapshots: twenty 16 GB guests on
    100 GB free each passed. :func:`check_many` here, once, in the
    orchestrator before it fans out, with node reads shared and memory
    allotted across the run (:func:`allot_memory`).
    """
    from app.db import task_session  # noqa: PLC0415
    from app.snapshots import providers_for  # noqa: PLC0415

    async with task_session() as db:
        resolved = await providers_for(db, host_ids)
    return await check_many({host_id: resolved.get(host_id) for host_id in host_ids})


def store_run(r: Any, run_id: int, results: dict[int, PrecheckResult], ttl: int) -> None:
    """Keep a run's answers for its hosts' tasks for ``ttl`` seconds.

    An answer that did not arrive in time (:data:`NOT_CHECKED`) or did not
    reach a machine is not kept: that host's task checks for itself.
    """
    mapping = {
        str(host_id): _to_json(result)
        for host_id, result in results.items()
        if result.vm is not None and not is_not_checked(result.reasons)
    }
    if not mapping:
        return
    key = RUN_PRECHECK_KEY.format(run_id=run_id)
    r.hset(key, mapping=mapping)
    r.expire(key, max(60, ttl))


def load_run(
    r: Any,
    run_id: int,
    host_id: int,
    provider: Any,
    vm: Any,
    *,
    max_age: float = RUN_PRECHECK_MAX_AGE_SECONDS,
    now: float | None = None,
) -> PrecheckResult | None:
    """The run's answer for ``host_id``, or None (the task checks itself):
    none was kept, it could not be read, or it is older than ``max_age``
    seconds (PR-46)."""
    import json  # noqa: PLC0415
    import time  # noqa: PLC0415

    try:
        raw = r.hget(RUN_PRECHECK_KEY.format(run_id=run_id), str(host_id))
    except Exception:
        logger.warning("run pre-check of run %s: could not read host %s", run_id, host_id)
        return None
    if raw is None:
        return None
    try:
        checked_at = json.loads(raw).get("checked_at")
        if checked_at is None:
            return None  # written before answers carried their time: stale
        age = (time.time() if now is None else now) - float(checked_at)
        if age > max_age:
            logger.info(
                "run pre-check of run %s: host %s's answer is %ds old; checking again",
                run_id,
                host_id,
                age,
            )
            return None
        return _from_json(raw, provider, vm)
    except Exception:
        logger.warning("run pre-check of run %s: unreadable answer for host %s", run_id, host_id)
        return None
