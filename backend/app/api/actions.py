from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import ValidationError
from sqlalchemy import case, exists, func, select, text, update
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer
from sqlalchemy.orm.attributes import set_committed_value

from app.actions.registry import ACTION_REGISTRY, reload_registry_async
from app.actions.run_audit import audit_run_cancelled, audit_run_started
from app.actions.run_target import describe_target
from app.actions.validation import DRY_RUN_PARAM, build_param_model
from app.ai.run_log import FAILURE_WINDOW_SQL, failure_reason
from app.auth.permissions import (
    anywhere,
    param_scope,
    require,
    require_on,
    row_scope,
    visible_filter,
    visible_host_ids,
)
from app.db import get_db
from app.grafana.models import GrafanaInstance
from app.grafana.service import METRICS_DESTINATIONS_PARAM
from app.models.action_run import ActionHostRun, ActionRun
from app.models.host import Host
from app.models.host_group import HostGroup
from app.models.sync_job import JobStatus, SyncJob
from app.models.user import User
from app.schemas.actions import (
    ActionDefinitionOut,
    ActionHostRunOut,
    ActionParameterOut,
    ActionRunOut,
    HostRunEntry,
    RunCreateBody,
    RunHostFailure,
    RunInvestigateBody,
    RunInvestigationOut,
    RunInvestigationRef,
    RunRerunBody,
)
from app.sync.protection import (
    ROLLBACK_REFUSED_DETAIL,
    action_target_refusal,
    is_protected,
    protected_http_error,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/actions", tags=["actions"])
#: The assistant's routes here, included only when it is loaded (C-026).
assistant_router = APIRouter(prefix="/actions", tags=["actions"])


def _definition_to_out(defn) -> ActionDefinitionOut:
    """Convert an ActionDefinition dataclass to ActionDefinitionOut."""
    params = [
        ActionParameterOut(
            key=p.key,
            label=p.label,
            type=p.type,
            default=p.default,
            required=p.required,
            choices=list(p.choices) if p.choices is not None else None,
            help_text=p.help_text,
        )
        for p in defn.parameters
    ]
    return ActionDefinitionOut(
        key=defn.key,
        name=defn.name,
        description=defn.description,
        icon=defn.icon,
        version=defn.version,
        estimated_duration=defn.estimated_duration,
        destructive=defn.destructive,
        allow_on_protected=defn.allow_on_protected,
        supports_group=defn.supports_group,
        supports_host=defn.supports_host,
        supports_fleet=defn.supports_fleet,
        quiesces=defn.quiesces,
        parameters=params,
        pack_name=defn.pack_name,
        winning_pack_id=defn.winning_pack_id,
        unresolved=defn.is_unresolved,
        overridden_from=list(defn.overridden_from),
        post_run_sync=list(defn.post_run_sync),
        post_run_register={
            module: [dict(item) for item in items]
            for module, items in defn.post_run_register.items()
        },
        metrics_backend=defn.metrics_backend,
    )


# ---------------------------------------------------------------------------
# GET /actions — List catalog
# ---------------------------------------------------------------------------


@router.get("/", response_model=list[ActionDefinitionOut])
async def list_actions(
    _: User = Depends(require("hosts.view", scope=anywhere)),
):
    """Return all registered actions from the catalog."""
    return [_definition_to_out(defn) for defn in ACTION_REGISTRY.values()]


@router.get("/snapshot-readiness")
async def snapshot_readiness(
    user: User = Depends(require("actions.run", scope=anywhere)),
    db: AsyncSession = Depends(get_db),
):
    """Enabled schedules the snapshot pre-check would refuse, by host (C-005).

    Each enabled schedule of a destructive action with snapshots on, and
    those of its target hosts that cannot be snapshotted now, with the
    reasons. Only hosts the user may see are checked. ``python -m
    app.actions.snapshot_readiness`` prints the same list. The answer is
    cached for a minute per set of visible hosts (C-068).
    """
    from dataclasses import asdict  # noqa: PLC0415

    from app.actions.snapshot_readiness import cached_blocked_schedules  # noqa: PLC0415
    from app.snapshots.precheck import unsnapshottable_policy  # noqa: PLC0415

    found = await cached_blocked_schedules(db, host_ids=await visible_host_ids(user))
    return {"policy": unsnapshottable_policy(), "schedules": [asdict(f) for f in found]}


@router.post("/refresh")
async def refresh_actions(
    _: User = Depends(require("actions.run")),
    db: AsyncSession = Depends(get_db),
):
    """Sync every enabled pack from its source, then rebuild ACTION_REGISTRY.

    The same as the API does in the background at startup. Returns a
    summary so admins can confirm which packs contributed.

    This used to call a synchronous rebuild that needed psycopg2, which
    unbork does not install. It fell back to the bundled pack alone and
    installed that, so every call dropped every DB pack's actions from
    the API until something rebuilt the registry again (BUG-96).
    """
    from app.packs.service import sync_enabled_packs  # noqa: PLC0415

    await sync_enabled_packs(db)
    registry = await reload_registry_async(db)
    packs = sorted({defn.pack_name for defn in registry.values()})
    return {
        "action_count": len(registry),
        "packs": packs,
    }


# ---------------------------------------------------------------------------
# POST /actions/runs — Create run + dispatch
# ---------------------------------------------------------------------------


@router.post("/runs", response_model=ActionRunOut, status_code=201)
async def create_run(
    body: RunCreateBody,
    user: User = Depends(require("actions.run", scope=anywhere)),
    db: AsyncSession = Depends(get_db),
):
    """Create an action run and dispatch the Celery task."""
    action = _runnable_action(body)
    await require_on(
        user,
        "actions.run",
        hosts=[body.host_id] if body.host_id is not None else [],
        groups=[body.group_id] if body.group_id is not None else [],
    )
    stored_parameters = await _stored_parameters(db, body, action)
    await _require_target(db, body)
    skipped_protected = await _refuse_protected_target(db, body, action)
    await _refuse_duplicate_run(db, body)
    run_id = await _insert_run(db, body, action, stored_parameters, user)
    _dispatch_run(run_id)

    # Reload to return fresh state (host_runs will be empty at this point)
    run = await db.get(ActionRun, run_id)
    out = ActionRunOut.model_validate(run)
    out.skipped_protected = skipped_protected
    return out


# ---------------------------------------------------------------------------
# POST /actions/runs/{id}/rerun — Rerun a finished run, or its failed hosts
# ---------------------------------------------------------------------------

#: A run in one of these has ended.
TERMINAL_RUN_STATUSES = ("succeeded", "partial", "failed", "cancelled")
#: Statuses a run can be retried from: any that has ended.
RERUNNABLE_STATUSES = TERMINAL_RUN_STATUSES


@router.post("/runs/{id}/rerun", response_model=ActionRunOut, status_code=201)
async def rerun_run(
    id: int,
    body: RunRerunBody,
    user: User = Depends(require("actions.run", scope=row_scope(ActionRun, "id"))),
    db: AsyncSession = Depends(get_db),
):
    """Start a new run linked to run ``id`` (C-017): its whole target, or
    with ``failed_only`` only the group members that failed in it.

    The stored parameters are checked against the action as it is now, and
    one it no longer accepts is a 422: the server never drops a parameter.
    The dialog drops them, where the operator sees it."""
    original = await db.get(ActionRun, id)
    if original is None:
        raise HTTPException(status_code=404, detail="Action run not found")
    if original.status not in RERUNNABLE_STATUSES:
        raise HTTPException(
            status_code=409, detail="This run has not finished yet; wait for it to end."
        )
    if original.target_kind == "fleet":
        raise HTTPException(
            status_code=409,
            detail="Fleet runs are started by a schedule; run it again from Scheduled actions.",
        )
    if original.host_id is None and original.group_id is None:
        raise HTTPException(
            status_code=409,
            detail=f"The {original.target_kind} this run targeted was deleted.",
        )

    if body.parameters is not None:
        parameters = body.parameters
    else:
        parameters = {
            k: v for k, v in (original.parameters or {}).items() if not k.startswith("__")
        }
    create = RunCreateBody(
        action_key=original.action_key,
        host_id=original.host_id,
        group_id=original.group_id,
        parameters=parameters,
        parallelism=body.parallelism if body.parallelism is not None else original.parallelism,
        # A bare rerun of a preview stays a preview: never turn it real
        # because a client left the flag out.
        dry_run=(
            body.dry_run
            if body.dry_run is not None
            else bool((original.parameters or {}).get(DRY_RUN_PARAM, False))
        ),
        metrics_destinations=(
            body.metrics_destinations
            if body.metrics_destinations is not None
            else (original.parameters or {}).get(METRICS_DESTINATIONS_PARAM)
        ),
    )
    action = _runnable_action(create)
    stored_parameters = await _stored_parameters(db, create, action)

    subset: list[int] | None = None
    if body.failed_only and original.group_id is not None:
        if not action.supports_host:
            raise HTTPException(
                status_code=409,
                detail=(
                    "This action runs once across the whole group, so it cannot be "
                    "limited to the failed hosts; rerun the whole group."
                ),
            )
        from app.models.host import HostGroupMembership  # noqa: PLC0415

        members = set(
            (
                await db.execute(
                    select(HostGroupMembership.c.host_id).where(
                        HostGroupMembership.c.group_id == original.group_id
                    )
                )
            ).scalars()
        )
        failed = (
            await db.execute(
                select(ActionHostRun.host_id)
                .where(
                    ActionHostRun.action_run_id == original.id,
                    ActionHostRun.status == "failed",
                    ActionHostRun.host_id.is_not(None),
                )
                .order_by(ActionHostRun.id)
            )
        ).scalars()
        subset = []
        for host_id in failed:
            if host_id in members and host_id not in subset:
                subset.append(host_id)
        if not subset:
            raise HTTPException(
                status_code=409,
                detail="No host failed in this run that is still in the group; nothing to rerun.",
            )

    if subset is not None:
        await require_on(user, "actions.run", hosts=subset)
    else:
        await require_on(
            user,
            "actions.run",
            hosts=[create.host_id] if create.host_id is not None else [],
            groups=[create.group_id] if create.group_id is not None else [],
        )
    await _require_target(db, create)
    skipped_protected = await _refuse_protected_target(db, create, action)
    if subset is not None and not action.allow_on_protected:
        skipped = set(skipped_protected)
        if all(h in skipped for h in subset):
            from app.sync.protection import ALL_MEMBERS_PROTECTED_DETAIL  # noqa: PLC0415

            raise HTTPException(status_code=409, detail=ALL_MEMBERS_PROTECTED_DETAIL)
        skipped_protected = [h for h in skipped_protected if h in subset]
    await _refuse_duplicate_run(db, create)
    run_id = await _insert_run(
        db, create, action, stored_parameters, user, rerun_of=original, target_host_ids=subset
    )
    _dispatch_run(run_id)

    run = await db.get(ActionRun, run_id)
    out = ActionRunOut.model_validate(run)
    out.skipped_protected = skipped_protected
    return out


async def _refuse_protected_target(db: AsyncSession, body: RunCreateBody, action) -> list[int]:
    """C-016: 409 when the action may not run on the target; else the
    protected group members the run leaves out (the orchestrator skips them)."""
    refusal, skipped = await action_target_refusal(
        db, action, host_id=body.host_id, group_id=body.group_id
    )
    if refusal is not None:
        raise protected_http_error(refusal)
    return skipped


def _runnable_action(body: RunCreateBody):
    """The registered action the request names, refused when it cannot run
    against the request's target."""
    # Exactly one of host_id / group_id must be set
    if (body.host_id is None) == (body.group_id is None):
        raise HTTPException(
            status_code=422,
            detail="Exactly one of host_id or group_id must be provided.",
        )

    # action_key must exist in registry
    action = ACTION_REGISTRY.get(body.action_key)
    if action is None:
        raise HTTPException(status_code=400, detail="Unknown action")

    # Reject unresolved contested keys before doing anything else.
    # ``is_unresolved`` means "multiple packs declare this key and the
    # operator hasn't pinned a winner" — there is no playbook to
    # dispatch and no global ordering to fall back on.
    if action.is_unresolved:
        raise HTTPException(
            status_code=409,
            detail={
                "kind": "action_unresolved",
                "action_key": action.key,
                "message": (
                    f"Action {action.key!r} has multiple candidate packs and "
                    "no winner pinned. Visit /action-packs to choose one."
                ),
            },
        )

    # Pack-supplied actions need a playbook on disk. Built-in
    # pseudo-actions have ``playbook_path=None`` — they're dispatched
    # via dedicated per-host wrappers in builtin_dispatchers.py and
    # don't need the file-existence check.
    if action.playbook_path is not None and not action.playbook_path.is_file():
        raise HTTPException(status_code=400, detail="Playbook file not found")

    # Check scope support. ``supports_host=False`` actions are
    # group-only — they're dispatched as a single ansible-runner
    # invocation against a flat all-hosts inventory by
    # ``app.tasks.action_group``. Reject host-target submissions up
    # front with a 400 + clear message rather than letting them fall
    # through to a less helpful error later.
    if body.host_id is not None and not action.supports_host:
        raise HTTPException(
            status_code=400,
            detail="This action can only target a group.",
        )
    if body.group_id is not None and not action.supports_group:
        raise HTTPException(
            status_code=422,
            detail="This action does not support group-scoped runs.",
        )
    return action


async def _stored_parameters(db: AsyncSession, body: RunCreateBody, action) -> dict:
    """The run's ``parameters``: the validated submission plus the
    dry-run flag and metrics destinations, which travel with them."""
    # Validate parameters against the action's manifest schema. Catches
    # missing-required, type-mismatch, and unknown-key errors uniformly.
    #
    # ``DRY_RUN_PARAM`` is stripped first, and re-added below from
    # ``body.dry_run``. It is not an action parameter — it is how the flag
    # reaches the Celery task, which receives only ``ActionRun.parameters``
    # — so validating it against the manifest rejected every dry run with
    # "Extra inputs are not permitted". Accepting it from the client here
    # would leave the operator able to set it without asking for a dry run,
    # so it is discarded rather than honoured (BUG-53).
    submitted = {
        k: v
        for k, v in (body.parameters or {}).items()
        if k not in (DRY_RUN_PARAM, METRICS_DESTINATIONS_PARAM)
    }
    try:
        build_param_model(action).model_validate(submitted)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_context=False)) from exc

    stored_parameters = dict(submitted)
    if body.dry_run:
        stored_parameters[DRY_RUN_PARAM] = True
    if body.metrics_destinations:
        if not action.metrics_backend:
            raise HTTPException(
                status_code=422,
                detail="This action does not ship to a metrics destination.",
            )
        for kind, instance_id in body.metrics_destinations.items():
            inst = await db.get(GrafanaInstance, instance_id)
            if inst is None or inst.kind != kind:
                raise HTTPException(
                    status_code=422,
                    detail=f"No {kind} destination with id {instance_id}.",
                )
        stored_parameters[METRICS_DESTINATIONS_PARAM] = dict(body.metrics_destinations)
    return stored_parameters


