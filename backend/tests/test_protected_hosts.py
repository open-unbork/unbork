"""Protected hosts (C-016): unbork never writes configuration to them.

One class per layer: the host API (audit, who may lift it), the sync
routes, the group fan-outs, the orchestrator backstop, CA certificates,
the post-run hooks, GitOps, action runs and schedules, and the
assistant's SSH tool. A route-walking test fails when a new host sync
route forgets the refusal.
"""

# ruff: noqa: F811
from __future__ import annotations

import dataclasses
import os
import re
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import func, select

from app.models.action_run import ActionHostRun, ActionRun
from app.models.audit_log import AuditLog
from app.models.sync_job import SyncJob
from app.sync.protection import (
    ACTION_REFUSED_DETAIL,
    PROTECTED_DETAIL,
    refuse_protected_host,
)
from tests.conftest import create_group, create_host, create_ssh_key
from tests.test_action_host import (  # noqa: F401 - fixtures used by name
    bypass_preflight,
    fake_redis,
    patch_task_session,
)
from tests.test_permissions import _routes

pytestmark = [pytest.mark.integration]


async def _protected_host(db, *, hostname=None, group_ids=None, protected=True):
    key = await create_ssh_key(db)
    host = await create_host(db, hostname=hostname, ssh_key_id=key.id, group_ids=group_ids)
    host.protected = protected
    await db.flush()
    return host


async def _job_count(db, host_id: int) -> int:
    return await db.scalar(
        select(func.count()).select_from(SyncJob).where(SyncJob.host_id == host_id)
    )


@pytest.fixture
def no_dispatch():
    """Catch every Celery dispatch the API layer could make."""
    with (
        patch("celery.app.task.Task.delay") as delay,
        patch("celery.app.base.Celery.send_task") as send,
    ):
        yield delay, send


# ---------------------------------------------------------------------------
# The host API
# ---------------------------------------------------------------------------


class TestTheFlag:
    async def test_setting_and_lifting_it_is_audited(self, superuser_client, db):
        host = await create_host(db, hostname="flag-audit")
        await db.commit()

        resp = await superuser_client.put(f"/api/hosts/{host.id}", json={"protected": True})
        assert resp.status_code == 200, resp.text
        assert resp.json()["protected"] is True
        resp = await superuser_client.put(f"/api/hosts/{host.id}", json={"protected": False})
        assert resp.status_code == 200, resp.text
        assert resp.json()["protected"] is False

        rows = (
            (
                await db.execute(
                    select(AuditLog)
                    .where(
                        AuditLog.entity_id == host.id,
                        AuditLog.action == "host_protection_changed",
                    )
                    .order_by(AuditLog.id)
                )
            )
            .scalars()
            .all()
        )
        assert [(r.before_state["protected"], r.after_state["protected"]) for r in rows] == [
            (False, True),
            (True, False),
        ]

    async def test_an_operator_can_set_it_but_not_lift_it(
        self, regular_user_client, superuser_client, db
    ):
        host = await create_host(db, hostname="flag-operator")
        await db.commit()

        resp = await regular_user_client.put(f"/api/hosts/{host.id}", json={"protected": True})
        assert resp.status_code == 200, resp.text

        resp = await regular_user_client.put(f"/api/hosts/{host.id}", json={"protected": False})
        assert resp.status_code == 403
        assert resp.json()["detail"] == "Only an admin can lift a host's protection."
        await db.refresh(host)
        assert host.protected is True

        # Saving the form unchanged is not lifting it.
        resp = await regular_user_client.put(
            f"/api/hosts/{host.id}", json={"protected": True, "ssh_port": 22}
        )
        assert resp.status_code == 200, resp.text

        resp = await superuser_client.put(f"/api/hosts/{host.id}", json={"protected": False})
        assert resp.status_code == 200

    async def test_the_list_carries_it(self, superuser_client, db):
        host = await _protected_host(db, hostname="flag-list")
        await db.commit()
        rows = (await superuser_client.get("/api/hosts/summary")).json()
        assert next(r for r in rows if r["id"] == host.id)["protected"] is True


# ---------------------------------------------------------------------------
# Host-targeted sync routes
# ---------------------------------------------------------------------------

