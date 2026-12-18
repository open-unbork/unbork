"""One page of the run stream: sync jobs and action runs, newest first (C-077).

Operations → Runs used to fetch the newest 100 sync jobs, up to 100 action
runs and every host, merge and sort them in the browser and filter there.
Measured on 500 hosts with 20 000 of each: 811 KiB in three requests, most
of it sync job transcripts and the host list, to show 100 rows. This
returns one page of the merged stream, filtered and counted in the
database, with the names of the hosts on that page only.

The stream's words are the browser's (``frontend/lib/activity.ts``):
``kind`` is apply, action, schedule, collect or drift, ``status`` is ok,
failed, running, queued or cancelled. The maps below mirror its
``JOB_STATUS``/``RUN_STATUS`` and ``runToItem``, including the fallback:
any raw status the maps do not name reads as queued. Change both together.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import and_, case, false, func, literal, not_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.api.actions import LIST_RUN_OPTIONS, runs_with_tallies
from app.api.sync import SyncJobResponse, jobs_with_modules
from app.auth.permissions import anywhere, require, visible_filter
from app.db import get_db
from app.models.action_run import ActionRun
from app.models.host import Host
from app.models.sync_job import SyncJob
from app.models.user import User
from app.schemas.actions import ActionRunOut

router = APIRouter(prefix="/activity", tags=["activity"])

Kind = Literal["apply", "action", "schedule", "collect", "drift"]
Status = Literal["ok", "failed", "running", "queued", "cancelled"]

#: Raw statuses per stream status; "queued" is everything else.
_JOB_STATUSES: dict[str, tuple[str, ...]] = {
    "ok": ("success",),
    "failed": ("failed",),
    "running": ("running",),
    "cancelled": ("cancelled",),
}
_RUN_STATUSES: dict[str, tuple[str, ...]] = {
    "ok": ("succeeded", "completed"),
    "failed": ("failed", "partial"),
    "running": ("running",),
    "cancelled": ("cancelled", "skipped"),
}

#: The deepest a page may start. Older runs are a filter away, and an
#: offset this deep is still one index walk.
MAX_OFFSET = 10_000


def _status_is(col, mapping: dict[str, tuple[str, ...]], status: str):
    if status == "queued":
        named = [s for group in mapping.values() for s in group]
        return not_(col.in_(named))
    return col.in_(mapping[status])


def _status_expr(col, mapping: dict[str, tuple[str, ...]]):
    return case(
        *[(col.in_(raw), literal(word)) for word, raw in mapping.items()],
        else_=literal("queued"),
    )


def _run_kind_expr():
    return case(
        (ActionRun.scheduled_action_id.isnot(None), literal("schedule")),
        (ActionRun.action_key == "_builtin.drift_check", literal("drift")),
        (ActionRun.action_key == "_builtin.collect_state", literal("collect")),
        else_=literal("action"),
    )


def _run_kind_is(kind: str):
    sched = ActionRun.scheduled_action_id.isnot(None)
    if kind == "schedule":
        return sched
    if kind == "drift":
        return and_(not_(sched), ActionRun.action_key == "_builtin.drift_check")
    if kind == "collect":
        return and_(not_(sched), ActionRun.action_key == "_builtin.collect_state")
    if kind == "action":
        return and_(
            not_(sched),
            ActionRun.action_key.notin_(("_builtin.drift_check", "_builtin.collect_state")),
        )
    return false()  # apply: sync jobs only


class ActivityPage(BaseModel):
    """The sync jobs and action runs on this page, in the list shapes of
    ``GET /api/sync/jobs`` (transcript left out) and ``GET /api/actions/runs``;
    the client merges them by ``created_at``."""

    jobs: list[SyncJobResponse]
    runs: list[ActionRunOut]
    #: Names of the hosts the page's sync jobs ran on.
    hostnames: dict[int, str]
    #: Rows matching both filters, for the pager.
    total: int
    #: Rows per kind under the status filter, and per status under the
    #: kind filter, so each filter's counts say what picking it would show.
    kinds: dict[str, int]
    statuses: dict[str, int]


@router.get("/runs", response_model=ActivityPage)
async def run_stream(
    kind: Kind | None = Query(default=None),
    status: Status | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user: User = Depends(require("hosts.view", scope=anywhere)),
    db: AsyncSession = Depends(get_db),
) -> ActivityPage:
    jobs_visible = await visible_filter(user, host_col=SyncJob.host_id)
    runs_visible = await visible_filter(
        user, host_col=ActionRun.host_id, group_col=ActionRun.group_id
    )

    def job_where(*, use_kind: bool = True, use_status: bool = True) -> list:
        w = []
        if jobs_visible is not None:
            w.append(jobs_visible)
        if use_kind and kind is not None and kind != "apply":
            w.append(false())
        if use_status and status is not None:
            w.append(_status_is(SyncJob.status, _JOB_STATUSES, status))
        return w

    def run_where(*, use_kind: bool = True, use_status: bool = True) -> list:
        w = []
        if runs_visible is not None:
            w.append(runs_visible)
        if use_kind and kind is not None:
            w.append(_run_kind_is(kind))
        if use_status and status is not None:
            w.append(_status_is(ActionRun.status, _RUN_STATUSES, status))
        return w

    # The page: each side's newest offset+limit by its created_at index,
    # then merged. Ties order by source and id so a page boundary is stable.
    top = offset + limit
    jobs_side = (
        select(literal("job").label("src"), SyncJob.id.label("id"), SyncJob.created_at.label("at"))
        .where(*job_where())
        .order_by(SyncJob.created_at.desc(), SyncJob.id.desc())
        .limit(top)
    )
    runs_side = (
        select(
            literal("run").label("src"), ActionRun.id.label("id"), ActionRun.created_at.label("at")
        )
        .where(*run_where())
        .order_by(ActionRun.created_at.desc(), ActionRun.id.desc())
        .limit(top)
    )
    merged = union_all(jobs_side.subquery().select(), runs_side.subquery().select()).subquery()
    page = (
        await db.execute(
            select(merged.c.src, merged.c.id)
            .order_by(merged.c.at.desc(), merged.c.src, merged.c.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    job_ids = [i for src, i in page if src == "job"]
    run_ids = [i for src, i in page if src == "run"]

    jobs: list[SyncJob] = []
    if job_ids:
        jobs = list(
            (
                await db.execute(
                    select(SyncJob)
                    .options(defer(SyncJob.ansible_output, raiseload=True))
                    .where(SyncJob.id.in_(job_ids))
                )
            ).scalars()
        )
    runs: list[ActionRun] = []
    if run_ids:
        runs = list(
            (
                await db.execute(
                    select(ActionRun).options(LIST_RUN_OPTIONS).where(ActionRun.id.in_(run_ids))
                )
            ).scalars()
        )

    hostnames: dict[int, str] = {}
    if jobs:
        rows = await db.execute(
            select(Host.id, Host.hostname).where(Host.id.in_({j.host_id for j in jobs}))
        )
        hostnames = {hid: name for hid, name in rows.all()}

    # Counts: one GROUP BY (kind, status) per table under visibility alone;
    # each filter's counts are then the other filter applied in Python.
    kinds: dict[str, int] = {}
    statuses: dict[str, int] = {}
    for kind_col, status_col, src, visible in (
        (literal("apply"), _status_expr(SyncJob.status, _JOB_STATUSES), SyncJob, jobs_visible),
        (_run_kind_expr(), _status_expr(ActionRun.status, _RUN_STATUSES), ActionRun, runs_visible),
    ):
        q = select(kind_col, status_col, func.count()).select_from(src)
        if visible is not None:
            q = q.where(visible)
        for k, st, n in (await db.execute(q.group_by(kind_col, status_col))).all():
            if status is None or st == status:
                kinds[k] = kinds.get(k, 0) + n
            if kind is None or k == kind:
                statuses[st] = statuses.get(st, 0) + n

    total = statuses.get(status, 0) if status is not None else sum(statuses.values())

    return ActivityPage(
        jobs=await jobs_with_modules(db, jobs, output=False),
        runs=await runs_with_tallies(db, runs),
        hostnames=hostnames,
        total=total,
        kinds=kinds,
        statuses=statuses,
    )


__all__ = ["router", "ActivityPage", "MAX_OFFSET"]
