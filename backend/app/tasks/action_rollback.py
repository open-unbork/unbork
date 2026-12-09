"""A rollback a person confirmed or declined after the run ended (C-004).

A failed destructive run on a host whose rollback mode is ``confirm`` keeps
its snapshot and ends with the host run ``awaiting_confirmation``. The
confirm route marks it ``rolling_back`` under the host's advisory lock,
which holds the host (``check_host_busy`` source 0b), and sends
:func:`run_confirmed_rollback`: revert through the snapshot provider, wait
for SSH, reopen the host if the run left it quiesced (D-54), delete the
snapshot, and hand the host to the next pending op.

The decline route marks it ``declined`` and sends
:func:`run_declined_rollback`, which only reopens a quiesced host, with
``unbork_run_outcome=failed``. The snapshot stays for the reaper.

What the task did is appended to the host run's output with the same
``[rollback]``, ``[unquiesce]`` and ``[cleanup]`` lines the executors
write.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile

from app.db import with_task_engine
from app.sync.protection import ROLLBACK_REFUSED_DETAIL
from app.tasks import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.action_rollback.run_confirmed_rollback", queue="actions")
def run_confirmed_rollback(host_run_id: int, user_id: int | None = None) -> dict:
    """Revert a host run's kept snapshot that *user_id* confirmed."""
    return asyncio.run(with_task_engine(_finish(host_run_id, revert=True, user_id=user_id)))


@celery_app.task(name="app.tasks.action_rollback.run_declined_rollback", queue="actions")
def run_declined_rollback(host_run_id: int) -> dict:
    """Reopen a quiesced host whose rollback a person declined."""
    return asyncio.run(with_task_engine(_finish(host_run_id, revert=False)))


async def _protected(host_id: int) -> bool:
    from app.db import task_session
    from app.sync.protection import is_protected

    async with task_session() as db:
        return await is_protected(db, host_id)


async def _finish(host_run_id: int, *, revert: bool, user_id: int | None = None) -> dict:
    """Carry out a confirmed or declined rollback. Never raises."""
    import redis as redis_lib
    from sqlalchemy import select

    from app.actions import rollback_policy as rp
    from app.config import settings
    from app.db import task_session
    from app.models.action_run import ActionHostRun
    from app.tasks import action_host as ah

    async with task_session() as db:
        hr = await db.get(ActionHostRun, host_run_id)
        if hr is None:
            return {"host_run_id": host_run_id, "state": None}
        action_run_id, host_id = hr.action_run_id, hr.host_id

    ctx = ah._RunCtx(
        action_run_id=action_run_id,
        host_run_id=host_run_id,
        channel=f"actions.run.{action_run_id}",
        r=redis_lib.from_url(settings.redis.url),
        private_data_dir=tempfile.mkdtemp(prefix="unbork-rollback-"),
    )
    state = rp.ROLLBACK_FAILED if revert else rp.DECLINED
    owed_after: bool | None = None
    try:
        ctx.ssh_key_path = ah._key_tempfile("unbork-rollback-")
        loaded = await _load(ctx, host_run_id)
        if loaded is None:
            ah._log_step(ctx, "[rollback] ERROR: the host or its SSH key is gone")
        else:
            spec, snapshot_name, owed = loaded
            ah._write_ssh_key(ctx.ssh_key_path, spec.private_key_text)
            env = ah._Envelope(snapshot_name=snapshot_name)
            rolled_back = False
            if revert and host_id is not None and await _protected(host_id):
                # Backstop for a host protected after the confirm (D-56).
                ah._log_step(ctx, f"[rollback] refused: {ROLLBACK_REFUSED_DETAIL}")
            elif revert:
                rolled_back = await _revert(ctx, spec, env, user_id=user_id)
                state = rp.ROLLED_BACK if rolled_back else rp.ROLLBACK_FAILED
            else:
                ah._log_step(ctx, f"[rollback] declined; snapshot {snapshot_name} kept")
            reopened = True
            if owed:
                reopened = await _reopen(
                    ctx, spec, outcome="rolled_back" if rolled_back else "failed"
                )
                owed_after = not reopened
            if rolled_back and reopened and env.has_snapshot:
                await ah._delete_snapshot(ctx, spec, env, note="deleted after rollback")
            elif rolled_back and not reopened:
                ah._log_step(ctx, f"[cleanup] snapshot {snapshot_name} kept — unquiesce failed")
    except Exception as exc:
        logger.exception("action_rollback: host_run %d failed", host_run_id)
        ah._log_step(ctx, f"[rollback] ERROR: {exc}")
    finally:
        try:
            async with task_session() as db:
                hr = (
                    await db.execute(select(ActionHostRun).where(ActionHostRun.id == host_run_id))
                ).scalar_one_or_none()
                if hr is not None:
                    hr.rollback_state = state
                    if owed_after is not None:
                        hr.unquiesce_owed = owed_after
                    lines = "\n".join(ctx.step_log)
                    hr.output = f"{hr.output}\n{lines}" if hr.output else lines
                    await db.commit()
        except Exception:
            logger.exception("action_rollback: could not record host_run %d", host_run_id)
        if revert and host_id is not None:
            from app.tasks.host_lock import release_host_queue

            await release_host_queue(host_id, after=f"rollback of host_run_id={host_run_id}")
        ah._remove_workspaces(ctx)
    ah._publish(ctx, {"event": "rollback_state", "host_run_id": host_run_id, "state": state})
    return {"host_run_id": host_run_id, "state": state}


