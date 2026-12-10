"""Which enabled schedules the snapshot pre-check would stop.

With ``actions.unsnapshottable_host=refuse`` (C-005) a destructive action
with snapshots on is refused for a host that cannot be snapshotted. The
default, ``warn``, runs it anyway. A schedule that runs such an action
against a bare-metal or unmapped host would start failing when the setting
is changed to ``refuse``. This module lists those schedules, with the
hosts and the reasons, so an operator can fix them first:

    python -m app.actions.snapshot_readiness

``GET /api/actions/snapshot-readiness`` answers the same.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

#: Seconds each host's check may take.
CHECK_TIMEOUT = 10.0
#: Seconds the whole list may take (C-068): a host not checked by then is
#: listed with the reason that it was not checked in time.
LIST_DEADLINE = 30.0
#: Seconds the API serves an answer from its cache (:func:`cached_blocked_schedules`).
CACHE_SECONDS = 60.0


@dataclass
class RefusedHost:
    host_id: int
    hostname: str
    reasons: list[str]


@dataclass
class BlockedSchedule:
    schedule_id: int
    action_key: str
    target_kind: str
    target_id: int | None
    schedule_cron: str | None
    hosts: list[RefusedHost] = field(default_factory=list)


async def _target_hosts(db: Any, target_kind: str, target_id: int | None) -> list[tuple[int, str]]:
    from app.models.host import Host, HostGroupMembership  # noqa: PLC0415

    query = select(Host.id, Host.hostname)
    if target_kind == "host":
        query = query.where(Host.id == target_id)
    elif target_kind == "group":
        query = query.join(HostGroupMembership, HostGroupMembership.c.host_id == Host.id).where(
            HostGroupMembership.c.group_id == target_id
        )
    return [(row[0], row[1]) for row in (await db.execute(query.order_by(Host.hostname))).all()]


async def blocked_schedules(
    db: Any,
    *,
    host_ids: set[int] | None = None,
    timeout: float = CHECK_TIMEOUT,
    deadline: float = LIST_DEADLINE,
) -> list[BlockedSchedule]:
    """Enabled schedules of destructive actions with snapshots on, and the
    target hosts the pre-check refuses.

    *host_ids* narrows the hosts looked at (``None``: all). Each host is
    checked once however many schedules target it.
    """
    from app.actions.registry import ACTION_REGISTRY  # noqa: PLC0415
    from app.actions.validation import DRY_RUN_PARAM  # noqa: PLC0415
    from app.db import release_connection  # noqa: PLC0415
    from app.models.scheduled_action import ScheduledAction  # noqa: PLC0415
    from app.snapshots import providers_for  # noqa: PLC0415
    from app.snapshots.precheck import check_many  # noqa: PLC0415

    schedules = (
        (
            await db.execute(
                select(ScheduledAction)
                .where(
                    ScheduledAction.enabled.is_(True), ScheduledAction.snapshot_enabled.is_(True)
                )
                .order_by(ScheduledAction.id)
            )
        )
        .scalars()
        .all()
    )
    targets: list[tuple[Any, list[tuple[int, str]]]] = []
    for sa in schedules:
        action = ACTION_REGISTRY.get(sa.action_key)
        if action is None or not action.destructive:
            continue
        if (sa.parameters or {}).get(DRY_RUN_PARAM, False):
            continue
        hosts = [
            (host_id, hostname)
            for host_id, hostname in await _target_hosts(db, sa.target_kind, sa.target_id)
            if host_ids is None or host_id in host_ids
        ]
        targets.append((sa, hosts))

    # Each host once however many schedules target it, resolved together,
    # and checked at most MAX_CONCURRENT at a time within LIST_DEADLINE
    # (C-068): one by one, three schedules on a 150-host group took tens of
    # seconds, and a node that did not answer cost a timeout per host.
    wanted = list(dict.fromkeys(host_id for _sa, hosts in targets for host_id, _ in hosts))
    resolved = await providers_for(db, wanted)
    # The checks below are hypervisor calls, up to LIST_DEADLINE long: the
    # request's pooled connection goes back first (BUG-152).
    await release_connection(db)
    results = await check_many(
        {host_id: resolved.get(host_id) for host_id in wanted},
        timeout=timeout,
        deadline=deadline,
    )
    found: list[BlockedSchedule] = []
    for sa, hosts in targets:
        entry = BlockedSchedule(
            sa.id, sa.action_key, sa.target_kind, sa.target_id, sa.schedule_cron
        )
        for host_id, hostname in hosts:
            result = results[host_id]
            if not result.ok:
                entry.hosts.append(RefusedHost(host_id, hostname, list(result.reasons)))
        if entry.hosts:
            found.append(entry)
    return found


_cache: dict[frozenset[int] | None, tuple[float, list[BlockedSchedule]]] = {}


async def cached_blocked_schedules(
    db: Any, *, host_ids: set[int] | None = None
) -> list[BlockedSchedule]:
    """:func:`blocked_schedules`, answered from a cache for
    :data:`CACHE_SECONDS` per set of visible hosts, since each answer is a
    live call per target host. An answer with hosts that were not checked
    in time is not cached."""
    import time  # noqa: PLC0415

    key = frozenset(host_ids) if host_ids is not None else None
    now = time.monotonic()
    hit = _cache.get(key)
    if hit is not None and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    found = await blocked_schedules(db, host_ids=host_ids)
    if any(_late(reason) for entry in found for host in entry.hosts for reason in host.reasons):
        # A partial answer is not kept: the next request checks again
        # instead of showing the same hosts as unchecked for a minute.
        return found
    if len(_cache) > 64:
        _cache.clear()
    _cache[key] = (time.monotonic(), found)
    return found


def _late(reason: str) -> bool:
    from app.snapshots.precheck import NOT_CHECKED  # noqa: PLC0415

    return reason.startswith(NOT_CHECKED.split("{", 1)[0])


def clear_cache() -> None:
    """Forget every cached answer. For tests."""
    _cache.clear()


async def _main() -> int:
    from app.actions.registry import reload_registry_async  # noqa: PLC0415
    from app.db import AsyncSessionLocal  # noqa: PLC0415
    from app.snapshots.precheck import unsnapshottable_policy  # noqa: PLC0415

    async with AsyncSessionLocal() as db:
        await reload_registry_async(db)
        found = await blocked_schedules(db)
    if not found:
        print("No enabled schedule would be refused by the snapshot pre-check.")
        return 0
    print(
        f"{len(found)} enabled schedule(s) run a destructive action with snapshots on "
        "against hosts that cannot be snapshotted:"
    )
    for entry in found:
        target = entry.target_kind + (f" {entry.target_id}" if entry.target_id is not None else "")
        print(
            f"\nschedule {entry.schedule_id}: {entry.action_key} on {target}"
            f" ({entry.schedule_cron})"
        )
        for host in entry.hosts:
            print(f"  {host.hostname}: {'; '.join(host.reasons)}")
    policy = unsnapshottable_policy()
    print(
        "\nWith actions.unsnapshottable_host=refuse these runs fail on those hosts. Map the "
        "hosts to their VMs, turn snapshots off for the schedule, or keep the setting at warn."
        + (" (It is warn on this install now.)" if policy == "warn" else "")
    )
    return 1


def main() -> None:
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