HOST_SYNC_ROUTES = [
    ("/api/sync/hosts/{id}/sync", None),
    ("/api/sync/hosts/{id}/bulk", {"module_filter": None}),
    ("/api/hosts-mgmt/hosts/{id}/sync", None),
    ("/api/linux-users/hosts/{id}/sync", None),
    ("/api/packages/hosts/{id}/sync", None),
    ("/api/resolver/hosts/{id}/sync", None),
    ("/api/cron/hosts/{id}/sync", None),
    ("/api/services/hosts/{id}/sync", None),
]


def _host_sync_routes(app) -> dict[str, object]:
    """Every ``POST .../hosts/{host_id}/sync|bulk`` route, path to dependant."""
    pattern = re.compile(r"/hosts/\{host_id\}/(sync|bulk)$")
    return {
        route.path: route.dependant
        for method, route in _routes(app)
        if method == "POST" and pattern.search(route.path)
    }


class TestHostSyncRoutes:
    def test_every_host_sync_route_refuses_a_protected_host(self, app):
        """A new ``POST .../hosts/{host_id}/sync`` route must take the refusal."""
        routes = _host_sync_routes(app)
        assert routes, "no host sync routes found"
        missing = [
            path
            for path, dependant in routes.items()
            if refuse_protected_host not in {d.call for d in dependant.dependencies}
        ]
        assert missing == []

    def test_the_table_below_names_every_route(self, app):
        named = {p.replace("{id}", "{host_id}") for p, _ in HOST_SYNC_ROUTES}
        assert set(_host_sync_routes(app)) == named

    @pytest.mark.parametrize(("path", "body"), HOST_SYNC_ROUTES)
    async def test_409_and_no_job(self, superuser_client, db, no_dispatch, path, body):
        group = await create_group(db)
        host = await _protected_host(db, group_ids=[group.id])
        await db.commit()

        url = path.format(id=host.id)
        resp = await (
            superuser_client.post(url, json=body)
            if body is not None
            else superuser_client.post(url)
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"] == {"code": "host_protected", "message": PROTECTED_DETAIL}
        assert await _job_count(db, host.id) == 0

    async def test_plan_and_preview_still_read(self, superuser_client, db):
        host = await _protected_host(db)
        await db.commit()
        resp = await superuser_client.post(f"/api/sync/hosts/{host.id}/plan")
        assert resp.status_code != 409

    async def test_lifting_it_restores_sync(self, superuser_client, db, no_dispatch):
        group = await create_group(db)
        host = await _protected_host(db, group_ids=[group.id])
        host.protected = False
        await db.commit()
        resp = await superuser_client.post(
            f"/api/sync/hosts/{host.id}/bulk", json={"module_filter": None}
        )
        assert resp.status_code == 201, resp.text
        assert await _job_count(db, host.id) == 1


# ---------------------------------------------------------------------------
# Group fan-outs
# ---------------------------------------------------------------------------


class TestGroupSync:
    async def _group(self, db):
        group = await create_group(db)
        shielded = await _protected_host(db, group_ids=[group.id])
        open_key = await create_ssh_key(db)
        writable = await create_host(db, ssh_key_id=open_key.id, group_ids=[group.id])
        await db.commit()
        return group, shielded, writable

    async def test_firewall_group_sync_skips_the_protected_member(
        self, superuser_client, db, no_dispatch
    ):
        group, shielded, writable = await self._group(db)
        resp = await superuser_client.post(f"/api/sync/groups/{group.id}/sync")
        assert resp.status_code == 201, resp.text
        assert resp.json() == {"triggered": 1, "skipped": 0, "skipped_protected": [shielded.id]}
        assert await _job_count(db, shielded.id) == 0
        assert await _job_count(db, writable.id) == 1

    async def test_group_bulk_sync_skips_the_protected_member(
        self, superuser_client, db, no_dispatch
    ):
        group, shielded, writable = await self._group(db)
        resp = await superuser_client.post(
            f"/api/sync/groups/{group.id}/bulk", json={"module_filter": None}
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["skipped_protected"] == [shielded.id]
        assert len(body["triggered_job_ids"]) == 1
        assert await _job_count(db, shielded.id) == 0
        assert await _job_count(db, writable.id) == 1

    async def test_a_per_module_group_sync_skips_the_protected_member(
        self, superuser_client, db, no_dispatch
    ):
        group, shielded, writable = await self._group(db)
        resp = await superuser_client.post(f"/api/services/groups/{group.id}/sync")
        assert resp.status_code == 201, resp.text
        assert resp.json()["skipped_protected"] == [shielded.id]
        assert await _job_count(db, shielded.id) == 0


# ---------------------------------------------------------------------------
# The orchestrator backstop
# ---------------------------------------------------------------------------


class TestOrchestratorBackstop:
    async def test_a_queued_job_ends_failed_and_nothing_runs(self, db, tmp_path):
        from app.models.host_module_status import HostModuleStatus
        from tests.test_host_sync_orchestrator import _make_session_patcher

        host = await _protected_host(db)
        job = SyncJob(host_id=host.id, status="pending", module_type="bulk")
        db.add(job)
        await db.flush()
        follower = SyncJob(host_id=host.id, status="pending", module_type="firewall")
        db.add(follower)
        await db.flush()

        build = MagicMock(side_effect=AssertionError("planned a protected host"))
        execute = MagicMock(side_effect=AssertionError("ran a protected host"))
        delay = MagicMock()
        data_dir = str(tmp_path / "runner")
        os.makedirs(data_dir)
        from app.tasks.host_sync_orchestrator import _async_run

        with (
            _make_session_patcher(db),
            patch("app.tasks.host_sync_orchestrator.build_host_sync_plan", new=build),
            patch("app.tasks.host_sync_orchestrator.execute_host_sync_plan", new=execute),
            patch("app.tasks.host_sync_orchestrator.run_host_sync.delay", new=delay),
            patch("app.tasks.sync.run_sync_playbook.delay", new=delay),
        ):
            result = await _async_run(
                job_id=job.id,
                host_id=host.id,
                module_filter=None,
                private_data_dir=data_dir,
                ssh_key_path=str(tmp_path / "key"),
            )

        assert result["status"] == "failed"
        assert result["refused"] == "host_protected"
        await db.refresh(job)
        assert job.status == "failed"
        assert job.error_message == PROTECTED_DETAIL
        statuses = await db.scalar(
            select(func.count())
            .select_from(HostModuleStatus)
            .where(HostModuleStatus.host_id == host.id)
        )
        assert statuses == 0
        audit = (
            await db.execute(
                select(AuditLog).where(
                    AuditLog.entity_id == host.id, AuditLog.action == "sync_completed"
                )
            )
        ).scalar_one()
        assert audit.after_state["outcome"] == "refused_protected"
        # The host is handed on: the next pending op was dispatched.
        delay.assert_called_once()
        assert delay.call_args.kwargs["job_id"] == follower.id


# ---------------------------------------------------------------------------
# CA certificates, post-run hooks, GitOps
# ---------------------------------------------------------------------------


class TestOtherWritePaths:
    async def test_the_ca_enqueue_returns_none(self, db):
        from app.ca_certs.actions import enqueue_ca_cert_action_for_host

        host = await _protected_host(db)
        assert await enqueue_ca_cert_action_for_host(host.id, db) is None
        assert await _job_count(db, host.id) == 0

    async def test_joining_a_group_with_ca_certs_enqueues_nothing(self, superuser_client, db):
        from app.ca_certs.models import CACertRule

        group = await create_group(db)
        db.add(
            CACertRule(
                group_id=group.id,
                name="corp-root",
                pem_content="-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n",
                fingerprint_sha256="deadbeef" * 8,
                not_after=datetime(2030, 1, 1, tzinfo=UTC),
            )
        )
        host = await _protected_host(db)
        await db.commit()

        with patch("app.tasks.ca_cert_action.run_ca_cert_action.delay") as delay:
            resp = await superuser_client.put(
                f"/api/hosts/{host.id}", json={"group_ids": [group.id]}
            )
        assert resp.status_code == 200, resp.text
        delay.assert_not_called()
        assert await _job_count(db, host.id) == 0

    async def test_the_ca_deploy_route_refuses(self, superuser_client, db):
        host = await _protected_host(db)
        await db.commit()
        resp = await superuser_client.post(f"/api/ca-certs/hosts/{host.id}/deploy")
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "host_protected"

    async def test_both_post_run_hooks_skip(self, db):
        from app.sync.post_run import dispatch_post_run_register, queue_post_run_sync

        host = await _protected_host(db)
        assert (
            await queue_post_run_sync(
                db, host_id=host.id, modules=["packages"], triggered_by_user_id=None
            )
            == []
        )
        assert (
            await dispatch_post_run_register(
                db,
                host_id=host.id,
                declarations={"services": [{"service_name": "alloy", "state": "started"}]},
                triggered_by_user_id=None,
            )
            == {}
        )
        assert await _job_count(db, host.id) == 0

    async def test_gitops_does_not_stage_a_protected_member(self, db):
        from app.tasks.gitops import _trigger_group_sync

        group = await create_group(db)
        shielded = await _protected_host(db, group_ids=[group.id])
        writable = await _protected_host(db, group_ids=[group.id], protected=False)
        staged = await _trigger_group_sync(group.id, db, ["packages"])
        assert [host_id for _, host_id, _ in staged] == [writable.id]
        assert await _job_count(db, shielded.id) == 0


# ---------------------------------------------------------------------------
# Action runs and schedules
# ---------------------------------------------------------------------------


@pytest.fixture
def allow_on_protected(sample_pack):  # noqa: ARG001
    """Let the sample pack's ``example`` action opt in, as a manifest would."""
    from app.actions.registry import ACTION_REGISTRY

    original = ACTION_REGISTRY["example"]
    ACTION_REGISTRY["example"] = dataclasses.replace(original, allow_on_protected=True)
    yield
    ACTION_REGISTRY["example"] = original


@pytest.mark.usefixtures("sample_pack")
class TestActionRuns:
    async def test_a_protected_host_is_refused(self, superuser_client, db, no_dispatch):
        host = await _protected_host(db)
        await db.commit()
        resp = await superuser_client.post(
            "/api/actions/runs", json={"action_key": "example", "host_id": host.id}
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"] == {"code": "host_protected", "message": ACTION_REFUSED_DETAIL}
        assert await db.scalar(select(func.count()).select_from(ActionRun)) == 0

    @pytest.mark.usefixtures("allow_on_protected")
    async def test_an_action_that_opts_in_runs(self, superuser_client, db, no_dispatch):
        host = await _protected_host(db)
        await db.commit()
        resp = await superuser_client.post(
            "/api/actions/runs", json={"action_key": "example", "host_id": host.id}
        )
        assert resp.status_code == 201, resp.text

    async def test_read_only_builtins_still_run(self, superuser_client, db, no_dispatch):
        host = await _protected_host(db)
        await db.commit()
        for key in ("_builtin.drift_check", "_builtin.collect_state"):
            resp = await superuser_client.post(
                "/api/actions/runs", json={"action_key": key, "host_id": host.id}
            )
            assert resp.status_code == 201, (key, resp.text)
        resp = await superuser_client.post(
            "/api/actions/runs", json={"action_key": "_builtin.sync", "host_id": host.id}
        )
        assert resp.status_code == 409

    async def test_a_group_run_lists_the_protected_member(self, superuser_client, db, no_dispatch):
        group = await create_group(db)
        shielded = await _protected_host(db, group_ids=[group.id])
        await _protected_host(db, group_ids=[group.id], protected=False)
        await db.commit()
        resp = await superuser_client.post(
            "/api/actions/runs", json={"action_key": "example", "group_id": group.id}
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["skipped_protected"] == [shielded.id]

    async def test_a_group_of_only_protected_hosts_is_refused(
        self, superuser_client, db, no_dispatch
    ):
        group = await create_group(db)
        await _protected_host(db, group_ids=[group.id])
        await db.commit()
        resp = await superuser_client.post(
            "/api/actions/runs", json={"action_key": "example", "group_id": group.id}
        )
        assert resp.status_code == 409, resp.text

    async def test_the_fan_out_skips_the_protected_member(self, db):
        from app.tasks.action_orchestrator import _create_host_runs, _skip_protected_members

        group = await create_group(db)
        shielded = await _protected_host(db, group_ids=[group.id])
        writable = await _protected_host(db, group_ids=[group.id], protected=False)
        run = ActionRun(
            action_key="example",
            action_version="1",
            group_id=group.id,
            target_kind="group",
            target_label="g",
            parameters={},
            parallelism=1,
            status="running",
        )
        db.add(run)
        await db.flush()
        ids = await _create_host_runs(db, run.id, [shielded.id, writable.id])
        left = await _skip_protected_members(db, ids)

        rows = {
            hr.host_id: hr
            for hr in (
                await db.execute(select(ActionHostRun).where(ActionHostRun.action_run_id == run.id))
            ).scalars()
        }
        assert left == [rows[writable.id].id]
        assert rows[shielded.id].status == "skipped"
        assert rows[shielded.id].error_message == ACTION_REFUSED_DETAIL
        assert rows[writable.id].status == "queued"

    async def test_a_group_dispatched_member_is_skipped(self, db):
        from app.tasks.action_group import _prepare_member

        host = await _protected_host(db)
        run = ActionRun(
            action_key="example",
            action_version="1",
            host_id=host.id,
            target_kind="host",
            target_label="h",
            parameters={},
            parallelism=1,
            status="running",
        )
        db.add(run)
        await db.flush()
        paths: list[str] = []
        assert await _prepare_member(db, run.id, host, b"k" * 32, paths) is None
        assert paths == []
        hr = (
            await db.execute(select(ActionHostRun).where(ActionHostRun.action_run_id == run.id))
        ).scalar_one()
        assert (hr.status, hr.error_message) == ("skipped", ACTION_REFUSED_DETAIL)

    async def test_the_per_host_claim_fails_a_host_protected_since(
        self, db, fake_redis, patch_task_session, bypass_preflight
    ):
        from app.tasks.action_host import _run_action_host_async

        host = await _protected_host(db)
        run = ActionRun(
            action_key="linux-upgrade",
            action_version="1.0",
            host_id=host.id,
            parameters={},
            parallelism=1,
            status="queued",
            snapshot_enabled=False,
            verify_enabled=False,
            auto_rollback=False,
        )
        db.add(run)
        await db.flush()
        hr = ActionHostRun(action_run_id=run.id, host_id=host.id, status="queued")
        db.add(hr)
        await db.commit()

        run_ansible = MagicMock()
        with patch("app.ansible_runtime.runner.run_ansible", run_ansible):
            await _run_action_host_async(run.id, hr.id)

        run_ansible.assert_not_called()
        await db.refresh(hr)
        assert (hr.status, hr.error_message) == ("failed", ACTION_REFUSED_DETAIL)

    async def test_a_due_schedule_on_a_protected_host_is_skipped_and_audited(self, db):
        from app.actions.registry import ACTION_REGISTRY
        from app.models.scheduled_action import ScheduledAction
        from app.tasks.scheduled_action_schedule import _refused_protected

        host = await _protected_host(db)
        sa = ScheduledAction(
            action_key="example",
            target_kind="host",
            target_id=host.id,
            schedule_cron="0 3 * * *",
            parameters={},
            enabled=True,
        )
        db.add(sa)
        await db.flush()
        now = datetime.now(UTC)
        assert await _refused_protected(db, sa, ACTION_REGISTRY["example"], now) is True
        assert sa.last_dispatched_at == now
        row = (
            await db.execute(
                select(AuditLog).where(
                    AuditLog.entity_id == sa.id,
                    AuditLog.action == "scheduled_action.protected_skipped",
                )
            )
        ).scalar_one()
        assert row.after_state["reason"] == ACTION_REFUSED_DETAIL


# ---------------------------------------------------------------------------
# The assistant
# ---------------------------------------------------------------------------


class TestAssistant:
    @pytest.mark.parametrize("autonomy", ["read_only", "approval", "full_auto"])
    @pytest.mark.parametrize("preapproved", [False, True])
    async def test_it_reads_but_does_not_change_a_protected_host(self, db, autonomy, preapproved):
        from tests.ai.test_ssh_tool_paths import _call, _Env

        host = await _protected_host(db, hostname="shielded.test")
        env = _Env()
        read = await _call(
            db,
            {"host_id": host.id, "command": "systemctl status nginx"},
            env=env,
            autonomy=autonomy,
            preapproved=preapproved,
        )
        assert read.ok, read.content

        write = await _call(
            db,
            {"host_id": host.id, "command": "systemctl restart nginx"},
            env=env,
            autonomy=autonomy,
            preapproved=preapproved,
        )
        assert not write.ok
        assert write.summary == "host is protected"
        assert "shielded.test is protected" in write.content
        assert env.connects == 1

    async def test_no_snapshot_is_taken_for_a_protected_host(self, db):
        from app.ai.snapshots import snapshot_before_change

        host = await _protected_host(db)
        with (
            patch("app.ai.snapshots.snapshots_enabled", return_value=True),
            patch("app.ai.snapshots.resolve_target") as resolve,
        ):
            assert await snapshot_before_change(db, host_id=host.id, session_id=1) is None
        resolve.assert_not_called()
