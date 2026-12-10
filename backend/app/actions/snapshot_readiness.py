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
    db: Any, *, host_ids: set[int] | None = None, timeout: float = CHECK_TIMEOUT
) -> list[BlockedSchedule]:
    """Enabled schedules of destructive actions with snapshots on, and the
    target hosts the pre-check refuses.

    *host_ids* narrows the hosts looked at (``None``: all). Each host is
    checked once however many schedules target it.
    """
    from app.actions.registry import ACTION_REGISTRY  # noqa: PLC0415
    from app.actions.validation import DRY_RUN_PARAM  # noqa: PLC0415
    from app.models.scheduled_action import ScheduledAction  # noqa: PLC0415
    from app.snapshots.precheck import check_snapshot_possible  # noqa: PLC0415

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
    checked: dict[int, list[str]] = {}
    found: list[BlockedSchedule] = []
    for sa in schedules:
        action = ACTION_REGISTRY.get(sa.action_key)
        if action is None or not action.destructive:
            continue
        if (sa.parameters or {}).get(DRY_RUN_PARAM, False):
            continue
        entry = BlockedSchedule(
            sa.id, sa.action_key, sa.target_kind, sa.target_id, sa.schedule_cron
        )
        for host_id, hostname in await _target_hosts(db, sa.target_kind, sa.target_id):
            if host_ids is not None and host_id not in host_ids:
                continue
            if host_id not in checked:
                result = await check_snapshot_possible(db, host_id, timeout=timeout)
                checked[host_id] = [] if result.ok else list(result.reasons)
            if checked[host_id]:
                entry.hosts.append(RefusedHost(host_id, hostname, checked[host_id]))
        if entry.hosts:
            found.append(entry)
    return found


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
