"""Rerun a finished run, or only its failed hosts (C-017).

``POST /api/actions/runs/{id}/rerun`` re-checks the stored parameters
against the action as it is now, narrows a group run to the members that
failed, and links the new run to the original.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import delete, select

from app.auth.permissions import (
    ANYWHERE,
    GLOBAL,
    set_permission_resolver,
    set_visible_groups_resolver,
    set_visible_hosts_resolver,
)
from app.models.action_run import ActionHostRun, ActionRun
from app.models.audit_log import AuditLog
from app.models.host import HostGroupMembership
from app.tasks.action_orchestrator import _resolve_target_host_ids
from tests.conftest import create_group, create_host
from tests.test_permissions import _client

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("sample_pack")]


@pytest.fixture(autouse=True)
def stub_dispatch():
    with patch("app.api.actions._dispatch_run") as m:
        yield m


async def _group_run(db, statuses: dict[str, str], *, action_key="linux-upgrade", **kw):
    """A finished group run whose hosts ended in ``statuses`` (name → status)."""
    group = await create_group(db, name=f"g-{uuid.uuid4().hex[:6]}")
    hosts = {}
    for name in statuses:
        hosts[name] = await create_host(
            db, hostname=f"{name}-{uuid.uuid4().hex[:6]}", group_ids=[group.id]
        )
    run = ActionRun(
        action_key=action_key,
        action_version="1.0.0",
        group_id=group.id,
        target_kind="group",
        target_label=group.name,
        parameters=kw.pop("parameters", {"auto_reboot": False, "__dry_run": True}),
        parallelism=kw.pop("parallelism", 2),
        status=kw.pop("status", "partial"),
        snapshot_enabled=False,
        verify_enabled=True,
        auto_rollback=False,
    )
    db.add(run)
    await db.flush()
    for name, status in statuses.items():
        db.add(
            ActionHostRun(
                action_run_id=run.id,
                host_id=hosts[name].id,
                hostname=hosts[name].hostname,
                status=status,
            )
        )
    await db.flush()
    return run, group, hosts


async def test_rerun_failed_hosts_targets_exactly_them(superuser_client, db, stub_dispatch):
    run, group, hosts = await _group_run(db, {"a": "succeeded", "b": "failed", "c": "failed"})

    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["rerun_of_id"] == run.id
    assert body["target_host_ids"] == [hosts["b"].id, hosts["c"].id]
    assert body["group_id"] == group.id
    assert "2 failed hosts of run" in body["target_label"]
    # Safety flags come from the original. Of the internal keys only the
    # dry-run flag is carried, when the request leaves it out.
    assert (body["snapshot_enabled"], body["verify_enabled"], body["auto_rollback"]) == (
        False,
        True,
        False,
    )
    assert body["parameters"] == {"auto_reboot": False, "__dry_run": True}
    assert body["parallelism"] == 2
    stub_dispatch.assert_called_once_with(body["id"])

    new = await db.get(ActionRun, body["id"])
    assert await _resolve_target_host_ids(db, new) == [hosts["b"].id, hosts["c"].id]

    audit = (
        await db.execute(
            select(AuditLog).where(
                AuditLog.entity_type == "action_run",
                AuditLog.entity_id == body["id"],
                AuditLog.action == "action_run.started",
            )
        )
    ).scalar_one()
    assert audit.after_state["rerun_of_id"] == run.id
    assert audit.after_state["target_host_ids"] == [hosts["b"].id, hosts["c"].id]

    detail = (await superuser_client.get(f"/api/actions/runs/{run.id}")).json()
    assert detail["reruns"] == [body["id"]]


async def test_orchestrator_skips_a_host_that_left_the_group(superuser_client, db):
    run, group, hosts = await _group_run(db, {"a": "succeeded", "b": "failed", "c": "failed"})
    body = (await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})).json()
    await db.execute(
        delete(HostGroupMembership).where(
            HostGroupMembership.c.host_id == hosts["c"].id,
            HostGroupMembership.c.group_id == group.id,
        )
    )
    new = await db.get(ActionRun, body["id"])
    assert await _resolve_target_host_ids(db, new) == [hosts["b"].id]


async def test_resolver_keeps_the_target_order_and_ignores_strangers(db):
    group = await create_group(db)
    a = await create_host(db, hostname=f"a-{uuid.uuid4().hex[:6]}", group_ids=[group.id])
    b = await create_host(db, hostname=f"b-{uuid.uuid4().hex[:6]}", group_ids=[group.id])
    stranger = await create_host(db, hostname=f"s-{uuid.uuid4().hex[:6]}")
    run = SimpleNamespace(
        host_id=None, group_id=group.id, target_host_ids=[stranger.id, b.id, a.id]
    )
    group_order = await _resolve_target_host_ids(
        db, SimpleNamespace(host_id=None, group_id=group.id, target_host_ids=None)
    )
    assert sorted(group_order) == sorted([a.id, b.id])
    # The subset comes back in the group's order, not the order it was named in.
    assert await _resolve_target_host_ids(db, run) == group_order


async def test_whole_target_rerun_is_linked(superuser_client, db):
    run, group, _ = await _group_run(db, {"a": "succeeded", "b": "succeeded"}, status="succeeded")
    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 409
    assert "nothing to rerun" in resp.text

    resp = await superuser_client.post(
        f"/api/actions/runs/{run.id}/rerun", json={"failed_only": False}
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["rerun_of_id"] == run.id
    assert body["target_host_ids"] is None
    assert body["target_label"] == group.name


async def test_failed_host_no_longer_in_the_group_is_not_rerun(superuser_client, db):
    run, group, hosts = await _group_run(db, {"a": "succeeded", "b": "failed"})
    await db.execute(
        delete(HostGroupMembership).where(HostGroupMembership.c.host_id == hosts["b"].id)
    )
    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 409


async def test_cancelled_and_skipped_hosts_are_not_failed(superuser_client, db):
    run, _, hosts = await _group_run(
        db, {"a": "cancelled", "b": "skipped", "c": "failed"}, status="cancelled"
    )
    body = (await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})).json()
    assert body["target_host_ids"] == [hosts["c"].id]


async def test_host_targeted_run_reruns_its_host(superuser_client, db):
    host = await create_host(db)
    run = ActionRun(
        action_key="linux-upgrade",
        action_version="1.0.0",
        host_id=host.id,
        target_kind="host",
        target_label=host.hostname,
        parameters={},
        parallelism=1,
        status="failed",
    )
    db.add(run)
    await db.flush()
    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 201, resp.text
    assert resp.json()["host_id"] == host.id
    assert resp.json()["target_host_ids"] is None


async def test_parameter_the_manifest_no_longer_declares_is_422(superuser_client, db):
    run, _, _ = await _group_run(
        db, {"a": "failed"}, parameters={"auto_reboot": False, "gone_param": 1}
    )
    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 422
    assert await db.scalar(select(ActionRun).where(ActionRun.rerun_of_id == run.id)) is None


async def test_value_the_manifest_no_longer_accepts_is_422(superuser_client, db):
    run, _, _ = await _group_run(db, {"a": "failed"}, parameters={"auto_reboot": "maybe"})
    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 422


async def test_parameters_from_the_request_replace_the_stored_ones(superuser_client, db):
    run, _, _ = await _group_run(
        db, {"a": "failed"}, parameters={"auto_reboot": False, "gone_param": 1}
    )
    resp = await superuser_client.post(
        f"/api/actions/runs/{run.id}/rerun",
        json={"parameters": {"auto_reboot": True}, "parallelism": 5, "dry_run": True},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["parameters"] == {"auto_reboot": True, "__dry_run": True}
    assert body["parallelism"] == 5


async def test_removed_action_is_400(superuser_client, db):
    run, _, _ = await _group_run(db, {"a": "failed"}, action_key="gone-action", parameters={})
    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 400


async def test_unresolved_action_is_409(superuser_client, db):
    from app.actions.registry import ACTION_REGISTRY

    run, _, _ = await _group_run(db, {"a": "failed"}, parameters={})
    action = ACTION_REGISTRY["linux-upgrade"]
    with patch.object(type(action), "is_unresolved", new=property(lambda self: True)):
        resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 409
    assert resp.json()["detail"]["kind"] == "action_unresolved"


async def test_group_dispatch_action_refuses_a_subset(superuser_client, db):
    run, _, _ = await _group_run(
        db,
        {"a": "succeeded", "b": "failed"},
        action_key="k8s-upgrade",
        parameters={"target_version": "1.31.0"},
    )
    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 409
    assert "whole group" in resp.text
    resp = await superuser_client.post(
        f"/api/actions/runs/{run.id}/rerun", json={"failed_only": False}
    )
    assert resp.status_code == 201, resp.text


@pytest.mark.parametrize("status", ["queued", "pending", "running"])
async def test_unfinished_run_is_409(superuser_client, db, status):
    run, _, _ = await _group_run(db, {"a": "failed"}, status=status)
    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 409


async def test_missing_run_is_404(superuser_client):
    resp = await superuser_client.post("/api/actions/runs/999999999/rerun", json={})
    assert resp.status_code == 404


async def test_fleet_and_deleted_targets_are_409(superuser_client, db):
    fleet = ActionRun(
        action_key="linux-upgrade",
        action_version="1.0.0",
        target_kind="fleet",
        target_label="All hosts",
        parameters={},
        parallelism=1,
        status="failed",
    )
    gone = ActionRun(
        action_key="linux-upgrade",
        action_version="1.0.0",
        target_kind="group",
        target_label="old group",
        parameters={},
        parallelism=1,
        status="failed",
    )
    db.add_all([fleet, gone])
    await db.flush()
    for run in (fleet, gone):
        resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
        assert resp.status_code == 409, resp.text


async def test_a_second_rerun_while_one_is_queued_is_409(superuser_client, db):
    run, _, _ = await _group_run(db, {"a": "failed"})
    assert (
        await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    ).status_code == 201
    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 409


async def test_deleting_the_original_keeps_the_rerun(superuser_client, db):
    run, _, _ = await _group_run(db, {"a": "failed"})
    body = (await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})).json()
    await db.execute(delete(ActionRun).where(ActionRun.id == run.id))
    db.expire_all()
    new = await db.get(ActionRun, body["id"])
    assert new is not None
    assert new.rerun_of_id is None


async def test_viewer_is_403(app, db):
    run, _, _ = await _group_run(db, {"a": "failed"})
    client, _ = await _client(app, db, "viewer")
    try:
        resp = await client.post(f"/api/actions/runs/{run.id}/rerun", json={})
        assert resp.status_code == 403
    finally:
        await client.aclose()


async def test_scoped_user_needs_the_right_on_every_failed_host(app, db):
    run, group, hosts = await _group_run(db, {"a": "succeeded", "b": "failed", "c": "failed"})
    grant_hosts = {hosts["a"].id, hosts["b"].id}
    perms = frozenset({"hosts.view", "actions.run"})

    async def permissions(user, scope):
        resolved = await scope.resolve() if scope is not None else GLOBAL
        if resolved == ANYWHERE:
            return perms
        if resolved.kind == "group" and resolved.id == group.id:
            return perms
        if resolved.kind == "host" and resolved.id in grant_hosts:
            return perms
        return frozenset()

    async def visible_hosts(user):
        return set(grant_hosts)

    async def visible_groups(user):
        return {group.id}

    set_permission_resolver(permissions)
    set_visible_hosts_resolver(visible_hosts)
    set_visible_groups_resolver(visible_groups)
    client, _ = await _client(app, db, None)
    try:
        resp = await client.post(f"/api/actions/runs/{run.id}/rerun", json={})
        assert resp.status_code == 403
        grant_hosts.add(hosts["c"].id)
        resp = await client.post(f"/api/actions/runs/{run.id}/rerun", json={})
        assert resp.status_code == 201, resp.text
    finally:
        set_permission_resolver(None)
        set_visible_hosts_resolver(None)
        set_visible_groups_resolver(None)
        await client.aclose()


async def test_protected_failed_hosts_are_refused(superuser_client, db):
    from app.models.host import Host

    run, _, hosts = await _group_run(db, {"a": "succeeded", "b": "failed"})
    host_b = await db.get(Host, hosts["b"].id)
    host_b.protected = True
    await db.flush()
    resp = await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})
    assert resp.status_code == 409


async def test_a_bare_rerun_of_a_preview_stays_a_preview(superuser_client, db, stub_dispatch):
    run, _group, _hosts = await _group_run(db, {"a": "failed"})  # stored with __dry_run
    body = (await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})).json()
    new = await db.get(ActionRun, body["id"])
    assert new.parameters.get("__dry_run") is True
    new.status = "succeeded"  # out of the way of the duplicate-run check
    await db.flush()

    real = (
        await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={"dry_run": False})
    ).json()
    assert not (await db.get(ActionRun, real["id"])).parameters.get("__dry_run")


async def test_the_run_says_which_named_hosts_left_the_target(superuser_client, db):
    from contextlib import asynccontextmanager

    from app.tasks.action_orchestrator import _start_run

    run, group, hosts = await _group_run(db, {"a": "succeeded", "b": "failed", "c": "failed"})
    body = (await superuser_client.post(f"/api/actions/runs/{run.id}/rerun", json={})).json()
    await db.execute(
        delete(HostGroupMembership).where(
            HostGroupMembership.c.host_id == hosts["c"].id,
            HostGroupMembership.c.group_id == group.id,
        )
    )

    @asynccontextmanager
    async def _session():
        yield db

    with patch("app.db.task_session", new=_session):
        started = await _start_run(body["id"], "orch-1")
    new = await db.get(ActionRun, body["id"])
    assert started is not None and len(started.host_run_ids) == 1
    assert new.error_message == (
        "1 of the hosts this run was limited to left the target before it started and were not run."
    )