async def _require_target(db: AsyncSession, body: RunCreateBody) -> None:
    """404 unless the target host/group actually exists."""
    if body.host_id is not None:
        host_exists = await db.scalar(select(Host.id).where(Host.id == body.host_id))
        if host_exists is None:
            raise HTTPException(status_code=404, detail="Host not found")
    if body.group_id is not None:
        group_exists = await db.scalar(select(HostGroup.id).where(HostGroup.id == body.group_id))
        if group_exists is None:
            raise HTTPException(status_code=404, detail="Group not found")


async def _refuse_duplicate_run(db: AsyncSession, body: RunCreateBody) -> None:
    """BUG-139: one run of an action per target at a time. The advisory
    lock only serialises requests (it is released at this request's
    commit), so the check for a run already queued, pending or running
    happens under it every time, not only when the lock is busy. The key
    names the target kind, so host 5 and group 5 do not share it."""
    if body.host_id is not None:
        lock_key = f"actions.{body.action_key}.host.{body.host_id}"
        same_target = ActionRun.host_id == body.host_id
    else:
        lock_key = f"actions.{body.action_key}.group.{body.group_id}"
        same_target = ActionRun.group_id == body.group_id
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": lock_key})
    running = await db.scalar(
        select(ActionRun)
        .where(
            ActionRun.action_key == body.action_key,
            same_target,
            ActionRun.status.in_(["queued", "pending", "running"]),
        )
        .order_by(ActionRun.id)
        .limit(1)
    )
    if running is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "detail": "An identical action is already running",
                "running_run_id": running.id,
            },
        )


