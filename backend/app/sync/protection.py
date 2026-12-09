"""Protected hosts (C-016): unbork never writes configuration to them.

A protected host stays inventoried and watched: facts collection, drift
checks and metrics keep running. Every path that would write desired
configuration checks here first, at the API (a 409 before any job row
exists) and again where the work starts (a backstop for anything queued
before the flag was set).
"""

from __future__ import annotations

from collections.abc import Iterable

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.host import Host

PROTECTED_CODE = "host_protected"
PROTECTED_DETAIL = "Host is protected: unbork does not write configuration to it."
#: What an action run is told when its manifest does not opt in.
ACTION_REFUSED_DETAIL = (
    "Host is protected: this action does not declare allow_on_protected, so it does not run there."
)
#: A kept rollback is not confirmed on a protected host (D-56): reverting
#: the VM writes to it. Declining stays possible.
ROLLBACK_REFUSED_DETAIL = (
    "Host is protected: a rollback reverts the whole VM, so it is refused. "
    "Lift the protection to roll back, or keep the host as it is."
)
ALL_MEMBERS_PROTECTED_DETAIL = (
    "Every host in this group is protected, and this action does not declare allow_on_protected."
)


class HostProtected(Exception):
    """Raised where work starts on a host that is protected."""

    def __init__(self, host_id: int, message: str = PROTECTED_DETAIL) -> None:
        super().__init__(message)
        self.host_id = host_id
        self.message = message


def protected_http_error(message: str = PROTECTED_DETAIL) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": PROTECTED_CODE, "message": message})


def refuse_if_protected(host: Host | None) -> None:
    """Raise the API's 409 when ``host`` is protected. A missing host passes."""
    if host is not None and host.protected:
        raise protected_http_error()


async def is_protected(db: AsyncSession, host_id: int) -> bool:
    return bool(await db.scalar(select(Host.protected).where(Host.id == host_id)))


async def protected_ids(db: AsyncSession, host_ids: Iterable[int]) -> set[int]:
    """The protected hosts among ``host_ids``."""
    ids = list(host_ids)
    if not ids:
        return set()
    rows = await db.execute(select(Host.id).where(Host.id.in_(ids), Host.protected.is_(True)))
    return {r[0] for r in rows.all()}


async def split_protected(db: AsyncSession, host_ids: list[int]) -> tuple[list[int], list[int]]:
    """``(writable, protected)``, each in the order given."""
    shielded = await protected_ids(db, host_ids)
    return [h for h in host_ids if h not in shielded], [h for h in host_ids if h in shielded]


async def action_target_refusal(
    db: AsyncSession, action, *, host_id: int | None, group_id: int | None
) -> tuple[str | None, list[int]]:
    """Whether an action may run on a target, as ``(refusal, skipped)``.

    ``refusal`` is the reason it may not run at all: a protected host, or
    a group whose every member is protected. ``skipped`` lists the
    protected members a group run leaves out. An action that declares
    ``allow_on_protected`` is never refused.
    """
    if getattr(action, "allow_on_protected", False):
        return None, []
    if host_id is not None:
        return (ACTION_REFUSED_DETAIL if await is_protected(db, host_id) else None), []
    if group_id is None:
        return None, []
    from app.models.host import HostGroupMembership  # noqa: PLC0415

    rows = await db.execute(
        select(HostGroupMembership.c.host_id).where(HostGroupMembership.c.group_id == group_id)
    )
    writable, shielded = await split_protected(db, [r[0] for r in rows.all()])
    if shielded and not writable:
        return ALL_MEMBERS_PROTECTED_DETAIL, shielded
    return None, shielded


async def refuse_protected_host(host_id: int, db: AsyncSession = Depends(get_db)) -> None:
    """Route dependency for every host-targeted sync: 409 before a job exists.

    ``tests/test_protected_hosts.py`` walks the routes and fails when a
    ``POST /hosts/{host_id}/sync`` or ``/bulk`` route lacks it.
    """
    if await is_protected(db, host_id):
        raise protected_http_error()
