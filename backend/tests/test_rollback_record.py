# ruff: noqa: F811 - the fixtures imported from test_action_group are requested by name
"""C-006: a rollback says what it discarded, in the run output and the audit log."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.actions import rollback_record as rr
from app.models.action_run import ActionHostRun, ActionRun
from app.models.audit_log import AuditLog
from tests.conftest import create_group, create_host, create_ssh_key
from tests.test_action_group import (
    _runner_mixed,
    _seed_proxmox_node,
    _seed_vm_mapping,
    fake_proxmox,  # noqa: F401
    fake_redis,  # noqa: F401
    fake_verify_pass,  # noqa: F401
    patch_task_session,  # noqa: F401
)
from tests.test_action_host import bypass_preflight  # noqa: F401

T0 = datetime(2026, 12, 9, 10, 0, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------------


class TestSnapshotTime:
    def test_from_the_name(self):
        assert rr.snapshot_time(f"unbork-42-{int(T0.timestamp())}") == T0

    def test_a_name_with_no_timestamp(self):
        assert rr.snapshot_time("before-upgrade") is None
        assert rr.snapshot_time(None) is None

    def test_the_handle_wins(self):
        handle = SimpleNamespace(created_at=T0 - timedelta(hours=1))
        assert rr.snapshot_time("unbork-42-1", handle) == T0 - timedelta(hours=1)
        unix = SimpleNamespace(created_at=int(T0.timestamp()))
        assert rr.snapshot_time("x", unix) == T0


def _record(**kw):
    base = {
        "host_id": 1,
        "hostname": "db-1",
        "snapshot_name": f"unbork-42-{int(T0.timestamp())}",
        "rolled_back_at": T0 + timedelta(minutes=14, seconds=32),
        "memory_restored": False,
        "trigger": rr.AUTOMATIC,
        "succeeded": True,
    }
    base.update(kw)
    return rr.build_record(**base)


class TestSummary:
    def test_disk_only(self):
        record = _record()
        assert record.discarded_seconds == 872
        assert rr.summary_lines(record) == [
            "[rollback] db-1 is back at 2026-12-09 10:00:00 UTC. Everything written to it in "
            "the 14m32s since then was discarded, including this run's changes.",
            "[rollback] the machine was started fresh from the snapshot's disks.",
        ]

    def test_with_memory(self):
        lines = rr.summary_lines(_record(memory_restored=True))
        assert lines[1] == "[rollback] running processes were restored from the snapshot's memory."

    def test_unknown_time(self):
        record = _record(snapshot_name="before-upgrade")
        assert record.snapshot_taken_at is None
        assert record.discarded_seconds is None
        assert (
            "Its time is unknown, so how much was discarded is unknown"
            in (rr.summary_lines(record)[0])
        )

    def test_a_failed_rollback_discards_nothing(self):
        record = _record(succeeded=False, error="task failed", memory_restored=True)
        assert record.discarded_seconds is None
        assert not record.memory_restored
        assert rr.summary_lines(record) == [
            f"[rollback] rollback of db-1 to {record.snapshot_name} failed; nothing was "
            "discarded, and the host is as the run left it."
        ]

    def test_hours(self):
        record = _record(rolled_back_at=T0 + timedelta(hours=2, minutes=2, seconds=2))
        assert "the 2h02m02s since then" in rr.summary_lines(record)[0]


# ---------------------------------------------------------------------------
# The executors
# ---------------------------------------------------------------------------


async def _rows(db, model, *where):
    return (
        (await db.execute(select(model).where(*where).execution_options(populate_existing=True)))
        .scalars()
        .all()
    )


@pytest.mark.integration
@pytest.mark.usefixtures("sample_pack")
class TestTheExecutors:
    async def test_host_rollback_is_recorded(self, db, fake_redis, fake_proxmox, fake_verify_pass):
        from app.tasks.action_host import _run_action_host_async
        from tests.test_action_host import _make_destructive_run, _runner

        run_id, hr_id, host_id, _ = await _make_destructive_run(db, verify_enabled=False)
        user = (await db.execute(select(ActionRun).where(ActionRun.id == run_id))).scalar_one()
        with patch(
            "app.ansible_runtime.runner.run_ansible", return_value=_runner(status="failed", rc=2)
        ):
            await _run_action_host_async(run_id, hr_id)

        (hr,) = await _rows(db, ActionHostRun, ActionHostRun.id == hr_id)
        assert hr.status == "failed"
        assert "[rollback] envelope-host is back at " in hr.output
        assert "was discarded, including this run's changes." in hr.output
        assert hr.rolled_back_at is not None
        assert hr.snapshot_taken_at is not None
        assert hr.rollback_discarded_seconds is not None
        (row,) = await _rows(db, AuditLog, AuditLog.action == "action_rollback")
        assert row.entity_type == "action_run"
        assert row.entity_id == run_id
        assert row.user_id == user.triggered_by_user_id
        state = row.after_state
        assert set(state) >= {
            "host_id",
            "hostname",
            "snapshot_name",
            "snapshot_taken_at",
            "rolled_back_at",
            "discarded_seconds",
            "memory_restored",
            "trigger",
            "succeeded",
            "host_run_id",
            "action_key",
        }
        assert state["host_id"] == host_id
        assert state["trigger"] == "automatic"
        assert state["succeeded"] is True
        assert state["memory_restored"] is False
        assert state["action_key"] == "linux-upgrade"

    async def test_a_failed_host_rollback_is_recorded_as_failed(
        self, db, fake_redis, fake_proxmox, fake_verify_pass
    ):
        from app.tasks.action_host import _run_action_host_async
        from tests.test_action_host import _make_destructive_run, _runner

        run_id, hr_id, _, _ = await _make_destructive_run(db, verify_enabled=False)

        async def _fails(*_a, **_kw):
            return {"success": False, "error": "VM did not come back"}

        with (
            patch("app.workflows.steps.rollback.rollback_to_snapshot", side_effect=_fails),
            patch(
                "app.ansible_runtime.runner.run_ansible",
                return_value=_runner(status="failed", rc=2),
            ),
        ):
            await _run_action_host_async(run_id, hr_id)

        (hr,) = await _rows(db, ActionHostRun, ActionHostRun.id == hr_id)
        assert "failed; nothing was discarded" in hr.output
        assert hr.rolled_back_at is None
        (row,) = await _rows(db, AuditLog, AuditLog.action == "action_rollback")
        assert row.after_state["succeeded"] is False
        assert row.after_state["error"] == "VM did not come back"

    async def test_a_successful_run_records_nothing(
        self, db, fake_redis, fake_proxmox, fake_verify_pass
    ):
        from app.tasks.action_host import _run_action_host_async
        from tests.test_action_host import _make_destructive_run, _runner

        run_id, hr_id, _, _ = await _make_destructive_run(db)
        with patch("app.ansible_runtime.runner.run_ansible", return_value=_runner()):
            await _run_action_host_async(run_id, hr_id)

        (hr,) = await _rows(db, ActionHostRun, ActionHostRun.id == hr_id)
        assert hr.status == "succeeded"
        assert "was discarded" not in hr.output
        assert hr.rolled_back_at is None
        assert await _rows(db, AuditLog, AuditLog.action == "action_rollback") == []

    async def test_two_group_members_two_rows(
        self, db, fake_redis, fake_proxmox, fake_verify_pass, superuser_client
    ):
        from app.tasks.action_group import _run_action_group_async

        key = await create_ssh_key(db)
        group = await create_group(db)
        names = ["rr-ok", "rr-bad-1", "rr-bad-2"]
        hosts = [
            await create_host(db, hostname=n, ssh_key_id=key.id, group_ids=[group.id])
            for n in names
        ]
        pve_id = await _seed_proxmox_node(db)
        for i, h in enumerate(hosts):
            await _seed_vm_mapping(db, h.id, pve_id, vmid=410 + i)
        run = ActionRun(
            action_key="k8s-upgrade",
            action_version="1.0",
            group_id=group.id,
            parameters={"target_version": "1.30.4"},
            parallelism=1,
            status="queued",
        )
        db.add(run)
        await db.commit()

        runner = _runner_mixed(succeeded=["rr-ok"], failed=["rr-bad-1", "rr-bad-2"])
        with patch("app.ansible_runtime.runner.run_ansible", return_value=runner):
            await _run_action_group_async(run.id)

        rows = await _rows(db, AuditLog, AuditLog.action == "action_rollback")
        assert sorted(r.after_state["hostname"] for r in rows) == ["rr-bad-1", "rr-bad-2"]
        assert {r.entity_id for r in rows} == {run.id}
        assert {r.after_state["trigger"] for r in rows} == {"automatic"}
        by_name = {
            hr.hostname: hr
            for hr in await _rows(db, ActionHostRun, ActionHostRun.action_run_id == run.id)
        }
        assert by_name["rr-ok"].rolled_back_at is None
        assert by_name["rr-bad-1"].rolled_back_at is not None
        assert "[rollback] rr-bad-1 is back at " in by_name["rr-bad-1"].output

        # The run API returns the fields for a rolled-back host and nulls otherwise.
        resp = await superuser_client.get(f"/api/actions/runs/{run.id}")
        assert resp.status_code == 200
        out = {h["hostname"]: h for h in resp.json()["host_runs"]}
        assert out["rr-ok"]["rolled_back_at"] is None
        assert out["rr-ok"]["rollback_discarded_seconds"] is None
        assert out["rr-bad-2"]["rolled_back_at"] is not None
        assert out["rr-bad-2"]["snapshot_taken_at"] is not None
        assert isinstance(out["rr-bad-2"]["rollback_discarded_seconds"], int)

        history = await superuser_client.get(f"/api/actions/host-runs?host_id={hosts[1].id}")
        assert history.status_code == 200
        (entry,) = history.json()
        assert entry["rolled_back"] is True
        assert entry["rolled_back_at"] is not None