async def _insert_run(
    db: AsyncSession,
    body: RunCreateBody,
    action,
    stored_parameters: dict,
    user: User,
    *,
    rerun_of: ActionRun | None = None,
    target_host_ids: list[int] | None = None,
) -> int:
    """Store the ``queued`` ActionRun and commit; returns its id.

    ``rerun_of`` links a rerun to the run it retries and copies that run's
    safety flags; ``target_host_ids`` narrows a group target (C-017)."""
    target_kind, target_label = await describe_target(
        db, host_id=body.host_id, group_id=body.group_id
    )
    extra: dict = {}
    if rerun_of is not None:
        extra = {
            "rerun_of_id": rerun_of.id,
            "snapshot_enabled": rerun_of.snapshot_enabled,
            "verify_enabled": rerun_of.verify_enabled,
            "auto_rollback": rerun_of.auto_rollback,
        }
    if target_host_ids is not None:
        if rerun_of is None:
            raise ValueError("target_host_ids is set only for a rerun of failed hosts")
        extra["target_host_ids"] = target_host_ids
        n = len(target_host_ids)
        what = f"{n} failed host{'' if n == 1 else 's'} of run #{rerun_of.id}"
        target_label = f"{target_label} ({what})"[:255]
    run = ActionRun(
        **extra,
        action_key=body.action_key,
        action_version=action.version,
        host_id=body.host_id,
        group_id=body.group_id,
        target_kind=target_kind,
        target_label=target_label,
        parameters=stored_parameters,
        parallelism=body.parallelism,
        status="queued",
        triggered_by_user_id=user.id,
    )
    db.add(run)
    await db.flush()
    await db.refresh(run)
    await audit_run_started(db, run, origin="api", user_id=user.id)

    run_id = run.id
    await db.commit()
    return run_id


