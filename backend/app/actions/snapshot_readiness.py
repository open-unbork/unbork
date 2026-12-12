"""Which enabled schedules the snapshot pre-check would stop.

With ``actions.unsnapshottable_host=refuse`` (C-005) a destructive action
with snapshots on is refused for a host that cannot be snapshotted. The
default, ``warn``, runs it anyway. A schedule that runs such an action
against a bare-metal or unmapped host would start failing when the setting
is changed to ``refuse``. This module lists those schedules, with the
hosts and the reasons, so an operator can fix them first:

    python -m app.actions.snapshot_readiness

``GET /api/actions/snapshot-readiness`` answers the same.

A host the check did not reach within :data:`LIST_DEADLINE` is listed
apart, as not checked: unknown, not refused (C-070). Those hosts are
remembered in Redis (:data:`UNCHECKED_KEY`), and the next list, from the
API or the command, checks them first, so a large fleet's tail is not
left unchecked every time.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

logger = logging.getLogger(__name__)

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
class UncheckedHost:
    host_id: int
    hostname: str


@dataclass
class BlockedSchedule:
    schedule_id: int
    action_key: str
    target_kind: str
    target_id: int | None
    schedule_cron: str | None
    #: Hosts the pre-check refuses.
    hosts: list[RefusedHost] = field(default_factory=list)
    #: Hosts not checked within the deadline: unknown, not refused.
    unchecked: list[UncheckedHost] = field(default_factory=list)


#: Redis set of hosts a list did not reach in time; the next list checks
#: them first. Kept for :data:`UNCHECKED_TTL` seconds after the last list.
UNCHECKED_KEY = "snapshot_readiness:unchecked"
UNCHECKED_TTL = 24 * 3600
#: The same, in this process, for when Redis cannot be reached.
_last_unchecked: set[int] = set()


def _redis() -> Any:
    import redis as redis_lib  # noqa: PLC0415

    from app.config import settings  # noqa: PLC0415

    return redis_lib.from_url(settings.redis.url, socket_timeout=2)


def _unchecked_before() -> set[int]:
    try:
        return {int(h) for h in _redis().smembers(UNCHECKED_KEY)}
    except Exception:
        return set(_last_unchecked)


def _remember(checked: set[int], late: set[int]) -> None:
    """Forget the hosts this list checked and remember those it did not.

    Only this list's hosts change: a list narrowed to one user's hosts
    leaves the rest of the set as it was.
    """
    _last_unchecked.difference_update(checked)
    _last_unchecked.update(late)
    try:
        r = _redis()
        if checked:
            r.srem(UNCHECKED_KEY, *checked)
        if late:
            r.sadd(UNCHECKED_KEY, *late)
        r.expire(UNCHECKED_KEY, UNCHECKED_TTL)
    except Exception:
        logger.warning("snapshot readiness: could not record unchecked hosts in Redis")


async def _targets_of(db: Any, schedules: list[Any]) -> dict[int, list[tuple[int, str]]]:
    """Each schedule's target hosts, by schedule id, ordered by hostname.

    Two queries for any number of schedules: the hosts, and the group
    memberships (one query per schedule used to be the cost of a long
    list).
    """
    from app.models.host import Host, HostGroupMembership  # noqa: PLC0415

    host_ids = {sa.target_id for sa in schedules if sa.target_kind == "host"}
    group_ids = {sa.target_id for sa in schedules if sa.target_kind == "group"}
    fleet = any(sa.target_kind not in ("host", "group") for sa in schedules)

    members: dict[int, set[int]] = {}
    if group_ids:
        rows = await db.execute(
            select(HostGroupMembership.c.group_id, HostGroupMembership.c.host_id).where(
                HostGroupMembership.c.group_id.in_(group_ids)
            )
        )
        for group_id, host_id in rows.all():
            members.setdefault(group_id, set()).add(host_id)

    query = select(Host.id, Host.hostname).order_by(Host.hostname)
    if not fleet:
        wanted = host_ids | {h for hs in members.values() for h in hs}
        if not wanted:
            return {sa.id: [] for sa in schedules}
        query = query.where(Host.id.in_(wanted))
    hosts = [(row[0], row[1]) for row in (await db.execute(query)).all()]

    found: dict[int, list[tuple[int, str]]] = {}
    for sa in schedules:
        if sa.target_kind == "host":
            found[sa.id] = [h for h in hosts if h[0] == sa.target_id]
        elif sa.target_kind == "group":
            ids = members.get(sa.target_id, set())
            found[sa.id] = [h for h in hosts if h[0] in ids]
        else:
            found[sa.id] = list(hosts)
    return found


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
    runnable = [
        sa
        for sa in schedules
        if (action := ACTION_REGISTRY.get(sa.action_key)) is not None
        and action.destructive
        and not (sa.parameters or {}).get(DRY_RUN_PARAM, False)
    ]
    hosts_of = await _targets_of(db, runnable)
    targets: list[tuple[Any, list[tuple[int, str]]]] = [
        (
            sa,
            [
                (host_id, hostname)
                for host_id, hostname in hosts_of[sa.id]
                if host_ids is None or host_id in host_ids
            ],
        )
        for sa in runnable
    ]

    # Each host once however many schedules target it, resolved together,
    # and checked at most MAX_CONCURRENT at a time within LIST_DEADLINE
    # (C-068): one by one, three schedules on a 150-host group took tens of
    # seconds, and a node that did not answer cost a timeout per host.
    wanted = list(dict.fromkeys(host_id for _sa, hosts in targets for host_id, _ in hosts))
    # Those the last list did not reach go first (C-070): checked in the
    # same order every time, a fleet past the deadline never saw its tail.
    unchecked_before = _unchecked_before()
    wanted.sort(key=lambda host_id: host_id not in unchecked_before)
    resolved = await providers_for(db, wanted)
    # The checks below are hypervisor calls, up to LIST_DEADLINE long: the
    # request's pooled connection goes back first (BUG-152).
    await release_connection(db)
    results = await check_many(
        {host_id: resolved.get(host_id) for host_id in wanted},
        timeout=timeout,
        deadline=deadline,
    )
    from app.snapshots.precheck import is_not_checked  # noqa: PLC0415

    late = {host_id for host_id, result in results.items() if is_not_checked(result.reasons)}
    _remember(set(results) - late, late)
    found: list[BlockedSchedule] = []
    for sa, hosts in targets:
        entry = BlockedSchedule(
            sa.id, sa.action_key, sa.target_kind, sa.target_id, sa.schedule_cron
        )
        for host_id, hostname in hosts:
            result = results[host_id]
            if host_id in late:
                entry.unchecked.append(UncheckedHost(host_id, hostname))
            elif not result.ok:
                entry.hosts.append(RefusedHost(host_id, hostname, list(result.reasons)))
        if entry.hosts or entry.unchecked:
            found.append(entry)
    return found


_cache: dict[frozenset[int] | None, tuple[float, list[BlockedSchedule]]] = {}
_inflight: dict[frozenset[int] | None, asyncio.Future] = {}


async def cached_blocked_schedules(
    db: Any, *, host_ids: set[int] | None = None
) -> list[BlockedSchedule]:
    """:func:`blocked_schedules`, answered from a cache for
    :data:`CACHE_SECONDS` per set of visible hosts, since each answer is a
    live call per target host. An answer with hosts that were not checked
    in time is not cached.

    Concurrent misses for one set of hosts share one computation (C-070):
    a page opened by several people at once makes one round of hypervisor
    calls, not one each. The cache and the sharing are per API process.
    """
    import time  # noqa: PLC0415

    key = frozenset(host_ids) if host_ids is not None else None
    hit = _cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]

    pending = _inflight.get(key)
    if pending is not None:
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            if not pending.cancelled():
                raise  # this request was cancelled, not the one computing
            # The request computing it went away: compute it here.

    future: asyncio.Future = asyncio.get_running_loop().create_future()
    _inflight[key] = future
    try:
        found = await blocked_schedules(db, host_ids=host_ids)
    except BaseException as exc:
        if isinstance(exc, Exception):
            future.set_exception(exc)
            future.exception()  # retrieved: no "never retrieved" warning without waiters
        else:
            future.cancel()
        raise
    finally:
        if _inflight.get(key) is future:
            del _inflight[key]
    future.set_result(found)
    if any(entry.unchecked for entry in found):
        # A partial answer is not kept: the next request checks again,
        # starting with the hosts this one did not reach.
        return found
    if len(_cache) > 64:
        _cache.clear()
    _cache[key] = (time.monotonic(), found)
    return found


def clear_cache() -> None:
    """Forget every cached answer and the hosts to check first. For tests."""
    _cache.clear()
    _last_unchecked.clear()
    try:
        _redis().delete(UNCHECKED_KEY)
    except Exception:  # noqa: BLE001
        logger.debug("readiness: could not clear %s", UNCHECKED_KEY, exc_info=True)


async def _main() -> int:
    from app.actions.registry import reload_registry_async  # noqa: PLC0415
    from app.db import AsyncSessionLocal  # noqa: PLC0415
    from app.snapshots.precheck import unsnapshottable_policy  # noqa: PLC0415

    async with AsyncSessionLocal() as db:
        await reload_registry_async(db)
        found = await blocked_schedules(db)
    refused = [entry for entry in found if entry.hosts]
    unknown = [entry for entry in found if entry.unchecked]
    if not found:
        print("No enabled schedule would be refused by the snapshot pre-check.")
        return 0
    if refused:
        print(
            f"{len(refused)} enabled schedule(s) run a destructive action with snapshots on "
            "against hosts that cannot be snapshotted:"
        )
        for entry in refused:
            print(f"\n{_describe(entry)}")
            for host in entry.hosts:
                print(f"  {host.hostname}: {'; '.join(host.reasons)}")
        policy = unsnapshottable_policy()
        print(
            "\nWith actions.unsnapshottable_host=refuse these runs fail on those hosts. Map the "
            "hosts to their VMs, turn snapshots off for the schedule, or keep the setting at "
            "warn." + (" (It is warn on this install now.)" if policy == "warn" else "")
        )
    if unknown:
        print(
            f"\nNot checked within {LIST_DEADLINE:g} s, so unknown (run the command again: "
            "these hosts are checked first next time):"
        )
        for entry in unknown:
            print(f"\n{_describe(entry)}")
            for unchecked in entry.unchecked:
                print(f"  {unchecked.hostname}")
    return 1 if refused else 2


def _describe(entry: BlockedSchedule) -> str:
    target = entry.target_kind + (f" {entry.target_id}" if entry.target_id is not None else "")
    return f"schedule {entry.schedule_id}: {entry.action_key} on {target} ({entry.schedule_cron})"


def main() -> None:
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