async def _load(ctx, host_run_id: int):
    """``(spec, snapshot name, unquiesce owed)``, or None when the host or key is gone.

    The spec's playbook fields are None when the action left the registry;
    the reopen then says so instead of skipping silently.
    """
    from sqlalchemy import select

    from app.actions.registry import ACTION_REGISTRY, ensure_registry_current
    from app.crypto import decrypt_ssh_key, get_master_key
    from app.db import task_session
    from app.models.action_run import ActionHostRun, ActionRun
    from app.models.host import Host
    from app.models.ssh_key import SSHKey
    from app.tasks import action_host as ah

    async with task_session() as db:
        await ensure_registry_current(db)
        hr = await db.get(ActionHostRun, host_run_id)
        run = await db.get(ActionRun, hr.action_run_id)
        host = await db.get(Host, hr.host_id) if hr.host_id is not None else None
        if host is None or host.ssh_key_id is None:
            return None
        ssh_key = (
            await db.execute(select(SSHKey).where(SSHKey.id == host.ssh_key_id))
        ).scalar_one()
        master_key = get_master_key()
        private_key_text = decrypt_ssh_key(ssh_key.encrypted_private_key, master_key)
        action = ACTION_REGISTRY.get(run.action_key)
        if action is None:
            action = _GoneAction(run.action_key)
        spec = ah._spec_from(run, host, ssh_key, action, master_key, private_key_text)
        return spec, hr.snapshot_name, bool(hr.unquiesce_owed)


class _GoneAction:
    """Stands in for an action no longer in the registry: no playbooks at all."""

    def __init__(self, key: str) -> None:
        self.key = key
        self.playbook_path = ""
        self.destructive = True
        self.roles_paths = ()
        self.verify_playbook_path = None
        self.verify_timeout_seconds = 300
        self.quiesce_playbook_path = None
        self.unquiesce_playbook_path = None
        self.quiesce_timeout_seconds = 300
        self.ai_verify_prompt = None
        self.ai_verify_fail_closed = False
        self.playbook_timeout_seconds = None
        self.metrics_backend = None
        self.post_run_sync = ()
        self.post_run_register = {}


async def _revert(ctx, spec, env, *, user_id: int | None = None) -> bool:
    """Restore the snapshot through the host's provider.

    Recorded as a ``confirmed`` rollback by *user_id* (C-006). Whether the
    snapshot holds memory is read from the provider's list.
    """
    from app.db import task_session
    from app.snapshots import SnapshotError, provider_for
    from app.tasks import action_host as ah

    try:
        async with task_session() as db:
            found = await provider_for(db, spec.host_id)
    except SnapshotError as exc:
        ah._log_step(ctx, f"[rollback] ERROR: {exc}")
        return False
    if found is None:
        ah._log_step(
            ctx,
            f"[rollback] ERROR: {spec.host_hostname} no longer has a VM mapping; restore "
            f"snapshot {env.snapshot_name} in the hypervisor by hand",
        )
        return False
    env.provider, env.vm = found
    try:
        env.include_ram = any(
            s.name == env.snapshot_name and s.include_ram for s in await env.provider.list(env.vm)
        )
    except Exception:
        env.include_ram = False
    _log = f"[rollback] confirmed: restoring {spec.host_hostname} to {env.snapshot_name}"
    ah._log_step(ctx, _log)
    return await ah._rollback(ctx, spec, env, trigger="confirmed", user_id=user_id)


async def _reopen(ctx, spec, *, outcome: str) -> bool:
    """Run the action's unquiesce playbook against the host. Returns whether it passed."""
    from app.tasks import action_host as ah

    if spec.unquiesce_playbook_path is None:
        ah._log_step(
            ctx,
            f"[unquiesce] ERROR: action '{spec.action_key}' is no longer in the registry or "
            "has no unquiesce playbook; the host is still closed. Run the action's unquiesce "
            "playbook by hand.",
        )
        return False
    inventory_json, extra_vars, _dry_run = await ah._build_inventory(ctx, spec, ctx.ssh_key_path)
    ctx.quiesced = True
    ctx.hook_spec = spec
    ctx.hook_inventory_json = inventory_json
    ctx.hook_extra_vars = dict(extra_vars or {})
    ok, error = await ah._unquiesce_if_needed(ctx, outcome=outcome)
    if not ok:
        ah._log_step(ctx, f"[unquiesce] {error}")
    return ok