def _dispatch_run(run_id: int) -> None:
    """Send the run to its orchestrator. A failure is logged, not raised:
    the run is stored, and the sweeper fails one that is never picked up."""
    try:
        from app.tasks import celery_app

        celery_app.send_task("app.tasks.action_orchestrator.run_action", args=[run_id])
    except Exception as exc:
        logger.warning("Failed to dispatch actions.run task for run %d: %s", run_id, exc)


# ---------------------------------------------------------------------------
# GET /actions/runs — List runs
# ---------------------------------------------------------------------------


@router.get("/runs", response_model=list[ActionRunOut])
async def list_runs(
    host_id: int | None = Query(default=None),
    group_id: int | None = Query(default=None),
    status: str | None = Query(
        default=None, description="comma-separated run statuses, e.g. failed,partial"
    ),
    since: datetime | None = Query(default=None, description="only runs created at or after"),
    scheduled: bool | None = Query(
        default=None, description="true: only runs a schedule started; false: only the rest"
    ),
    limit: int = Query(default=20, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require("hosts.view", scope=anywhere)),
    db: AsyncSession = Depends(get_db),
):
    """List action runs, newest first, optionally filtered by scope, status,
    age and origin.

    Each row carries ``host_counts`` and ``first_failure`` rather than its
    host rows, so a list of group runs can say "17 ok, 1 failed on media"
    in two extra queries however many runs it holds.
    """
    q = (
        select(ActionRun)
        .options(LIST_RUN_OPTIONS)
        .order_by(ActionRun.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    if host_id is not None:
        q = q.where(ActionRun.host_id == host_id)
    if group_id is not None:
        q = q.where(ActionRun.group_id == group_id)
    if status:
        wanted = [s.strip() for s in status.split(",") if s.strip()]
        if wanted:
            q = q.where(ActionRun.status.in_(wanted))
    if since is not None:
        if since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
        q = q.where(ActionRun.created_at >= since)
    if scheduled is True:
        q = q.where(ActionRun.scheduled_action_id.isnot(None))
    elif scheduled is False:
        q = q.where(ActionRun.scheduled_action_id.is_(None))
    visible = await visible_filter(user, host_col=ActionRun.host_id, group_col=ActionRun.group_id)
    if visible is not None:
        q = q.where(visible)

    result = await db.execute(q)
    return await runs_with_tallies(db, list(result.scalars().all()))


#: Load options for run lists: no ``results`` (read through runs_with_tallies).
LIST_RUN_OPTIONS = defer(ActionRun.results)


async def runs_with_tallies(db: AsyncSession, runs: list[ActionRun]) -> list[ActionRunOut]:
    """``runs`` as list rows: each with ``host_counts`` and ``first_failure``,
    in two extra queries however many runs there are. Also used by the
    merged activity stream (``app/api/activity.py``)."""
    # Results (up to 64 KiB) are for the run page, not for lists: list
    # queries leave the column out (LIST_RUN_OPTIONS), and it reads as None.
    for r in runs:
        if "results" in sa_inspect(r).unloaded:
            set_committed_value(r, "results", None)
    out = [ActionRunOut.model_validate(r).model_copy(update={"results": None}) for r in runs]
    if not out:
        return out

    ids = [r.id for r in out]
    counts = await db.execute(
        select(ActionHostRun.action_run_id, ActionHostRun.status, func.count())
        .where(ActionHostRun.action_run_id.in_(ids))
        .group_by(ActionHostRun.action_run_id, ActionHostRun.status)
    )
    by_run: dict[int, dict[str, int]] = {}
    for run_id, host_status, n in counts.all():
        by_run.setdefault(run_id, {})[host_status] = n

    # Columns, not the entity: ``output`` is up to a mebibyte per host, and
    # only a short window of it from the first failed task is wanted.
    failures = await db.execute(
        select(
            ActionHostRun.id,
            ActionHostRun.action_run_id,
            ActionHostRun.host_id,
            ActionHostRun.hostname,
            Host.hostname,
            ActionHostRun.exit_code,
            ActionHostRun.error_message,
            func.substring(ActionHostRun.output, FAILURE_WINDOW_SQL),
        )
        .outerjoin(Host, Host.id == ActionHostRun.host_id)
        .where(ActionHostRun.action_run_id.in_(ids), ActionHostRun.status == "failed")
        .order_by(ActionHostRun.action_run_id, ActionHostRun.id)
        .distinct(ActionHostRun.action_run_id)
    )
    first_failure: dict[int, RunHostFailure] = {}
    for hr_id, run_id, h_id, run_hostname, hostname, rc, err, window in failures.all():
        first_failure[run_id] = RunHostFailure(
            host_run_id=hr_id,
            host_id=h_id,
            hostname=hostname or run_hostname,
            exit_code=rc,
            error_message=err,
            reason=failure_reason(window),
        )

    for item in out:
        item.host_counts = by_run.get(item.id, {})
        item.first_failure = first_failure.get(item.id)
    return out


# ---------------------------------------------------------------------------
# GET /actions/host-runs — One host's part in every run that reached it
# ---------------------------------------------------------------------------

#: What ``_rollback`` logs when the snapshot restore worked.
_ROLLED_BACK = "[rollback] success=True"


@router.get("/host-runs", response_model=list[HostRunEntry])
async def list_host_runs(
    host_id: int = Query(...),
    since: datetime | None = Query(default=None, description="only runs created at or after"),
    scheduled: bool | None = Query(
        default=None, description="true: only runs a schedule started; false: only the rest"
    ),
    limit: int = Query(default=100, ge=1, le=500),
    _: User = Depends(require("hosts.view", scope=param_scope("host", "host_id"))),
    db: AsyncSession = Depends(get_db),
):
    """Every run that reached this host, newest first, with this host's
    own result.

    ``/runs?host_id=`` only finds runs aimed at the host itself. A host
    usually gets its scheduled work through a group, so its history is
    read from its per-host rows instead, joined to the run each belongs
    to.
    """
    failed = ActionHostRun.status == "failed"
    q = (
        select(
            ActionHostRun.id,
            ActionHostRun.action_run_id,
            ActionRun.action_key,
            ActionRun.status,
            ActionHostRun.status,
            ActionRun.target_kind,
            ActionRun.target_label,
            ActionRun.scheduled_action_id,
            ActionRun.alert_event_id,
            ActionRun.triggered_by_user_id,
            ActionRun.created_at,
            ActionHostRun.started_at,
            ActionHostRun.finished_at,
            ActionHostRun.exit_code,
            ActionHostRun.error_message,
            # Only a failed row needs its log read, and then only a window.
            case((failed, func.substring(ActionHostRun.output, FAILURE_WINDOW_SQL)), else_=None),
            case((failed, func.strpos(ActionHostRun.output, _ROLLED_BACK) > 0), else_=False),
            ActionHostRun.rolled_back_at,
            ActionHostRun.snapshot_taken_at,
            ActionHostRun.rollback_discarded_seconds,
            ActionHostRun.rollback_state,
        )
        .join(ActionRun, ActionRun.id == ActionHostRun.action_run_id)
        .where(ActionHostRun.host_id == host_id)
        .order_by(ActionRun.created_at.desc(), ActionHostRun.id.desc())
        .limit(limit)
    )
    if since is not None:
        if since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
        q = q.where(ActionRun.created_at >= since)
    if scheduled is True:
        q = q.where(ActionRun.scheduled_action_id.isnot(None))
    elif scheduled is False:
        q = q.where(ActionRun.scheduled_action_id.is_(None))

    rows = (await db.execute(q)).all()
    return [
        HostRunEntry(
            host_run_id=hr_id,
            action_run_id=run_id,
            action_key=key,
            run_status=run_status,
            status=host_status,
            target_kind=kind,
            target_label=label,
            scheduled_action_id=sched_id,
            alert_event_id=alert_id,
            triggered_by_user_id=user_id,
            created_at=created,
            started_at=started,
            finished_at=finished,
            exit_code=rc,
            error_message=err,
            reason=failure_reason(window),
            rolled_back=bool(rolled) or rolled_at is not None,
            rolled_back_at=rolled_at,
            snapshot_taken_at=taken_at,
            rollback_discarded_seconds=discarded,
            rollback_state=rollback_state,
        )
        for (
            hr_id,
            run_id,
            key,
            run_status,
            host_status,
            kind,
            label,
            sched_id,
            alert_id,
            user_id,
            created,
            started,
            finished,
            rc,
            err,
            window,
            rolled,
            rolled_at,
            taken_at,
            discarded,
            rollback_state,
        ) in rows
    ]


# ---------------------------------------------------------------------------
# GET /actions/runs/{id} — Single run with host runs
# ---------------------------------------------------------------------------


@router.get("/runs/{id}", response_model=ActionRunOut)
async def get_run(
    id: int,
    _: User = Depends(require("hosts.view", scope=row_scope(ActionRun, "id"))),
    db: AsyncSession = Depends(get_db),
):
    """Return a single action run with all host run details."""
    run = await db.get(ActionRun, id)
    if run is None:
        raise HTTPException(status_code=404, detail="Action run not found")

    stmt = (
        select(ActionHostRun, Host.hostname)
        .outerjoin(Host, Host.id == ActionHostRun.host_id)
        .where(ActionHostRun.action_run_id == id)
        .order_by(ActionHostRun.id)
        # BUG-161: ActionHostRunOut has no output, and each host's is up
        # to 1 MiB (MAX_OUTPUT_BYTES). The run page polls this every few
        # seconds while a run is open; it reads a host's output from
        # /host-runs/{id}/output when it shows it.
        .options(defer(ActionHostRun.output))
    )
    finished = run.status in TERMINAL_RUN_STATUSES
    if not finished:
        # The same for structured results (S-013), up to 64 KiB a host:
        # served once the run has ended, not on every poll while it runs.
        stmt = stmt.options(defer(ActionHostRun.results))
    host_runs = (await db.execute(stmt)).all()

    out = ActionRunOut.model_validate(run)
    if not finished:
        out.results = None  # as the host rows' below, once the run has ended
    out.reruns = list(
        (
            await db.execute(
                select(ActionRun.id).where(ActionRun.rerun_of_id == id).order_by(ActionRun.id)
            )
        ).scalars()
    )
    host_runs_out: list[ActionHostRunOut] = []
    for hr, hostname in host_runs:
        if not finished:
            # Read as None rather than lazy-loaded (which async cannot do).
            set_committed_value(hr, "results", None)
        hr_out = ActionHostRunOut.model_validate(hr)
        # The live name when the host is still there, the dispatch-time
        # snapshot when it is not. The outer join yields NULL for a
        # deleted host, which is the whole reason the snapshot exists.
        hr_out.hostname = hostname or hr.hostname
        host_runs_out.append(hr_out)
    out.host_runs = host_runs_out

    from app.ai.models import AISession

    sessions = (
        await db.execute(
            select(AISession)
            .where(AISession.investigates_action_run_id == id)
            .order_by(AISession.created_at.desc(), AISession.id.desc())
        )
    ).scalars()
    out.investigations = [
        RunInvestigationRef(
            session_id=s.id,
            status=s.status,
            target_host_ids=list(s.target_host_ids or []),
            created_at=s.created_at,
        )
        for s in sessions
    ]
    if run.alert_event_id is not None:
        from app.ai.models import AlertEvent

        out.alertname = (
            await db.execute(
                select(AlertEvent.alertname).where(AlertEvent.id == run.alert_event_id)
            )
        ).scalar_one_or_none()
    return out


# ---------------------------------------------------------------------------
# GET /actions/runs/{id}/hosts/{host_id}/output — Full output text
# ---------------------------------------------------------------------------


@router.get("/runs/{id}/hosts/{host_id}/output")
async def get_host_run_output(
    id: int,
    host_id: int,
    _: User = Depends(require("hosts.view", scope=row_scope(ActionRun, "id"))),
    db: AsyncSession = Depends(get_db),
):
    """Return the raw Ansible output for a specific host run as plain text.

    Addressed by *host* id, so it cannot reach a run whose host has since
    been deleted — ``host_id`` is NULL on those rows and matches nothing.
    Those transcripts are still kept (BUG-77); read them through
    ``/runs/{id}/host-runs/{host_run_id}/output``, which the UI uses for
    every row. This route stays for callers that already have a host id.
    """
    host_run = await db.scalar(
        select(ActionHostRun).where(
            ActionHostRun.action_run_id == id,
            ActionHostRun.host_id == host_id,
        )
    )
    if host_run is None:
        raise HTTPException(status_code=404, detail="Host run not found")

    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(content=host_run.output or "")


@router.get("/runs/{id}/host-runs/{host_run_id}/output")
async def get_host_run_output_by_row(
    id: int,
    host_run_id: int,
    _: User = Depends(require("hosts.view", scope=row_scope(ActionRun, "id"))),
    db: AsyncSession = Depends(get_db),
):
    """Return one host run's raw output, addressed by the row's own id.

    The transcript outlives the host (BUG-77), so the row id is the only
    identifier guaranteed to still resolve. ``id`` is checked against the
    row's parent so a run id cannot be used to read another run's output.
    """
    host_run = await db.scalar(
        select(ActionHostRun).where(
            ActionHostRun.id == host_run_id,
            ActionHostRun.action_run_id == id,
        )
    )
    if host_run is None:
        raise HTTPException(status_code=404, detail="Host run not found")

    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(content=host_run.output or "")


# ---------------------------------------------------------------------------
# POST /actions/runs/{id}/investigate — Hand the run to the assistant
# ---------------------------------------------------------------------------


@assistant_router.post("/runs/{id}/investigate", response_model=RunInvestigationOut)
async def investigate_run(
    id: int,
    response: Response,
    body: RunInvestigateBody | None = None,
    user: User = Depends(require("ai.use", scope=row_scope(ActionRun, "id"))),
    db: AsyncSession = Depends(get_db),
):
    """Start a read-only assistant session about this run, or reopen one.

    The session's mission carries the run's details and an excerpt of each
    host's log; the model reads the rest with ``get_action_run_output``.
    ``host_run_id`` narrows it to that host. A second press for the same
    hosts returns the earlier session (200) unless it failed or was
    stopped; a new one is 201.

    The same gates as the alerts page's investigate button: the kill
    switch, a provider that can run tools, and the budget. Opening an
    existing session needs none of them.
    """
    from app.ai import service
    from app.ai.run_investigation import (
        RunInvestigationRefused,
        existing_investigation,
        investigation_scope,
        start_run_investigation,
    )
    from app.ai.service import AIDisabledError, BudgetExceededError

    run = await db.get(ActionRun, id)
    if run is None:
        raise HTTPException(status_code=404, detail="Action run not found")
    host_run = None
    if body is not None and body.host_run_id is not None:
        host_run = await db.scalar(
            select(ActionHostRun).where(
                ActionHostRun.id == body.host_run_id, ActionHostRun.action_run_id == id
            )
        )
        if host_run is None:
            raise HTTPException(status_code=404, detail="Host run not found")

    try:
        host_runs, host_ids = await investigation_scope(db, run, host_run)
    except RunInvestigationRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    earlier = await existing_investigation(db, run.id, host_ids)
    if earlier is not None:
        return RunInvestigationOut(session_id=earlier.id, created=False)

    try:
        provider = await service.resolve_provider(db, None)
        service.assert_can_investigate(provider)
        await service.assert_within_budget(db, provider)
    except AIDisabledError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except BudgetExceededError as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc

    session = await start_run_investigation(
        db, run, provider, host_runs=host_runs, host_ids=host_ids, host_run=host_run, user=user
    )
    await db.commit()

    from app.tasks import celery_app

    celery_app.send_task("app.tasks.ai_task.run_chat_session", kwargs={"session_id": session.id})
    response.status_code = 201
    return RunInvestigationOut(session_id=session.id, created=True)


# ---------------------------------------------------------------------------
# POST /actions/runs/{id}/cancel — Cancel run
# ---------------------------------------------------------------------------


@router.post("/runs/{id}/cancel")
async def cancel_run(
    id: int,
    user: User = Depends(require("actions.run", scope=row_scope(ActionRun, "id"))),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a run: stop the hosts it has not started, let running ones finish.

    The Redis token tells an orchestrator still driving the run, and a
    group task about to start, to stop. The hosts it has not started are
    cancelled here rather than left to that orchestrator: once it has died,
    or has dispatched everything and returned, nothing else would, and they
    read ``queued`` or ``pending`` for good with the run never showing an
    end (BUG-104). A ``pending`` run is cancelled too. Its token alone
    expired after an hour, and the host queue would then start the run.

    A host already running is left to finish. The run gets its
    ``finished_at`` here when no host is running, otherwise from
    ``finalise_run_if_complete`` when the last one ends.
    """
    run = await db.get(ActionRun, id)
    if run is None:
        raise HTTPException(status_code=404, detail="Action run not found")

    import redis as redis_lib

    from app.config import settings

    r = redis_lib.from_url(settings.redis.url)
    r.setex(f"actions.cancel.{id}", 3600, "1")

    if run.status not in ("queued", "running", "pending"):
        return {"ok": True}

    now = datetime.now(UTC)
    status_before = run.status
    run.status = "cancelled"

    # A deferred ``_builtin.sync`` row stays ``pending`` while the SyncJob it
    # queued does the work, and that job closes it (BUG-81). Once the job is
    # running, the row is as good as running.
    syncing = exists().where(
        SyncJob.origin_action_host_run_id == ActionHostRun.id,
        SyncJob.status == JobStatus.running,
    )
    cancelled_ids = (
        (
            await db.execute(
                update(ActionHostRun)
                .where(
                    ActionHostRun.action_run_id == id,
                    ActionHostRun.status.in_(("queued", "pending")),
                    ~syncing,
                )
                .values(status="cancelled", finished_at=now)
                .returning(ActionHostRun.id)
            )
        )
        .scalars()
        .all()
    )
    if cancelled_ids:
        # Still queued, the job would run the sync the run was cancelled out of.
        await db.execute(
            update(SyncJob)
            .where(
                SyncJob.origin_action_host_run_id.in_(cancelled_ids),
                SyncJob.status == JobStatus.pending,
            )
            .values(status=JobStatus.cancelled, completed_at=now)
        )

    still_running = await db.scalar(
        select(
            exists().where(
                ActionHostRun.action_run_id == id,
                (ActionHostRun.status == "running") | syncing,
            )
        )
    )
    if not still_running:
        run.finished_at = now
    await audit_run_cancelled(db, run, user_id=user.id, status_before=status_before)
    await db.commit()

    try:
        r.publish(f"actions.run.{id}", json.dumps({"event": "status", "status": "cancelled"}))
    except Exception:
        logger.debug("could not publish the cancel", exc_info=True)

    return {"ok": True}


# ---------------------------------------------------------------------------
# POST / DELETE /actions/runs/{id}/host-runs/{host_run_id}/rollback (C-004)
# ---------------------------------------------------------------------------


async def _take_rollback_decision(db: AsyncSession, hr: ActionHostRun, new_state: str) -> None:
    """Move ``hr`` out of ``awaiting_confirmation``, or 409 if someone was first.

    Confirm and decline both read the state before acting. Without this
    compare-and-set, a confirm and a decline sent together both went
    through: the host was reverted while marked declined (so not busy), or
    a decline was overwritten by a revert.
    """
    from sqlalchemy import update

    from app.actions.rollback_policy import AWAITING_CONFIRMATION, ROLLING_BACK

    values: dict = {"rollback_state": new_state}
    if new_state == ROLLING_BACK:
        values["rollback_started_at"] = datetime.now(UTC)
    moved = (
        await db.execute(
            update(ActionHostRun)
            .where(
                ActionHostRun.id == hr.id,
                ActionHostRun.rollback_state == AWAITING_CONFIRMATION,
            )
            .values(**values)
            .returning(ActionHostRun.id)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()
    if moved is None:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Another person already decided this rollback.")


async def _awaiting_host_run(db: AsyncSession, run_id: int, host_run_id: int) -> ActionHostRun:
    from app.actions.rollback_policy import AWAITING_CONFIRMATION

    hr = await db.get(ActionHostRun, host_run_id)
    if hr is None or hr.action_run_id != run_id:
        raise HTTPException(status_code=404, detail="Host run not found")
    if hr.rollback_state != AWAITING_CONFIRMATION:
        raise HTTPException(
            status_code=409,
            detail=f"This host run is not awaiting a rollback (state: {hr.rollback_state}).",
        )
    if hr.host_id is None:
        raise HTTPException(status_code=409, detail="The host has been deleted.")
    return hr


@router.post("/runs/{id}/host-runs/{host_run_id}/rollback", status_code=202)
async def confirm_rollback(
    id: int,
    host_run_id: int,
    user: User = Depends(require("actions.run", scope=row_scope(ActionHostRun, "host_run_id"))),
    db: AsyncSession = Depends(get_db),
):
    """Revert a host whose rollback mode kept the snapshot for confirmation.

    Claims the host the way any op does: under its advisory lock, only
    when nothing else runs on it. ``rolling_back`` holds it until the
    rollback task ends.

    An extension's run gate is asked first (kind ``rollback``), outside the
    lock as every other claim asks it. A refusal or a deferral answers 409
    and leaves the host run awaiting confirmation: nothing is held, the
    person confirms again later.
    """
    from app.actions.rollback_policy import ROLLING_BACK
    from app.api.rollback_gate import gate_rollback
    from app.audit.logger import log_action
    from app.run_gate import RunRequest
    from app.tasks.host_lock import acquire_host_lock, check_host_busy, format_pending_reason

    hr = await _awaiting_host_run(db, id, host_run_id)
    if await is_protected(db, hr.host_id):
        # D-56 (b): a rollback reverts the whole VM, a write like any other.
        raise protected_http_error(ROLLBACK_REFUSED_DETAIL)
    # D-56 (a): an extension (maintenance windows) may refuse or defer it.
    run = await db.get(ActionRun, id)
    await gate_rollback(
        db,
        RunRequest(
            kind="rollback",
            host_ids=(hr.host_id,),
            action_key=run.action_key if run is not None else None,
            user_id=user.id,
            action_run_id=id,
            action_host_run_id=hr.id,
        ),
        audit_prefix="action_rollback",
        entity_type="action_run",
        entity_id=id,
        after_state={"host_run_id": hr.id, "host_id": hr.host_id, "hostname": hr.hostname},
    )
    await acquire_host_lock(db, hr.host_id)
    blocker = await check_host_busy(db, hr.host_id)
    if blocker is not None:
        raise HTTPException(status_code=409, detail=await format_pending_reason(db, blocker))
    await _take_rollback_decision(db, hr, ROLLING_BACK)
    await log_action(
        db,
        action="action_rollback_confirmed",
        entity_type="action_run",
        entity_id=id,
        user_id=user.id,
        after_state={
            "host_run_id": hr.id,
            "host_id": hr.host_id,
            "hostname": hr.hostname,
            "snapshot_name": hr.snapshot_name,
        },
    )
    await db.commit()

    from app.tasks import celery_app

    celery_app.send_task("app.tasks.action_rollback.run_confirmed_rollback", args=[hr.id, user.id])
    return {"ok": True, "rollback_state": ROLLING_BACK}


@router.delete("/runs/{id}/host-runs/{host_run_id}/rollback")
async def decline_rollback(
    id: int,
    host_run_id: int,
    user: User = Depends(require("actions.run", scope=row_scope(ActionHostRun, "host_run_id"))),
    db: AsyncSession = Depends(get_db),
):
    """Keep the host as the failed run left it. The snapshot stays for the reaper.

    A host the run left quiesced is reopened (``unbork_run_outcome=failed``).
    """
    from app.actions.rollback_policy import DECLINED
    from app.audit.logger import log_action

    hr = await _awaiting_host_run(db, id, host_run_id)
    await _take_rollback_decision(db, hr, DECLINED)
    owed = bool(hr.unquiesce_owed)
    await log_action(
        db,
        action="action_rollback_declined",
        entity_type="action_run",
        entity_id=id,
        user_id=user.id,
        after_state={
            "host_run_id": hr.id,
            "host_id": hr.host_id,
            "hostname": hr.hostname,
            "snapshot_name": hr.snapshot_name,
        },
    )
    await db.commit()
    if owed:
        from app.tasks import celery_app

        celery_app.send_task("app.tasks.action_rollback.run_declined_rollback", args=[hr.id])
    return {"ok": True, "rollback_state": DECLINED}


# ---------------------------------------------------------------------------
# GET /actions/runs/{id}/stream — SSE stream
# ---------------------------------------------------------------------------


@router.get("/runs/{id}/stream")
async def stream_run_events(
    id: int,
    _: User = Depends(require("hosts.view", scope=row_scope(ActionRun, "id"))),
    db: AsyncSession = Depends(get_db),
):
    """Server-Sent Events stream for a run. Subscribes to Redis pub/sub channel
    'actions.run.{id}', relays events. Closes when run reaches terminal status.

    Holds no database connection while it streams (BUG-152); see
    ``app.api._sse``.
    """
    from app.api._sse import relay_channel  # noqa: PLC0415

    async def _status() -> str | None:
        run = await db.get(ActionRun, id)
        return run.status if run is not None else None

    return await relay_channel(
        db,
        f"actions.run.{id}",
        _status,
        terminal_states={"succeeded", "failed", "partial", "cancelled"},
        default_event="output",
        not_found="Action run not found",
    )


# ---------------------------------------------------------------------------
# GET /actions/{action_key} — Single action
#
# NOTE: This route must be registered AFTER all /runs* routes.  FastAPI
# evaluates routes in registration order; placing /{action_key} before
# /runs would cause "GET /actions/runs" to be captured by the dynamic
# segment (action_key="runs") and return 404 "Action not found".
# ---------------------------------------------------------------------------


@router.get("/{action_key}", response_model=ActionDefinitionOut)
async def get_action(
    action_key: str,
    _: User = Depends(require("hosts.view", scope=anywhere)),
):
    """Return a single action definition by key."""
    defn = ACTION_REGISTRY.get(action_key)
    if defn is None:
        raise HTTPException(status_code=404, detail="Action not found")
    return _definition_to_out(defn)
